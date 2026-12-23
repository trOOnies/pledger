"""models.py"""

from __future__ import annotations

import calendar
import datetime as dt
import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from itertools import pairwise
from math import isclose

import numpy as np
import pandas as pd
from yaml import safe_load

from pledger.code.models import assert_accounts
from pledger.enums import (
    AccountCheck,
    AccountType,
    CreditorKind,
    DebtRole,
    InterestFrequency,
    InvestmentType,
    LedgerSide,
    MovementType,
)
from pledger.weeks import Week


def _load_yaml(path: str) -> dict:
    """Load a YAML configuration file."""
    if not path.endswith(".yaml"):
        raise ValueError(f"The file must be a .yaml file: {path}")
    with open(path, "r", encoding="utf-8") as f:
        data = safe_load(f)
    return data


# A base movement side set to one of these (reserved names) takes any investment, credit
# card, foreign currency, debt or loan account instead of a fixed one. See SPECIAL_SIDES.
INVESTMENT = "INVESTMENT"
CREDIT_CARD = "CREDIT CARD"
FOREIGN_CURRENCY = "FOREIGN CURRENCY"
DEBT_SIDE = "DEBT ACCOUNT"
LOAN_SIDE = "LOAN ACCOUNT"
RESERVED = {INVESTMENT, CREDIT_CARD, FOREIGN_CURRENCY, DEBT_SIDE, LOAN_SIDE}

# The built-in accounts, mandatory, under the top-level `built_in` key of the accounts
# YAML: the intermediary between movements (in the base currency, e.g. of the
# conversions between two other currencies), the equity (the only equity account), and
# the debt accounts of the services and of the companies (see BUILT_IN_DEBTS).
INTERMEDIARY, EQUITY_ACCOUNT = "Fi", "Eq"
SERVICE_DEBT, SERVICE_LOAN, WORK_LOAN = "SeD", "SeL", "Wo"
BUILT_IN_ACCOUNTS = {
    INTERMEDIARY: AccountType.ASSET, EQUITY_ACCOUNT: AccountType.EQUITY,
    SERVICE_DEBT: AccountType.LIABILITY, SERVICE_LOAN: AccountType.ASSET, WORK_LOAN: AccountType.ASSET,
}
# The keys of each currency of the currencies YAML with its two debt accounts of the
# people (see DebtAccount), built-in too, both mandatory: the debts with other people
# (what we owe them, a liability) and the loans to them (what they owe us, an asset). Each
# one is the account of the role of the people in it (see Creditor.roles): creditors in
# the debt account, debtors in the loan one.
DEBT_ACCOUNT_KEY, LOAN_ACCOUNT_KEY = "debt_account", "loan_account"
ROLE_KEYS = {DebtRole.CREDITOR: DEBT_ACCOUNT_KEY, DebtRole.DEBTOR: LOAN_ACCOUNT_KEY}
ROLE_TYPES = {DebtRole.CREDITOR: AccountType.LIABILITY, DebtRole.DEBTOR: AccountType.ASSET}
# The special side taking any debt account of each role, of any currency
ROLE_SIDES = {DebtRole.CREDITOR: DEBT_SIDE, DebtRole.DEBTOR: LOAN_SIDE}
# The built-in debt accounts of the accounts YAML, in the base currency, each with the
# role and the kind of the creditors in it: the services, in SeD (the debts) and SeL (the
# loans, of the ones charging in advance), and the companies of the work history, in Wo
# (a loan account: they owe us the salaries). The people are in the debt accounts of the
# currencies.
BUILT_IN_DEBTS = {
    SERVICE_DEBT: (DebtRole.CREDITOR, CreditorKind.SERVICE),
    SERVICE_LOAN: (DebtRole.DEBTOR, CreditorKind.SERVICE),
    WORK_LOAN: (DebtRole.DEBTOR, CreditorKind.COMPANY),
}
# The keys of a debt account entry of the currencies YAML: its `name` and `description` are
# required, and the others are those of the accounts YAML, but its currency (that of the
# entry) and its initial amount (that of its creditors, see Account.load_yaml).
DEBT_ACCOUNT_KEYS = {"name", "long_name", "description", "is_liquid", "initial_date", "checks", "interest_frequency"}
BUILT_IN = "built_in"
EMPLOYMENT = "employment"  # the key of a result type relying on being employed (see ResultType)
# The `after` of a result type in the base movements YAML: the name of the one right
# before it, or one of these keywords, each used by exactly one result type: the first
# and the last ones (see result_type_order).
AFTER = "after"
FIRST, LAST = "FIRST", "LAST"


def result_type_order(after: dict[str, str]) -> list[str]:
    """
    The result types in order, from the `after` of each one (its name to the name of the
    one right before it, FIRST or LAST): a single linear chain from the FIRST one, each
    right after the one it names, and the LAST one at its end. Their ids are their
    positions in it, from 1 to N.
    """
    names = set(after)
    reserved = sorted(names & {FIRST, LAST})
    if reserved:
        raise ValueError(f"{FIRST} and {LAST} are keywords of {AFTER!r}, not result type names: {reserved}")
    following: dict[str, str] = {}
    for name, before in after.items():
        if before in (FIRST, LAST):
            continue
        if before == name:
            raise ValueError(f"Result type {name!r} cannot be after itself")
        if before not in names:
            raise ValueError(f"Result type {name!r} is after an unknown result type: {before!r}")
        if after[before] == LAST:
            raise ValueError(f"Result type {name!r} cannot be after {before!r}, which is {AFTER}: {LAST}")
        if before in following:
            raise ValueError(
                f"Result types {following[before]!r} and {name!r} are both after {before!r}: "
                "the chain of result types must be linear"
            )
        following[before] = name
    for keyword in (FIRST, LAST):
        found = sorted(n for n, a in after.items() if a == keyword)
        if len(found) != 1:
            raise ValueError(
                f"Exactly one result type must be {AFTER}: {keyword}. Values seen: {found}"
            )
    last = next(n for n, a in after.items() if a == LAST)
    order = [next(n for n, a in after.items() if a == FIRST)]
    while order[-1] in following:
        order.append(following[order[-1]])
    order.append(last)
    missing = sorted(names - set(order))
    if missing:
        raise ValueError(
            f"Result types not in the chain from the {FIRST} one to the {LAST} one "
            f"(a loop of {AFTER!r}): {missing}"
        )
    return order

INITIAL_DATE = "initial_date"  # of an account in the accounts YAML
INTEREST_FREQUENCY = "interest_frequency"  # of an account in the accounts YAML (see InterestFrequency)
# The top-level key of the accounts YAML with the last past month left out of the
# movements, an initial picture: its last week (see initial_week) has the initial
# movements of the accounts, and nothing else (see Account.load_yaml).
PREVIOUS_MONTH = "previous_month"

# The keys of an investment account in the investments YAML
INVESTMENTS, BALANCE_ACCOUNTS = "investments", "balance_accounts"

# Its optional key with the percentage of the original capital of an investment already repaid
# before its first movement (see InvestmentAccount.investments_from_dict)
REPAID = "repaid"

INFLATION_COLUMN = "monthly_inflation"  # of the base currency, in base_currency.csv
CPI_BASE = 100.0  # the CPI at the end of the day before the first month of base_currency.csv
# The reserved word of a cell of base_currency.csv, currencies.csv or the services CSV: there
# is a value for it, but it isn't known yet, so pledger estimates it.
ESTIMATED = "estimated"


def _coalesce_mt_account(
    accounts: dict,
    move_type: MovementType,
    base_move_d: dict,
    ledger_side: LedgerSide,
):
    """Chooses the correct Account based on the settings given."""
    ls_value = ledger_side.value
    equity_side = (
        MovementType.LOSS
        if ls_value == LedgerSide.DEBIT.value
        else MovementType.GAIN
    )

    acc = (
        accounts[EQUITY_ACCOUNT]
        if move_type == equity_side
        else accounts[base_move_d[ls_value]]
        if base_move_d.get(ls_value) not in {None, *RESERVED}
        else None
    )
    if (move_type == MovementType.TRANSFER) and (acc is not None):
        acc_type: AccountType = acc.acc_type
        if acc_type == AccountType.EQUITY:
            raise ValueError(
                "There is a BaseMovement transfer with a fixed Equity account in the settings"
            )

    return acc


def _special_side(acc: Account | None, value: str | None) -> str | None:
    """
    INVESTMENT, CREDIT_CARD or FOREIGN_CURRENCY if a side is set to it. Ignored on the
    equity side of gains and losses, like fixed accounts.
    """
    return value if acc is None and value in RESERVED else None


# * ---------------------------------------


def daily_cpi(monthly_inflation: pd.Series) -> pd.Series:
    """
    The customer price index at the end of each day, from the inflation of each
    month (ratios, indexed by consecutive monthly Periods). It is CPI_BASE at the end
    of the day before the first month, and each month's inflation compounds evenly
    over its days: on its day `d` of `n`, the CPI is the previous month's last one
    times (1 + inflation) ** (d / n), so on its last day it is grown by the whole
    month's inflation.
    """
    if not len(monthly_inflation):
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    growth = 1 + monthly_inflation
    month_start = CPI_BASE * growth.cumprod().shift(1, fill_value=1.0)  # the CPI before each month
    dates = pd.date_range(
        monthly_inflation.index[0].start_time, monthly_inflation.index[-1].end_time.normalize(), freq="D"
    )
    months = dates.to_period("M")
    cpi = (
        month_start.reindex(months).to_numpy()
        * growth.reindex(months).to_numpy() ** (dates.day / dates.days_in_month).to_numpy()
    )
    before = dates[0] - pd.Timedelta(days=1)
    return pd.concat([pd.Series([CPI_BASE], index=[before]), pd.Series(cpi, index=dates)])


def price_growth(monthly_inflation: pd.Series | None, start: pd.Timestamp, end: pd.Timestamp) -> float:
    """
    How much prices grow (a ratio, 1 for no change) from the end of day `start` to the end
    of day `end`, along the daily CPI. After the last month of the inflation, each month
    has the inflation of that last one; before its first month, prices don't change.
    """
    if monthly_inflation is None or not len(monthly_inflation):
        return 1.0
    cpi = extended_cpi(monthly_inflation, end)
    first = cpi.index[0]
    return float(cpi[max(end, first)] / cpi[max(start, first)])


def extended_cpi(monthly_inflation: pd.Series, end: pd.Timestamp) -> pd.Series:
    """
    The daily CPI (see daily_cpi) up to at least the end of the month of `end`: after the
    last month of the inflation, each month has the inflation of that last one.
    """
    months = pd.period_range(monthly_inflation.index[0], max(monthly_inflation.index[-1], end.to_period("M")), freq="M")
    return daily_cpi(monthly_inflation.reindex(months).ffill())


def _with_estimates(values: pd.Series, estimated: pd.Series) -> pd.Series:
    """
    A currency's values by date, with those of the `estimated` dates: the last known value
    before them, unchanged. So, like no value at all, an estimated one revalues nothing (no
    Foreign currency movements) until its real one is known.
    """
    filled = values.copy()
    known = values.dropna()
    for date in values.index[estimated]:
        earlier = known[known.index < date]
        if not len(earlier):
            raise ValueError(
                f"The currencies CSV has {values.name} {ESTIMATED} on {date.date()}, with no known value before it"
            )
        filled[date] = earlier.iloc[-1]
    return filled


@dataclass
class Currency:
    """Ledger currency."""

    name: str
    description: str
    base_currency_mapping: pd.Series | None  # its value in the base currency by date; None for the base one
    # The inflation of each month (a ratio, by monthly Period), only for the base currency
    monthly_inflation: pd.Series | None = None
    # What of the above pledger estimated (see ESTIMATED): months for the base currency, else dates
    estimated: tuple = ()
    # The entries of its debt accounts in the currencies YAML, by the role of the people in
    # them (see ROLE_KEYS), with their `name`: empty for a currency without them
    debt_accounts: dict[DebtRole, dict] = field(default_factory=dict)

    def __post_init__(self):
        self.is_base_currency = self.base_currency_mapping is None
        # The CPI at the end of each day, from the monthly inflation (see daily_cpi)
        self.customer_price_index = (
            None if self.monthly_inflation is None else daily_cpi(self.monthly_inflation)
        )

    @staticmethod
    def _debt_entries(curr: dict) -> dict[DebtRole, dict]:
        """The entries of the debt accounts of a currency of the currencies YAML: both are mandatory (see ROLE_KEYS)."""
        entries = {}
        for role, key in ROLE_KEYS.items():
            entry = curr.get(key)
            what = f"The {key} of the currency {curr['name']!r}"
            if not isinstance(entry, dict):
                raise ValueError(  # noqa: TRY004 (a bad config value)
                    f"{what} is mandatory: a mapping with its account's name and description"
                )
            unknown = sorted(str(k) for k in set(entry) - DEBT_ACCOUNT_KEYS)
            if unknown:
                raise ValueError(
                    f"{what} has unknown keys {unknown}: its currency is {curr['name']}, and its "
                    "initial amount that of the creditors YAML"
                )
            for required in ("name", "description"):
                if not isinstance(entry.get(required), str) or not entry[required].strip():
                    raise ValueError(f"{what} needs a {required}")
            entries[role] = {**entry, "name": entry["name"].strip()}
        return entries

    @classmethod
    def load_yaml(cls, path: str) -> tuple[Currency, dict[str, Currency]]:
        """
        Load Currencies from YAML path.

        Args:
            path (str): Path to currencies.yaml

        Returns:
            Currency: Base currency for all general information layout.
            dict[str, Currency]: Other mapped currencies (if any).

        Their values are read from the CSVs next to the YAML: `base_currency.csv`
        has the `monthly_inflation` of the base currency for each `month`, and
        `currencies.csv` a `date` column and one column per other currency, with its
        value in the base currency (empty cells are dates without a value). Both take
        ESTIMATED instead of a value: see _load_inflation and _with_estimates.

        Every currency, the base one too, has its `debt_account` and its `loan_account`
        (see _debt_entries), with names of their own.
        """
        data = _load_yaml(path)

        currencies = data.get("other_currencies") or []
        if not all(
            re.match(r"^[A-Z]{1,10}$", curr["name"])
            for curr in [data["base_currency"], *currencies]
        ):
            raise ValueError("Currencies names must be A-Z from 1 to 10 characters each")
        names = [curr["name"] for curr in currencies]
        if data["base_currency"]["name"] in names:
            raise ValueError(
                f"Currency {data['base_currency']['name']!r} is both the base and another currency"
            )
        debts = {curr["name"]: cls._debt_entries(curr) for curr in [data["base_currency"], *currencies]}
        debt_names = [e["name"] for entries in debts.values() for e in entries.values()]
        repeated = sorted({n for n in debt_names if debt_names.count(n) > 1})
        if repeated:
            raise ValueError(f"The debt and loan accounts of the currencies repeat the names {repeated}")

        folder = os.path.dirname(path)
        inflation, estimated_months = cls._load_inflation(os.path.join(folder, "base_currency.csv"))
        values, estimated = cls._load_values(os.path.join(folder, "currencies.csv"), names)
        base_currency = cls(
            name=data["base_currency"]["name"],
            description=data["base_currency"]["description"],
            base_currency_mapping=None,
            monthly_inflation=inflation,
            estimated=estimated_months,
            debt_accounts=debts[data["base_currency"]["name"]],
        )
        other_currencies = {
            curr["name"]: cls(
                name=curr["name"],
                description=curr["description"],
                base_currency_mapping=values[curr["name"]].dropna(),
                estimated=tuple(values.index[estimated[curr["name"]]]),
                debt_accounts=debts[curr["name"]],
            )
            for curr in currencies
        }
        return base_currency, other_currencies

    @staticmethod
    def _load_inflation(path: str) -> tuple[pd.Series, tuple]:
        """
        The base currency CSV: the inflation of each month, a percentage (e.g. `2.90%`,
        the `%` optional), as a ratio by monthly Period, and the months with ESTIMATED
        instead, which get exactly the last known inflation. Months must be consecutive.
        """
        rows = pd.read_csv(path, sep=";", dtype=str, keep_default_na=False, encoding="utf-8-sig")
        missing = [c for c in ("month", INFLATION_COLUMN) if c not in rows.columns]
        if missing:
            raise ValueError(f"The base currency CSV is missing the columns {missing}")
        bad = [m for m in rows.month if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m)]
        if bad:
            raise ValueError(f"The base currency CSV has months not like YYYY-MM: {bad}")
        months = pd.PeriodIndex(rows.month, freq="M")
        gaps = [str(b) for a, b in pairwise(months) if b != a + 1]
        if gaps:
            raise ValueError(
                f"The base currency CSV months must be consecutive, in order, but {gaps} are not"
            )
        texts = rows[INFLATION_COLUMN].str.strip().str.removesuffix("%").str.strip()
        if (texts == "").any():
            raise ValueError(
                f"The base currency CSV has no inflation for {list(rows.month[texts == ''])}"
            )
        estimated = (texts == ESTIMATED).to_numpy()
        inflation = pd.Series(pd.to_numeric(texts.mask(estimated)).astype(float).to_numpy() / 100, index=months)
        if (inflation <= -1).any():
            raise ValueError("The base currency CSV inflation must be above -100%")
        if estimated.any() and pd.isna(inflation.iloc[0]):
            raise ValueError(f"The base currency CSV has {months[0]} {ESTIMATED}, with no known inflation before it")
        return inflation.ffill(), tuple(months[estimated])

    @staticmethod
    def _load_values(path: str, names: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
        """
        The currencies CSV, indexed and sorted by date, with a column per currency, the
        ESTIMATED cells filled in (see _with_estimates), and the same frame telling which
        cells those are. Optional without other currencies.
        """
        if not names and not os.path.exists(path):
            empty = pd.DataFrame(index=pd.DatetimeIndex([], name="date"))
            return empty, empty
        values = (
            pd.read_csv(path, sep=";", parse_dates=["date"], encoding="utf-8-sig")
            .set_index("date", drop=True)
            .sort_index()
        )
        missing = [c for c in names if c not in values.columns]
        if missing:
            raise ValueError(f"The currencies CSV is missing the columns {missing}")
        unknown = [c for c in values.columns if c not in names]
        if unknown:
            raise ValueError(f"The currencies CSV has columns of unknown currencies: {unknown}")
        repeated = values.index[values.index.duplicated()]
        if len(repeated):
            raise ValueError(
                f"The currencies CSV repeats the dates {[d.date().isoformat() for d in repeated]}"
            )
        values.index = pd.to_datetime(values.index)  # not parsed without rows
        estimated = values.astype(str).apply(lambda c: c.str.strip() == ESTIMATED).astype(bool)
        values = values.mask(estimated).apply(pd.to_numeric).astype(float)
        if (values <= 0).any().any():
            raise ValueError("The currencies CSV values must be positive")
        filled = pd.DataFrame(
            {c: _with_estimates(values[c], estimated[c]) for c in values.columns},
            index=values.index,
        )
        return filled, estimated


@dataclass
class Account:
    """Ledger account."""

    name: str
    description: str
    acc_type: AccountType
    currency: Currency
    initial_amount: float  # in its currency
    is_liquid: bool = False
    initial_date: dt.date | None = None  # None: the first date of the ledger
    checks: tuple[AccountCheck, ...] = ()  # on its daily balance in the ledger (see Ledger.check_accounts)
    built_in: bool = False  # one of the BUILT_IN_ACCOUNTS
    # How often it is expected to have interest on money: None if it has none (see missing_interest)
    interest_frequency: InterestFrequency | None = None

    def __post_init__(self):
        self.total = 0
        self.checks = tuple(AccountCheck(c) for c in self.checks)
        if self.interest_frequency is not None:
            self.interest_frequency = InterestFrequency(self.interest_frequency)

        self._check_positivity = (
            (lambda _: True)
            if self.acc_type == AccountType.EQUITY
            else (lambda t: t >= -1e-9)
        )
        self._check_positivity_vect = np.vectorize(self._check_positivity)

    def add(self, value: float) -> None:
        """Adds a single value to the total."""
        if isclose(value, 0.0, abs_tol=1e-9):
            return

        new_total = self.total + value
        if not self._check_positivity(new_total):
            raise ValueError(
                f"The added value={value} would go against the account '{self.name}' positivity setting"
            )
        self.total = new_total

    def add_many(self, values: list[float], strict: bool = False) -> None:
        """Adds many values to the total."""
        if not values:
            return

        new_total = self.total + sum(values)
        if not self._check_positivity(new_total):
            raise ValueError(
                f"The {len(values)} added values would break the account '{self.name}' positivity setting"
            )

        if strict:
            all_subtotals = np.array(values, dtype=float).cumsum() + self.total
            if not self._check_positivity_vect(all_subtotals).all():
                raise ValueError(
                    f"The {len(values)} added values would break the account '{self.name}' strict positivity setting"
                )

        self.total = new_total

    @classmethod
    def load_yaml(
        cls,
        path: str,
        base_currency: Currency,
        other_currencies: dict[str, Currency] | None = None,
        investments_path: str | None = None,
        creditors_path: str | None = None,
        companies: list[str] | None = None,
        credit_cards_path: str | None = None,
        initial_prices: dict[str, dict[str, float]] | None = None,
    ) -> dict[str, Account]:
        """
        Load Accounts from YAML path. An account without a `currency` is in the
        base currency. Every account must set its `initial_amount`, in its currency,
        except equity accounts, which must not (theirs is 0.0), and investment and
        debt accounts. An account without an `initial_date` starts on the initial
        week of the top-level `previous_month` of the YAML (see previous_month_of_yaml),
        if any: on its Monday. One with it must start after that week.

        The top-level `built_in` key has the same sections, with exactly the
        BUILT_IN_ACCOUNTS, which no other section has: the asset Fi, in the base
        currency, the equity Eq, the only equity account, and the debt accounts of the
        services and the companies (see BUILT_IN_DEBTS), in the base currency too.

        Investment accounts are the asset accounts listed in the investments YAML
        (if given, see InvestmentAccount.config_from_dict). The debt accounts of the people
        are those of the currencies (see Currency.debt_accounts), built-in too, after the
        built-in ones, in the order of the currencies, the debts before the loans of each
        one. All the debt accounts share the creditors of the creditors YAML (if given, see
        DebtAccount.creditors_from_dict and creditors_of), each of its kind. Neither sets an `initial_amount`: theirs comes from the initial amounts of their
        investments (their initial quantity at their initial price, of `initial_prices`:
        account name to investment name to price) or creditors, in the base currency, so
        only the debt accounts in the base currency have one. The `companies` (of the
        work history) are creditors too, with no initial debt.

        Credit card accounts are the ones in the credit cards YAML (if given), set
        like the others but always liquid liabilities, with their optional statement
        `closing_dates` (see CreditCardAccount).

        Any account may list `checks` (AccountCheck values) on its daily balance, and set
        the `interest_frequency` (InterestFrequency value) expected of its interest on money:
        only an account with one can have interest on money.
        """
        data = dict(_load_yaml(path) or {})
        previous_month = previous_month_of_yaml(data)
        week = initial_week(previous_month) if previous_month else None
        data.pop(PREVIOUS_MONTH, None)
        built_in_data = data.pop(BUILT_IN, None) or {}
        if not isinstance(built_in_data, dict):
            raise ValueError(f"The accounts YAML {BUILT_IN!r} key must be a mapping of account types")  # noqa: TRY004 (a bad config value)
        found = {name: t for t, at_accounts in built_in_data.items() for name in (at_accounts or {})}
        expected = {n: t.value for n, t in BUILT_IN_ACCOUNTS.items()}
        if found != expected:
            raise ValueError(
                f"The accounts YAML {BUILT_IN!r} key must have exactly the assets {INTERMEDIARY}, "
                f"{SERVICE_LOAN} and {WORK_LOAN}, the liability {SERVICE_DEBT} and the equity "
                f"{EQUITY_ACCOUNT}: it has {found or 'none'}. The debt and loan accounts of the people are "
                f"the {DEBT_ACCOUNT_KEY} and {LOAN_ACCOUNT_KEY} of each currency of the currencies YAML"
            )
        for t, at_accounts in data.items():
            if AccountType(t) == AccountType.EQUITY and at_accounts:
                raise ValueError(f"The only equity account is the built-in {EQUITY_ACCOUNT}: {sorted(at_accounts)}")
            built_in_names = sorted(set(at_accounts or {}) & set(BUILT_IN_ACCOUNTS))
            if built_in_names:
                raise ValueError(f"The accounts {built_in_names} are built-in: under the {BUILT_IN!r} key only")
        investments_data = (_load_yaml(investments_path) if investments_path else None) or {}
        creditors_data = (_load_yaml(creditors_path) if creditors_path else None) or {}
        creditors = DebtAccount.creditors_from_dict(creditors_data, companies)
        currencies = {base_currency.name: base_currency, **(other_currencies or {})}
        # The debt accounts of each currency, as entries of their own section, with their currency
        debt_sections = [
            (ROLE_TYPES[role], {entry["name"]: {**entry, "currency": c.name}}, DebtAccount, role)
            for c in currencies.values() for role, entry in c.debt_accounts.items()
        ]
        debt_names = {n for _, section, _, _ in debt_sections for n in section} | set(BUILT_IN_DEBTS)
        both = sorted(set(investments_data) & (set(BUILT_IN_ACCOUNTS) | debt_names))
        if both:
            raise ValueError(f"The built-in accounts cannot be investment accounts: {both}")

        def currency_of(name: str, acc_d: dict) -> Currency:
            curr = acc_d.get("currency") or base_currency.name
            if curr not in currencies:
                raise ValueError(f"Account {name!r} has an unknown currency: {curr!r}")
            return currencies[curr]

        def is_liquid_of(name: str, acc_d: dict) -> bool:
            value = acc_d.get("is_liquid", False)
            if not isinstance(value, bool):
                raise ValueError(f"Account {name!r} is_liquid must be true or false: {value!r}")  # noqa: TRY004 (a bad config value)
            return value

        def initial_amount_of(name: str, acc_type: AccountType, acc_d: dict) -> float:
            if name in investments_data:
                if acc_type != AccountType.ASSET:
                    raise ValueError(f"Investment account {name!r} must be an asset account")
                if "initial_amount" in acc_d:
                    raise ValueError(f"Investment account {name!r} must not have an initial_amount")
                return 0.0  # set from its investments
            if name in debt_names:
                if name in BUILT_IN_DEBTS and "initial_amount" in acc_d:
                    raise ValueError(f"Debt account {name!r} must not have an initial_amount: it is that of its creditors")
                return 0.0  # set from its creditors (see Currency._debt_entries)
            if acc_type == AccountType.EQUITY:
                if "initial_amount" in acc_d:
                    raise ValueError(f"Equity account {name!r} must not have an initial_amount")
                return 0.0
            if "initial_amount" not in acc_d:
                raise ValueError(f"Account {name!r} must have an initial_amount")
            value = acc_d["initial_amount"]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"Account {name!r} initial_amount must be a number: {value!r}")
            return float(value)

        def initial_date_of(name: str, acc_d: dict) -> dt.date | None:
            value = _parse_date(acc_d.get(INITIAL_DATE), f"Account {name!r} has an invalid initial date")
            if week is None:
                return value
            if value is None or value == week.start:
                return week.start
            if value <= week.end:
                raise ValueError(
                    f"Account {name!r} cannot start ({value}) before the end of the initial week "
                    f"({week.start} to {week.end}, the last one of {previous_month}): leave its "
                    "initial_date out to start on it"
                )
            return value

        def checks_of(name: str, acc_d: dict) -> tuple[AccountCheck, ...]:
            values = acc_d.get("checks") or []
            if not isinstance(values, list):
                raise ValueError(f"Account {name!r} checks must be a list: {values!r}")  # noqa: TRY004 (a bad config value)
            valid = [c.value for c in AccountCheck]
            unknown = [v for v in values if v not in valid]
            if unknown:
                raise ValueError(f"Account {name!r} has unknown checks: {unknown} (valid: {valid})")
            if len(set(values)) != len(values):
                raise ValueError(f"Account {name!r} repeats checks: {values}")
            return tuple(AccountCheck(v) for v in values)

        def interest_frequency_of(name: str, acc_d: dict) -> InterestFrequency | None:
            value = acc_d.get(INTEREST_FREQUENCY)
            if value is None:
                return None
            try:
                return InterestFrequency(value)
            except ValueError:
                valid = [f.value for f in InterestFrequency]
                raise ValueError(f"Account {name!r} has an unknown {INTEREST_FREQUENCY}: {value!r} (valid: {valid})") from None

        credit_cards_data = (_load_yaml(credit_cards_path) if credit_cards_path else None) or {}
        special = sorted(set(credit_cards_data) & (set(investments_data) | set(BUILT_IN_ACCOUNTS) | debt_names))
        if special:
            raise ValueError(f"Credit card accounts cannot be investment or built-in accounts: {special}")
        for name, acc_d in credit_cards_data.items():
            if acc_d.get("is_liquid", True) is not True:
                raise ValueError(f"Credit card account {name!r} is always liquid: is_liquid must be true or missing")

        accounts = {}
        sections = [
            *((AccountType(t), at_accounts, Account, None) for t, at_accounts in data.items()),
            *((AccountType(t), at_accounts, Account, None) for t, at_accounts in built_in_data.items()),
            *debt_sections,
            (AccountType.LIABILITY, credit_cards_data, CreditCardAccount, None),
        ]
        for acc_type, at_accounts, acc_cls, role in sections:
            for name, acc_d in (at_accounts or {}).items():
                if name in accounts:
                    raise ValueError(f"Duplicated account name: {name!r}")
                if name in RESERVED:
                    raise ValueError(f"{name!r} is reserved and cannot be an account name")
                fields = {
                    "name": name,
                    "description": acc_d["description"],
                    "acc_type": acc_type,
                    "currency": currency_of(name, acc_d),
                    "initial_amount": initial_amount_of(name, acc_type, acc_d),
                    "is_liquid": is_liquid_of(name, acc_d) or acc_cls is CreditCardAccount,
                    "initial_date": initial_date_of(name, acc_d),
                    "checks": checks_of(name, acc_d),
                    "interest_frequency": interest_frequency_of(name, acc_d),
                    "built_in": name in BUILT_IN_ACCOUNTS or acc_cls is DebtAccount,
                }
                if acc_cls is CreditCardAccount:
                    fields[CLOSING_DATES] = acc_d.get(CLOSING_DATES)
                if (name == INTERMEDIARY or name in BUILT_IN_DEBTS) and not fields["currency"].is_base_currency:
                    raise ValueError(f"The built-in account {name!r} must be in the base currency")
                if name in investments_data:
                    investments, balance_accounts = InvestmentAccount.config_from_dict(
                        name, investments_data[name], (initial_prices or {}).get(name, {})
                    )
                    fields["initial_amount"] = sum(i["total_amount"] for i in investments.values())
                    accounts[name] = InvestmentAccount(
                        **fields, investments=investments, balance_accounts=balance_accounts
                    )
                elif acc_cls is DebtAccount or name in BUILT_IN_DEBTS:
                    role, kind = BUILT_IN_DEBTS.get(name, (role, CreditorKind.PERSON))
                    own = creditors_of(creditors, role, kind, with_amounts=fields["currency"].is_base_currency)
                    accounts[name] = DebtAccount(**fields, role=role, creditors=own, kind=kind)
                    accounts[name].initial_amount = accounts[name].balance_of(sum(c.amount for c in own.values()))
                else:
                    accounts[name] = acc_cls(**fields)

        unknown = sorted(set(investments_data) - set(accounts))
        if unknown:
            raise ValueError(f"The investments YAML has accounts not in the accounts YAML: {unknown}")
        for account in accounts.values():
            if isinstance(account, InvestmentAccount):
                account.check_balance_accounts(accounts)
        return accounts


def _parse_date(value, error: str) -> dt.date | None:
    """A date of a YAML: a date, its ISO text or None."""
    if value is None or isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"{error}: {value!r}") from None


def previous_month_of_yaml(data: dict | None, today: dt.date | None = None) -> str | None:
    """
    The top-level PREVIOUS_MONTH of the accounts YAML data (YYYY-MM), if any: the last
    past month left out of the movements. It must be before the current month.
    """
    data = data or {}
    if INITIAL_DATE in data:
        raise ValueError(f"The accounts YAML top-level {INITIAL_DATE!r} is replaced by {PREVIOUS_MONTH!r} (YYYY-MM)")
    value = data.get(PREVIOUS_MONTH)
    if value is None:
        return None
    month = parse_month(value, f"{PREVIOUS_MONTH} of the accounts YAML")
    current = (today or dt.date.today()).strftime("%Y-%m")
    if month >= current:
        raise ValueError(f"The {PREVIOUS_MONTH} of the accounts YAML ({month}) must be a past month, before {current}")
    return month


def initial_week(previous_month: str) -> Week:
    """
    The week of the initial movements of the accounts: the last one of the previous
    month (see weeks.Week: of the month of its Thursday). Nothing else happens in it.
    """
    return Week.of_month(previous_month)[-1]


def load_previous_month(path: str) -> str | None:
    """The top-level previous month of the accounts YAML at this path (see previous_month_of_yaml)."""
    return previous_month_of_yaml(_load_yaml(path))


CLOSING_DATES = "closing_dates"  # key of a credit card in the credit cards YAML


@dataclass
class CreditCardAccount(Account):
    """
    Liability account of a credit card: what is owed on it. Always liquid. Its
    `closing_dates` are the statement closing dates set by hand: YYYY-MM month to its
    date, in that month or the next one, later in each month (see closing_date for the
    other months).
    """

    closing_dates: dict[str, dt.date] = field(default_factory=dict)

    def __post_init__(self):
        super().__post_init__()
        if self.acc_type != AccountType.LIABILITY:
            raise ValueError(f"Credit card account {self.name!r} must be a liability account")
        self.is_liquid = True
        self.closing_dates = check_closing_dates(self.name, self.closing_dates)

    def closing_date(self, month: str) -> dt.date:
        """
        The statement closing date of a YYYY-MM month: the one set for it, else that of the
        last month before it with one, as many months later (on the 1st of the month after
        if that month hasn't that day: a 31st, then the 1st of March in February), else the
        last day of the month.
        """
        if month in self.closing_dates:
            return self.closing_dates[month]
        earlier = [m for m in self.closing_dates if m < month]
        if not earlier:
            return month_last_day(month)
        last = max(earlier)
        return months_after(self.closing_dates[last], month_index(month) - month_index(last))

    def is_closing_set(self, month: str) -> bool:
        """Whether the closing date of a month was set by hand, not autocompleted."""
        return month in self.closing_dates

    def statement_month(self, date: dt.date) -> str:
        """
        The YYYY-MM month of the statement a charge on this date is billed in: the first one
        closing on or after it (see closing_date), from the month before its own, since a
        closing date can be in the month after its own.
        """
        month = add_months(date.strftime("%Y-%m"), -1)
        while date > self.closing_date(month):
            month = next_month(month)
        return month


def month_index(month: str) -> int:
    """A YYYY-MM month as a count of months, to subtract them."""
    return int(month[:4]) * 12 + int(month[5:]) - 1


def add_months(month: str, months: int) -> str:
    """The YYYY-MM month this many months after another one (before it, if negative)."""
    year, mon = divmod(month_index(month) + months, 12)
    return f"{year:04d}-{mon + 1:02d}"


def month_last_day(month: str) -> dt.date:
    """The last day of a YYYY-MM month."""
    year, mon = int(month[:4]), int(month[5:])
    return dt.date(year, mon, calendar.monthrange(year, mon)[1])


def months_after(date: dt.date, months: int) -> dt.date:
    """
    The same day this many months later, or the 1st of the month after that one if it
    hasn't that day (the 31st of January a month later is the 1st of March).
    """
    year, mon = divmod(date.month - 1 + months, 12)
    year, mon = date.year + year, mon + 1
    if date.day <= calendar.monthrange(year, mon)[1]:
        return dt.date(year, mon, date.day)
    return dt.date(year + mon // 12, mon % 12 + 1, 1)


def check_closing_dates(name: str, values) -> dict[str, dt.date]:
    """
    The statement closing dates of a credit card (YYYY-MM month to date), validated and
    sorted: each in its month or the next one, and later in each month.
    """
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise ValueError(f"Credit card {name!r} {CLOSING_DATES} must map YYYY-MM months to dates: {values!r}")  # noqa: TRY004 (a bad config value)
    dates = {}
    for key, value in values.items():
        month = parse_month(key, f"month of the {CLOSING_DATES} of the credit card {name!r}")
        if month in dates:
            raise ValueError(f"Credit card {name!r} repeats the closing date of {month}")
        date = _parse_date(value, f"Credit card {name!r} has an invalid closing date for {month}")
        if date is None:
            raise ValueError(f"Credit card {name!r} has no closing date for {month}: remove the month instead")
        if date.strftime("%Y-%m") not in {month, next_month(month)}:
            raise ValueError(
                f"The closing date of {month} of the credit card {name!r} ({date}) must be in that month or the next one"
            )
        dates[month] = date
    dates = dict(sorted(dates.items()))
    for (m1, d1), (m2, d2) in pairwise(dates.items()):
        if d2 <= d1:
            raise ValueError(
                f"The closing date of {m2} of the credit card {name!r} ({d2}) must be after that of {m1} ({d1})"
            )
    return dates


@dataclass
class Investment:
    """
    An investment (a bond, a stock, a fund...) held in an investment account. Its
    type is None if unknown: only in the ledger, not in the investments YAML.
    """

    name: str
    type: InvestmentType | None

    def __post_init__(self):
        if self.type is not None:
            self.type = InvestmentType(self.type)


@dataclass
class InvestmentAccount(Account):
    """
    Asset account that holds investments: a dict of investment name to its
    `investment` (Investment), `total_amount` ($) and `total_quantity` (float).
    A `total_quantity` never drops below 0.0. One with capital repaid also has the
    percentage of its original capital `repaid`. Its `results` are the totals of
    other movements about an investment, such as its dividends or broker fees:
    investment name to base movement name to total ($). Its `balance_accounts` are
    the only accounts it moves money with (see interacts_with); None for any.
    """

    investments: dict[str, dict] = field(default_factory=dict)
    results: dict[str, dict[str, float]] = field(default_factory=dict)
    balance_accounts: tuple[str, ...] | None = None

    def __post_init__(self):
        super().__post_init__()
        for name, holding in self.investments.items():
            holding["total_quantity"] = self._checked_quantity(name, holding["total_quantity"])

    def interacts_with(self, account: Account) -> bool:
        """
        Whether a movement can have this account on its other side: one of its
        `balance_accounts`, if it has them. They only limit the regular accounts: the
        built-in ones and the other investment accounts are never left out.
        """
        return self.balance_accounts is None or not self.limits(account) or account.name in self.balance_accounts

    @staticmethod
    def limits(account: Account) -> bool:
        """Whether it is a regular account, one that `balance_accounts` can list or leave out."""
        return not account.built_in and not isinstance(account, InvestmentAccount)

    def check_balance_accounts(self, accounts: dict[str, Account]) -> None:
        """Its `balance_accounts` must be regular accounts of these."""
        for name in self.balance_accounts or ():
            account = accounts.get(name)
            what = f"Investment account {self.name!r} {BALANCE_ACCOUNTS}"
            if account is None:
                raise ValueError(f"{what} has an unknown account: {name!r}")
            if not self.limits(account):
                raise ValueError(f"{what} only lists regular accounts, not {name!r}: that one is never left out")

    def _checked_quantity(self, name: str, quantity: float) -> float:
        if quantity < -1e-9:
            raise ValueError(
                f"The quantity of {name!r} in the account '{self.name}' cannot be negative: {quantity}"
            )
        return float(quantity) if quantity > 1e-9 else 0.0  # sums of quantities leave tiny float residues

    def add_investment(self, investment: Investment, amount: float, quantity: float) -> None:
        """
        Adds an amount ($) and a quantity (negative to take out) to an investment,
        which is added to the account if new.
        """
        holding = self.investments.get(investment.name)
        if holding is None:
            holding = {"investment": investment, "total_amount": 0.0, "total_quantity": 0.0}
        elif investment.type is None:
            pass  # the type it already has
        elif holding["investment"].type is None:
            holding["investment"] = investment
        elif holding["investment"].type != investment.type:
            raise ValueError(
                f"Investment {investment.name!r} in the account '{self.name}' is a "
                f"{holding['investment'].type.value}, not a {investment.type.value}"
            )
        new_quantity = self._checked_quantity(
            investment.name, holding["total_quantity"] + quantity
        )
        holding["total_amount"] += amount
        holding["total_quantity"] = new_quantity
        self.investments[investment.name] = holding

    def add_result(self, name: str, base_movement: str, amount: float) -> None:
        """Adds an amount to the total of a base movement for one of its investments."""
        if name not in self.investments:
            raise ValueError(f"Investment {name!r} is not in the account '{self.name}'")
        totals = self.results.setdefault(name, {})
        totals[base_movement] = totals.get(base_movement, 0.0) + amount

    @staticmethod
    def config_from_dict(
        acc_name: str, data: dict | None, prices: dict[str, float] | None = None
    ) -> tuple[dict[str, dict], tuple[str, ...] | None]:
        """
        The investments (see investments_from_dict) and `balance_accounts` of an
        account from its investments YAML dict, of those two keys. Without
        `balance_accounts` it moves money with any account; with an empty list, only
        with the ones that are never left out (see interacts_with).
        """
        data = {} if data is None else data
        if not isinstance(data, dict):
            raise ValueError(f"Investment account {acc_name!r} must be a mapping of {INVESTMENTS} and {BALANCE_ACCOUNTS}")  # noqa: TRY004 (a bad config value)
        unknown = sorted(str(k) for k in set(data) - {INVESTMENTS, BALANCE_ACCOUNTS})
        if unknown:
            raise ValueError(
                f"Investment account {acc_name!r} has unknown keys {unknown}: "
                f"its investments go under {INVESTMENTS!r}"
            )
        investments = data.get(INVESTMENTS) or {}
        if not isinstance(investments, dict):
            raise ValueError(f"The {INVESTMENTS} of the account {acc_name!r} must be a mapping of name: type")  # noqa: TRY004 (a bad config value)
        balance_accounts = data.get(BALANCE_ACCOUNTS)
        if BALANCE_ACCOUNTS in data and not isinstance(balance_accounts, list):
            raise ValueError(f"The {BALANCE_ACCOUNTS} of the account {acc_name!r} must be a list: {balance_accounts!r}")
        if balance_accounts is not None and len(set(balance_accounts)) != len(balance_accounts):
            raise ValueError(f"The {BALANCE_ACCOUNTS} of the account {acc_name!r} are repeated: {balance_accounts}")
        return (
            InvestmentAccount.investments_from_dict(acc_name, investments, prices),
            None if balance_accounts is None else tuple(balance_accounts),
        )

    @staticmethod
    def investments_from_dict(acc_name: str, data: dict, prices: dict[str, float] | None = None) -> dict[str, dict]:
        """
        Investments of an account from its investments YAML dict. An investment is
        either a dict, with its type and initial `quantity`, or just its type (a str),
        with no initial quantity. Its initial amount is that quantity at its initial
        price (of `prices`, investment name to price), required with a quantity. A dict can
        also have the percentage of its original capital already `repaid` before its first
        movement here, under 100, kept in its holding.
        """
        prices = prices or {}
        investments = {}
        for inv_name, inv_d in data.items():
            inv_name = str(inv_name)  # YAML keys may be numbers
            if isinstance(inv_d, str):
                inv_d = {"type": inv_d}
            if not isinstance(inv_d, dict) or not inv_d.get("type"):
                raise ValueError(f"Investment {inv_name!r} of the account {acc_name!r} must have a type")
            what = f"Investment {inv_name!r} of the account {acc_name!r}"
            unknown = sorted(set(inv_d) - {"type", "quantity", REPAID})
            if "amount" in unknown:
                raise ValueError(
                    f"{what} has an amount: its initial amount is its quantity at its initial price, "
                    f"in the prices CSV ({PREVIOUS_MONTH!r} as its date)"
                )
            if unknown:
                raise ValueError(f"{what} has unknown keys {unknown}")
            try:
                inv_type = InvestmentType(inv_d["type"])
            except ValueError:
                raise ValueError(
                    f"{what} has an unknown type: "
                    f"{inv_d['type']!r} (must be one of {[t.value for t in InvestmentType]})"
                ) from None
            quantity = inv_d.get("quantity", 0.0)
            if isinstance(quantity, bool) or not isinstance(quantity, (int, float)):
                raise ValueError(f"{what} quantity must be a number: {quantity!r}")  # noqa: TRY004 (a bad config value)
            if quantity and inv_name not in prices:
                raise ValueError(
                    f"{what} has an initial quantity but no initial price: add it to the prices CSV "
                    f"({PREVIOUS_MONTH!r} as its date)"
                )
            repaid = inv_d.get(REPAID, 0.0)
            if isinstance(repaid, bool) or not isinstance(repaid, (int, float)) or not 0 <= repaid < 100:
                raise ValueError(f"{what} {REPAID} must be a percentage from 0 to under 100: {repaid!r}")
            investments[inv_name] = {
                "investment": Investment(name=inv_name, type=inv_type),
                "total_amount": round(float(quantity) * prices.get(inv_name, 0.0), 2),
                "total_quantity": float(quantity),
                **({REPAID: float(repaid)} if repaid else {}),
            }
        return investments


def interact(acc_a: Account, acc_b: Account) -> bool:
    """Whether two accounts can be the sides of a movement (see InvestmentAccount.interacts_with)."""
    return all(
        not isinstance(acc, InvestmentAccount) or acc.interacts_with(other)
        for acc, other in ((acc_a, acc_b), (acc_b, acc_a))
    )


def check_interact(acc_a: Account, acc_b: Account, move_date) -> None:
    """Raise if two accounts can't be the sides of a movement (see interact)."""
    if interact(acc_a, acc_b):
        return
    held, other = (acc_a, acc_b) if isinstance(acc_a, InvestmentAccount) and not acc_a.interacts_with(acc_b) else (acc_b, acc_a)
    allowed = ", ".join(held.balance_accounts) or "no regular accounts"
    raise ValueError(f"{held.name} cannot move money with {other.name}, only with {allowed} ({move_date})")


def rounds_to_zero(amount: float) -> bool:
    """Whether an amount shows as 0.00: sums of many amounts leave tiny float residues."""
    return round(amount, 2) == 0


@dataclass
class Creditor:
    """
    Someone we have debts with in a debt account: the amount is positive if we
    owe them (a creditor) and negative if they owe us (a debtor).
    """

    name: str
    amount: float
    kind: CreditorKind = CreditorKind.PERSON
    expected: DebtRole | None = None  # the role they should have, if any
    # Of a service: the base movement its values of the services CSV are owed with, if any
    base_movement: str | None = None

    @property
    def is_creditor(self) -> bool:
        """We owe them (at least a cent)."""
        return self.amount > 0 and not rounds_to_zero(self.amount)

    @property
    def is_debtor(self) -> bool:
        """They owe us (at least a cent)."""
        return self.amount < 0 and not rounds_to_zero(self.amount)

    @property
    def roles(self) -> tuple[DebtRole, ...]:
        """
        The roles of the debt accounts they can be in (see DebtAccount.role), in every
        currency: only their expected role, if any, else both, the debts first.
        """
        return (self.expected,) if self.expected else (DebtRole.CREDITOR, DebtRole.DEBTOR)

    @property
    def initial_role(self) -> DebtRole:
        """The role of the debt account of their initial amount: their only one, else creditor if we owe them."""
        return self.roles[0] if len(self.roles) == 1 or self.amount >= 0 else DebtRole.DEBTOR

    @property
    def meets_expected(self) -> bool:
        """Not in the opposite role to the expected one (being settled meets either)."""
        if self.expected == DebtRole.CREDITOR:
            return not self.is_debtor
        if self.expected == DebtRole.DEBTOR:
            return not self.is_creditor
        return True


# The sections of the creditors YAML: the companies only come from the work history.
CREDITOR_SECTIONS = (CreditorKind.PERSON, CreditorKind.SERVICE)
# The expected role of each kind of creditor, unless set in the creditors YAML.
DEFAULT_EXPECTED = {
    CreditorKind.PERSON: None,
    CreditorKind.SERVICE: DebtRole.CREDITOR,
    CreditorKind.COMPANY: DebtRole.DEBTOR,
}


def creditors_of(
    creditors: dict[str, Creditor], role: DebtRole, kind: CreditorKind, with_amounts: bool,
) -> dict[str, Creditor]:
    """
    The creditors of a debt account of this role and kind: those of the kind who can be in
    it (see Creditor.roles), with their initial amount only `with_amounts` (in the base
    currency, the one of the initial amounts) and if it is the role of it (see
    Creditor.initial_role).
    """
    return {
        name: replace(c, amount=c.amount if with_amounts and c.initial_role == role else 0.0)
        for name, c in creditors.items() if c.kind == kind and role in c.roles
    }


@dataclass
class DebtAccount(Account):
    """
    Account that tracks debts with other people, as a dict of each Creditor's name to
    the Creditor, always as what we owe them (negative: what they owe us), in the
    currency of the account. Of the role of the people in it: a liability of creditors
    (what we owe, a debt account) or an asset of debtors (what we are owed, a loan
    account); either total can have the other sign. Of one kind of creditors: the people
    (the debt accounts of the currencies), the services (SeD and SeL) or the companies
    (Wo), see BUILT_IN_DEBTS.
    """

    role: DebtRole = DebtRole.CREDITOR
    creditors: dict[str, Creditor] = field(default_factory=dict)
    kind: CreditorKind = CreditorKind.PERSON

    def __post_init__(self):
        super().__post_init__()
        if self.acc_type != ROLE_TYPES[self.role]:
            kind = ROLE_TYPES[self.role].value
            raise ValueError(
                f"Debt account {self.name!r} of {self.role.value}s must be {'an' if kind[0] in 'aeiou' else 'a'} {kind} account"
            )
        self._check_positivity = lambda _: True
        self._check_positivity_vect = np.vectorize(self._check_positivity)
        self.unassigned = 0.0  # added debt whose comment names no one
        self.unassigned_comments: dict[str, float] = {}  # that debt by comment
        self.named: set[str] = set()  # who the added debt named: who used the account

    def creditor_in(self, comment: str) -> str | None:
        """
        The creditor or debtor named in a movement comment, as a whole word (ignoring
        case): the earliest one, and the longest one there, if several.
        """
        found = [
            (m.start(), -len(name), name)
            for name in self.creditors
            if (m := re.search(rf"(?<!\w){re.escape(name)}(?!\w)", comment, re.IGNORECASE))
        ]
        return min(found)[2] if found else None

    def add_debt(self, name: str | None, amount: float, comment: str = "") -> None:
        """
        Adds an amount to what we owe someone (negative: to what they owe us), or
        to the unassigned debt without a name, keeping the movement's comment.
        """
        if name is None:
            self.unassigned += amount
            self.unassigned_comments[comment] = self.unassigned_comments.get(comment, 0.0) + amount
        else:
            self.creditors[name].amount += amount
            self.named.add(name)

    def balance_of(self, owed: float) -> float:
        """The balance of the account of this much owed by us: its opposite for an asset."""
        return owed if self.acc_type == AccountType.LIABILITY else -owed

    def get_creditors(self) -> dict[str, Creditor]:
        """The ones we owe."""
        return {n: c for n, c in self.creditors.items() if c.is_creditor}

    def get_debtors(self) -> dict[str, Creditor]:
        """The ones that owe us."""
        return {n: c for n, c in self.creditors.items() if c.is_debtor}

    @staticmethod
    def _expected_of(name: str, value) -> DebtRole | None:
        """An expected role from the creditors YAML: null for none."""
        if value is None:
            return None
        try:
            return DebtRole(value)
        except ValueError:
            raise ValueError(
                f"Creditor {name!r} has an unknown expected role: {value!r} "
                f"(must be {[r.value for r in DebtRole]} or null)"
            ) from None

    def get_kind(self, kind: CreditorKind) -> dict[str, Creditor]:
        """The people, services or companies."""
        return {n: c for n, c in self.creditors.items() if c.kind == kind}

    @staticmethod
    def creditors_from_dict(data: dict, companies: list[str] | None = None) -> dict[str, Creditor]:
        """
        The creditors of the debt accounts from the creditors YAML dict, shared by all of
        them (see creditors_of): a section per kind (`people`, `services`) of name:
        initial debt (positive: we owe them), or name: a dict of `amount` and `expected`
        (`creditor`, `debtor` or null for none; the kind's default if missing), and for a
        service the `base_movement` of its values of the services CSV. The `companies` of
        the work history are added with no initial debt.
        """
        if not isinstance(data, dict):
            raise ValueError("The creditors YAML must be a mapping")  # noqa: TRY004 (a bad config value)
        sections = [k.value for k in CREDITOR_SECTIONS]
        unknown = sorted(str(k) for k in set(data) - set(sections))
        if unknown:
            raise ValueError(
                f"The creditors YAML has unknown sections {unknown} (must be {sections}): its people and "
                "services are at the top level, shared by all the debt accounts"
            )
        creditors = {}
        for kind in CREDITOR_SECTIONS:
            section = data.get(kind.value) or {}
            if not isinstance(section, dict):
                raise ValueError(f"The {kind.value} of the creditors YAML must be a mapping of name: amount")  # noqa: TRY004 (a bad config value)
            for name, value in section.items():
                name = str(name)  # YAML keys may be numbers
                amount, expected, base_movement = value, DEFAULT_EXPECTED[kind], None
                if isinstance(value, dict):
                    keys = {"amount", "expected"} | ({"base_movement"} if kind == CreditorKind.SERVICE else set())
                    extra = sorted(str(k) for k in set(value) - keys)
                    if extra:
                        raise ValueError(f"Creditor {name!r} has unknown keys {extra}")
                    amount = value.get("amount", 0.0 if "base_movement" in value else None)
                    if "expected" in value:
                        expected = DebtAccount._expected_of(name, value["expected"])
                    base_movement = value.get("base_movement")
                    if "base_movement" in value and not isinstance(base_movement, str):
                        raise ValueError(
                            f"Creditor {name!r} base_movement must be a name: {base_movement!r}"
                        )
                if isinstance(amount, bool) or not isinstance(amount, (int, float)):
                    raise ValueError(  # noqa: TRY004 (a bad config value)
                        f"Creditor {name!r} amount must be a number: {amount!r}"
                    )
                if name in creditors:
                    raise ValueError(
                        f"Creditor {name!r} is in both "
                        f"{creditors[name].kind.value} and {kind.value}"
                    )
                creditors[name] = Creditor(
                    name=name, amount=float(amount), kind=kind, expected=expected, base_movement=base_movement,
                )
        for name in companies or []:
            if name not in creditors:
                creditors[name] = Creditor(
                    name=name, amount=0.0, kind=CreditorKind.COMPANY,
                    expected=DEFAULT_EXPECTED[CreditorKind.COMPANY],
                )
            elif creditors[name].kind != CreditorKind.COMPANY:
                raise ValueError(
                    f"Creditor {name!r} is a company of the work "
                    f"history, but it is in {creditors[name].kind.value}"
                )
        return creditors


def is_foreign(account: Account) -> bool:
    """An account in another currency, but the equity and investment ones: revalued with it (see store._result_rows)."""
    return (
        not account.currency.is_base_currency and account.acc_type != AccountType.EQUITY
        and not isinstance(account, InvestmentAccount)
    )


def is_role_account(account: Account, role: DebtRole) -> bool:
    """A debt account of this role (see DebtAccount.role), of any currency."""
    return isinstance(account, DebtAccount) and account.role == role


def foreign_debt(accounts: dict[str, Account], names) -> DebtAccount | None:
    """The debt account in another currency among these account names, if any."""
    found = (accounts.get(n) for n in names)
    return next((a for a in found if isinstance(a, DebtAccount) and is_foreign(a)), None)


# Whether an account is of the kind each special side takes, with its display name.
SPECIAL_SIDES: dict[str, Callable[[Account], bool]] = {
    INVESTMENT: lambda a: isinstance(a, InvestmentAccount),
    CREDIT_CARD: lambda a: isinstance(a, CreditCardAccount),
    FOREIGN_CURRENCY: is_foreign,
    DEBT_SIDE: lambda a: is_role_account(a, DebtRole.CREDITOR),
    LOAN_SIDE: lambda a: is_role_account(a, DebtRole.DEBTOR),
}
SPECIAL_LABELS = {
    INVESTMENT: "Investment", CREDIT_CARD: "Credit card", FOREIGN_CURRENCY: "Foreign currency",
    DEBT_SIDE: "Debt", LOAN_SIDE: "Loan",
}


def special_of(account: Account) -> str | None:
    """INVESTMENT or CREDIT_CARD for investment and credit card accounts, else None."""
    return next((s for s in (INVESTMENT, CREDIT_CARD) if SPECIAL_SIDES[s](account)), None)


@dataclass
class ResultType:
    """Ledger hierarchical result type."""

    id: int
    name: str
    long_name: str
    description: str
    built_in: bool = False  # set by pledger itself, with ids of their own
    # Its gains and losses rely on being employed (e.g. the salary and its taxes): left out of
    # the expenses that equity covers (see the Results tab), as they would stop with the job
    employment: bool = False

    def __post_init__(self):
        if self.id <= 0:
            raise ValueError(f"The ResultType id must be 1-indexed. Value seen: {self.id}")
        if self.employment and self.built_in:
            raise ValueError(f"Result type {self.name!r} is built-in: it can't be tagged {EMPLOYMENT!r}")


@dataclass
class MovementBase:
    """Ledger money movement base."""

    name: str
    description: str
    acc_debit: Account | None
    acc_credit: Account | None
    result_type: ResultType | None
    built_in: bool = False  # set by pledger itself: cannot be picked or deleted by hand
    debit_special: str | None = None  # one of RESERVED: the debit side takes any such account
    credit_special: str | None = None  # one of RESERVED: the credit side takes any such account

    def __post_init__(self):
        self.move_type = MovementType.from_accounts(
            acc_debit=self.acc_debit,
            acc_credit=self.acc_credit,
        )
        self.debit_fixed = self.acc_debit is not None
        self.credit_fixed = self.acc_credit is not None

        for fixed, special in ((self.debit_fixed, self.debit_special), (self.credit_fixed, self.credit_special)):
            if special is not None and special not in SPECIAL_SIDES:
                raise ValueError(f"Base movement '{self.name}' has an unknown special side: {special!r}")
            if fixed and special:
                raise ValueError(
                    f"Base movement '{self.name}' cannot have both a fixed account "
                    f"and {special} on the same side"
                )

        if (self.move_type == MovementType.TRANSFER) != (self.result_type is None):
            raise ValueError(
                f"Base movement '{self.name}' must have a result type if and only if "
                f"it is a gain or a loss (it is a {self.move_type.value})"
            )
        # A built-in result type only has built-in base movements, but a regular one may have
        # some too (listed under the `built_in` key by its name, see load_yaml)
        if self.result_type is not None and self.result_type.built_in and not self.built_in:
            raise ValueError(f"Base movement '{self.name}' must be built-in, as its result type is")

    def side(self, ledger_side: LedgerSide) -> str | None:
        """
        What a side takes: its fixed account name, one of RESERVED (any such account,
        see SPECIAL_SIDES) or None (any account).
        """
        if ledger_side == LedgerSide.DEBIT:
            acc, special = self.acc_debit, self.debit_special
        else:
            acc, special = self.acc_credit, self.credit_special
        return acc.name if acc is not None else special

    @classmethod
    def load_yaml(
        cls,
        path: str,
        accounts: dict[str, Account],
    ) -> tuple[dict[str, MovementBase], dict[int, ResultType]]:
        """
        Load MovementBases and ResultTypes from YAML path. A base movement is either
        a dict or just its description (a str), with no fixed accounts.

        The top-level `built_in` key has the same structure (its `result_types` next to
        a `transfer` dict): those base movements and result types are built-in, reserved
        for pledger itself. An entry of its `result_types` named like a regular result type
        only has `base_movements`: built-in ones of that regular result type. Each result
        type names the one right before it in its `after` (see result_type_order): their
        ids, shared by built-in and other ones, are their positions in that chain, from 1
        to N. A regular result type can set `employment: true` (see ResultType).
        """
        data = _load_yaml(path)
        built_in_data = dict(data.get(BUILT_IN) or {})
        unknown = sorted(set(built_in_data) - {"result_types", MovementType.TRANSFER.value})
        if unknown:
            raise ValueError(f"The base movements YAML {BUILT_IN!r} key only has 'result_types' and 'transfer', not {unknown}")
        built_in = dict(built_in_data.get("result_types") or {})

        def employment_of(name: str, rt_dict: dict) -> bool:
            employment = rt_dict.get(EMPLOYMENT, False)
            if not isinstance(employment, bool):
                raise ValueError(f"Result type {name!r} must set {EMPLOYMENT!r} to true or false, not {employment!r}")  # noqa: TRY004 (a bad data value)
            return employment

        def result_types_of(rt_dicts: dict, is_built_in: bool) -> dict[int, ResultType]:
            return {
                ids[name]: ResultType(
                    id=ids[name],
                    name=name,
                    long_name=rt_dict["long_name"],
                    description=rt_dict["description"],
                    built_in=is_built_in,
                    employment=employment_of(name, rt_dict),
                )
                for name, rt_dict in rt_dicts.items()
            }

        def sections_of(rt_dicts: dict, result_types: dict[int, ResultType]) -> list[tuple]:
            """Gains and losses, grouped by ResultType."""
            sections = [
                (result_types[ids[name]], move_type, mt_base_moves)
                for name, rt in rt_dicts.items()
                for move_type, mt_base_moves in (rt.get("base_movements") or {}).items()
            ]
            if any(
                move_type not in {MovementType.GAIN.value, MovementType.LOSS.value}
                for _, move_type, _ in sections
            ):
                raise ValueError(
                    "Result types base_movements must only include 'gain' and 'loss' dicts"
                )
            return sections

        built_in_transfers = built_in_data.get(MovementType.TRANSFER.value)
        # The built-in base movements of regular result types: only their base_movements
        extending = {name: rt or {} for name, rt in built_in.items() if name in data["result_types"]}
        for name, rt_dict in extending.items():
            other = sorted(set(rt_dict or {}) - {"base_movements"})
            if other:
                raise ValueError(
                    f"Result type {name!r} isn't built-in: under the {BUILT_IN!r} key it only has "
                    f"its own built-in 'base_movements', not {other}"
                )
        built_in = {name: rt for name, rt in built_in.items() if name not in extending}
        all_rts = {**data["result_types"], **built_in}
        for name, rt_dict in all_rts.items():
            if "id" in rt_dict:
                raise ValueError(
                    f"Result type {name!r} must not set 'id': ids are given by the chain of {AFTER!r}"
                )
            if AFTER not in rt_dict:
                raise ValueError(
                    f"Result type {name!r} needs an {AFTER!r}: the result type right before it, {FIRST} or {LAST}"
                )
        # The ids, 1 to N, built-in ones included: their positions in the chain
        ids = {
            name: i for i, name in enumerate(
                result_type_order({n: str(rt[AFTER]) for n, rt in all_rts.items()}), 1
            )
        }
        result_types = {
            **result_types_of(data["result_types"], is_built_in=False),
            **result_types_of(built_in, is_built_in=True),
        }

        sections = [
            *((rt, mt, bms, False) for rt, mt, bms in sections_of(data["result_types"], result_types)),
            (None, MovementType.TRANSFER.value, data.get("transfer"), False),
            *((rt, mt, bms, True) for rt, mt, bms in sections_of({**built_in, **extending}, result_types)),
            (None, MovementType.TRANSFER.value, built_in_transfers, True),
        ]

        move_bases = {}
        for result_type, move_type, mt_base_moves, is_built_in in sections:
            move_type = MovementType(move_type)
            for name, base_move_d in (mt_base_moves or {}).items():
                if name in move_bases:
                    raise ValueError(f"Duplicated base movement name: {name!r}")
                if isinstance(base_move_d, str):
                    base_move_d = {"description": base_move_d}
                if "built_in" in base_move_d:
                    raise ValueError(
                        f"Base movement {name!r} must not set 'built_in': "
                        "list it under the top-level 'built_in' key instead"
                    )
                if EMPLOYMENT in base_move_d:
                    raise ValueError(f"Base movement {name!r} must not set {EMPLOYMENT!r}: set it on its result type instead")
                acc_debit = _coalesce_mt_account(accounts, move_type, base_move_d, LedgerSide.DEBIT)
                acc_credit = _coalesce_mt_account(accounts, move_type, base_move_d, LedgerSide.CREDIT)
                move_bases[name] = MovementBase(
                    name=name,
                    description=base_move_d["description"],
                    acc_debit=acc_debit,
                    acc_credit=acc_credit,
                    result_type=result_type,
                    built_in=is_built_in,
                    debit_special=_special_side(acc_debit, base_move_d.get("debit")),
                    credit_special=_special_side(acc_credit, base_move_d.get("credit")),
                )

        return move_bases, result_types


@dataclass
class Movement:
    """Ledger money movement."""

    move_date: dt.date
    move_base: MovementBase
    input_acc_debit: Account
    input_acc_credit: Account
    amount: float  # ? in base currency

    def __post_init__(self):
        self.move_type = self.move_base.move_type

        c_gain = self.input_acc_credit.acc_type == AccountType.EQUITY
        c_loss = self.input_acc_debit.acc_type == AccountType.EQUITY

        if self.move_type == MovementType.GAIN:
            if not (c_gain and not c_loss):
                raise ValueError("Movement type must match")
            if self.move_base.debit_fixed:
                assert_accounts(
                    LedgerSide.DEBIT,
                    self.input_acc_debit,
                    self.move_base.acc_debit,
                    self.move_date,
                )
        elif self.move_type == MovementType.LOSS:
            if not (c_loss and not c_gain):
                raise ValueError("Movement type must match")
            if self.move_base.credit_fixed:
                assert_accounts(
                    LedgerSide.CREDIT,
                    self.input_acc_credit,
                    self.move_base.acc_credit,
                    self.move_date,
                )
        elif self.move_type == MovementType.TRANSFER:
            if c_loss or c_gain:
                raise ValueError("Movement type must match")
            if self.move_base.debit_fixed:
                assert_accounts(
                    LedgerSide.DEBIT,
                    self.input_acc_debit,
                    self.move_base.acc_debit,
                    self.move_date,
                )
            if self.move_base.credit_fixed:
                assert_accounts(
                    LedgerSide.CREDIT,
                    self.input_acc_credit,
                    self.move_base.acc_credit,
                    self.move_date,
                )
        else:
            raise ValueError(f"Unknown movement type: {self.move_type}")

        for ledger_side, input_acc, special in (
            (LedgerSide.DEBIT, self.input_acc_debit, self.move_base.debit_special),
            (LedgerSide.CREDIT, self.input_acc_credit, self.move_base.credit_special),
        ):
            if not special:
                continue
            kind = SPECIAL_LABELS[special].lower()
            if not SPECIAL_SIDES[special](input_acc):
                raise ValueError(
                    f"{ledger_side.value.capitalize()} account must be "
                    f"{'an' if kind[0] in 'aeiou' else 'a'} {kind} account: {input_acc.name} is not ({self.move_date})"
                )

        check_interact(self.input_acc_debit, self.input_acc_credit, self.move_date)

        self.acc_debit = self.input_acc_debit
        self.acc_credit = self.input_acc_credit


# * ---------------------------------------


def parse_month(value, what: str) -> str:
    """A month as YYYY-MM, from that text or a date (whose month is taken)."""
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m")
    value = str(value).strip()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise ValueError(f"Invalid {what}: {value!r} (must be YYYY-MM)")
    return value


def next_month(month: str) -> str:
    """The month after a YYYY-MM month."""
    return add_months(month, 1)


@dataclass
class AuditEntry:
    """
    An account in an audit: the balance `inputted` by hand and the `actual` one then, in
    `currency`, and their `difference`, 0 if they match. With a correction accepted, its
    `base_movement`, its `amount` in the base currency and its `movement_id`.
    """

    account: str
    currency: str
    inputted: float
    actual: float
    difference: float
    base_movement: str | None = None
    amount: float | None = None
    movement_id: str | None = None

    @property
    def matches(self) -> bool:
        return self.difference == 0

    @property
    def corrected(self) -> bool:
        return self.base_movement is not None


@dataclass
class Audit:
    """The balances checked by hand on a date and time, by account, as they were compared then."""

    id: int
    date: dt.datetime
    entries: list[AuditEntry] = field(default_factory=list)

    @property
    def differences(self) -> int:
        return sum(not e.matches for e in self.entries)

    @property
    def corrected(self) -> int:
        return sum(e.corrected for e in self.entries)

    def rows(self) -> list[dict[str, str]]:
        """Its rows of the audits CSV, one per entry."""
        return [
            {
                "audit": str(self.id), "date": self.date.isoformat(), "account": e.account, "currency": e.currency,
                "inputted": f"{e.inputted:.4f}", "actual": f"{e.actual:.4f}", "difference": f"{e.difference:.4f}",
                "correction": e.base_movement or "", "amount": "" if e.amount is None else f"{e.amount:.2f}",
                "correction_id": e.movement_id or "",
            }
            for e in self.entries
        ]

    @classmethod
    def from_rows(cls, rows: pd.DataFrame) -> list[Audit]:
        """The audits of the rows of the audits CSV, as strings, in their order."""
        audits: dict[int, Audit] = {}
        for row in rows.to_dict("records"):
            audit_id = int(row["audit"])
            audit = audits.setdefault(audit_id, cls(audit_id, dt.datetime.fromisoformat(row["date"])))
            audit.entries.append(AuditEntry(
                account=row["account"], currency=row["currency"], inputted=float(row["inputted"]),
                actual=float(row["actual"]), difference=float(row["difference"]),
                base_movement=row["correction"] or None,
                amount=float(row["amount"]) if row["amount"] else None,
                movement_id=row["correction_id"] or None,
            ))
        return list(audits.values())


@dataclass
class WorkMonth:
    """
    A month (YYYY-MM) of the work history: the company and job position worked at,
    with the gross salary, its deductions (by the name of their loss base movement,
    like taxes) that take it to the net salary, and when it was received, if it was.
    A month without a company is a gap (no job) and has no salary.
    """

    month: str
    company: str | None = None
    position: str | None = None
    gross: float | None = None
    deductions: dict[str, float] = field(default_factory=dict)
    payment_date: dt.date | None = None

    def __post_init__(self):
        self.month = parse_month(self.month, "month")
        if (self.company is None) != (self.position is None):
            raise ValueError(f"{self.month} must have both a company and a job position, or neither")
        if self.is_gap:
            if self.gross is not None or any(self.deductions.values()) or self.payment_date is not None:
                raise ValueError(f"{self.month} has no job, so it cannot have a salary")
            return
        if self.gross is None:
            raise ValueError(f"{self.month} must have a gross salary")
        if self.gross < 0 or any(d < 0 for d in self.deductions.values()):
            raise ValueError(f"The salary of {self.month} cannot be negative")
        if self.net < -1e-9:
            raise ValueError(f"The deductions of {self.month} cannot be over its gross salary")

    @property
    def is_gap(self) -> bool:
        return self.company is None

    @property
    def total_deductions(self) -> float:
        return sum(self.deductions.values())

    @property
    def net(self) -> float | None:
        """The gross salary minus its deductions, None without a job."""
        return None if self.gross is None else self.gross - self.total_deductions

    @staticmethod
    def check_sequence(months: list[WorkMonth]) -> None:
        """One per month, in order and with no missing months: gaps must be explicit."""
        for prev, cur in pairwise(months):
            if cur.month != next_month(prev.month):
                raise ValueError(
                    f"{cur.month} comes after {prev.month}, but {next_month(prev.month)} is expected: "
                    "months must be in order, one per row, with gaps as rows with no company"
                )


@dataclass
class JobPosition:
    """A job position at a company, with the months worked in it (in order)."""

    name: str
    company: str
    months: list[str] = field(default_factory=list)

    @property
    def start(self) -> str:
        return self.months[0]

    @property
    def end(self) -> str:
        return self.months[-1]


@dataclass
class Company:
    """A company worked for, with its job positions (the newest first)."""

    name: str
    positions: dict[str, JobPosition] = field(default_factory=dict)

    @property
    def start(self) -> str:
        return min(p.start for p in self.positions.values())

    @property
    def end(self) -> str:
        return max(p.end for p in self.positions.values())

    @property
    def months(self) -> int:
        return sum(len(p.months) for p in self.positions.values())

    @classmethod
    def from_months(cls, months: list[WorkMonth]) -> dict[str, Company]:
        """The companies and job positions of the work months, from the newest to the oldest."""
        companies: dict[str, Company] = {}
        for m in months:
            if m.is_gap:
                continue
            company = companies.setdefault(m.company, cls(m.company))
            company.positions.setdefault(m.position, JobPosition(m.position, m.company)).months.append(m.month)
        for c in companies.values():
            c.positions = dict(sorted(c.positions.items(), key=lambda kv: kv[1].end, reverse=True))
        return dict(sorted(companies.items(), key=lambda kv: kv[1].end, reverse=True))
