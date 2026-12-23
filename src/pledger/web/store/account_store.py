"""account_store.py: the accounts, result types and base movements of the YAMLs, the people of the creditors YAML, and the balance corrections."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from pathlib import Path

import yaml

from pledger.enums import AccountType, CreditorKind, DebtRole, MovementType
from pledger.models import (
    AFTER,
    BALANCE_ACCOUNTS,
    BUILT_IN,
    BUILT_IN_DEBTS,
    CLOSING_DATES,
    CREDITOR_SECTIONS,
    INTEREST_FREQUENCY,
    SPECIAL_SIDES,
    CreditCardAccount,
    DebtAccount,
    InvestmentAccount,
    parse_month,
)
from pledger.web.store.common import (
    LedgerDataError,
    _atomic_write,
    _check_description,
    _check_name,
    _parse_number,
)
from pledger.web.store.constants import CORRECTION_GAIN
from pledger.web.store.movement_store import MovementStore
from pledger.web.store.yaml_edit import (
    _account_fields,
    _insert_yaml_entry,
    _replace_yaml_entry,
    _set_yaml_list,
)


class AccountStore(MovementStore):
    """Adds and edits the accounts, result types and base movements, and corrects the balances."""

    def add_account(
        self,
        name: str,
        acc_type: str,
        description: str,
        initial_amount: str | float,
        currency: str = "",
        is_liquid: bool = False,
        initial_date: str = "",
        checks: Sequence[str] = (),
        interest_frequency: str = "",
    ) -> None:
        """
        Validate a new account and add it to the accounts YAML. Without a currency,
        it is in the base currency; without an initial date, it starts on the
        first date of the ledger. Its initial amount is in its currency. Its initial
        movement is generated when loading, and must not break its `checks`
        (AccountCheck values) either.
        """
        snapshot = self.load()
        name = _check_name(name, snapshot.accounts, "account")
        if name in SPECIAL_SIDES:
            raise ValueError(f"{name!r} is reserved and cannot be an account name")
        try:
            acc_type = AccountType(acc_type)
        except ValueError:
            raise ValueError(f"Invalid account type: {acc_type!r}") from None
        if acc_type == AccountType.EQUITY:
            raise ValueError("New equity accounts are not supported")
        fields = _account_fields(
            snapshot, description, initial_amount, currency, is_liquid, initial_date, checks, interest_frequency
        )
        self._add_yaml_entry(self.settings.accounts_path, (acc_type.value,), name, fields)

    def edit_account(
        self,
        name: str,
        description: str,
        initial_amount: str | float = "",
        is_liquid: bool = False,
        initial_date: str = "",
        checks: Sequence[str] = (),
        interest_frequency: str = "",
        limit_accounts: bool | None = None,
        balance_accounts: Sequence[str] = (),
    ) -> None:
        """
        Validate the new fields of an asset or liability account, like add_account, and
        write them over its entry in the accounts YAML, or in the credit cards YAML for a
        credit card account; its name, type and currency stay, and so do the other keys of
        the entry.
        Investment and debt accounts have no initial amount (theirs is that of their
        investments or creditors), and credit card accounts are always liquid.
        With `limit_accounts`, an investment account only moves money with its
        `balance_accounts`, among the regular ones (see InvestmentAccount.interacts_with),
        set in the investments YAML; with False, with any of them; with None, that stays.
        Rolls back if the files no longer load, e.g. if it has movements with an account left out.
        """
        snapshot = self.load()
        account = snapshot.accounts.get(name)
        if account is None:
            raise ValueError(f"Unknown account: {name!r}")
        if account.acc_type not in {AccountType.ASSET, AccountType.LIABILITY}:
            raise ValueError(f"Only asset and liability accounts can be edited, not {name!r}")
        if isinstance(account, DebtAccount) and account.name in BUILT_IN_DEBTS:
            raise ValueError(
                f"The debt account {name!r} is built-in, under the built_in key of the accounts YAML: edit it there"
            )
        if isinstance(account, DebtAccount):
            raise ValueError(  # noqa: TRY004 (a bad pick)
                f"The debt account {name!r} is the {account.currency.name} one of the currencies YAML: edit it there"
            )
        fixed_amount = isinstance(account, InvestmentAccount)
        if limit_accounts is not None and not fixed_amount:
            raise ValueError(f"Only an investment account can have {BALANCE_ACCOUNTS}, not {name!r}")
        fields = _account_fields(
            snapshot, description, 0 if fixed_amount else initial_amount, account.currency.name, is_liquid,
            initial_date, checks, interest_frequency,
        )
        if fixed_amount:
            del fields["initial_amount"]
        if isinstance(account, CreditCardAccount):
            del fields["is_liquid"]
            path, section = self.settings.credit_cards_path, ()
        else:
            path = self.settings.accounts_path
            section = (*((BUILT_IN,) if account.built_in else ()), account.acc_type.value)

        def update(entry: dict) -> dict:
            entry = {k: v for k, v in entry.items() if k not in {"initial_date", "checks", INTEREST_FREQUENCY}}
            return {**entry, **fields}

        before = {path: path.read_bytes().decode("utf-8")}
        after = {path: _replace_yaml_entry(before[path], (*section, name), update)}
        if limit_accounts is not None:
            current = account.balance_accounts
            chosen = None
            if limit_accounts:  # the ones it had keep their order
                kept = [n for n in current or () if n in balance_accounts]
                chosen = tuple(dict.fromkeys([*kept, *balance_accounts]))
            if chosen != current:
                path = self.settings.investments_path
                before[path] = path.read_bytes().decode("utf-8")
                after[path] = _set_yaml_list(before[path], name, BALANCE_ACCOUNTS, chosen)
        try:
            for path, text in after.items():
                _atomic_write(path, text)
            self.load()
        except (LedgerDataError, OSError) as e:
            for path, text in before.items():
                _atomic_write(path, text)
            raise ValueError(f"Could not edit {name!r}: {e}") from None

    def set_closing_date(self, card: str, month: str, date: str = "") -> None:
        """
        Set the statement closing date of a credit card for a YYYY-MM month, in its entry
        of the credit cards YAML (see CreditCardAccount), or, without a date, remove it
        so it is autocompleted again. Rolls back if the files no longer load.
        """
        snapshot = self.load()
        account = snapshot.accounts.get(card)
        if not isinstance(account, CreditCardAccount):
            raise ValueError(f"Unknown credit card: {card!r}")  # noqa: TRY004 (a bad pick)
        month = parse_month(month, "month")
        value = None
        if date.strip():
            try:
                value = dt.date.fromisoformat(date.strip())
            except ValueError:
                raise ValueError(f"Invalid closing date: {date!r}") from None

        def update(entry: dict) -> dict:
            dates = {str(m): d for m, d in (entry.get(CLOSING_DATES) or {}).items() if str(m) != month}
            if value is not None:
                dates[month] = value
            entry = {k: v for k, v in entry.items() if k != CLOSING_DATES}
            return {**entry, CLOSING_DATES: dict(sorted(dates.items()))} if dates else entry

        path = self.settings.credit_cards_path
        before = path.read_bytes().decode("utf-8")
        _atomic_write(path, _replace_yaml_entry(before, (card,), update))
        try:
            self.load()
        except LedgerDataError as e:
            _atomic_write(path, before)
            raise ValueError(str(e)) from None

    def correct_balance(self, name: str, balance: str | float) -> tuple[str, float] | None:
        """
        Correct the balance of an asset or liability account (but an investment one) to
        `balance`, checked by hand today, in its currency: a CORRECTION_GAIN or
        CORRECTION_LOSS movement today of the difference with its balance, out of or into
        equity, in the ledger CSV (see Snapshot.correction_of). Returns the base movement
        and the amount in the base currency, or None if the balance was already right.
        """
        snapshot = self.load()
        account = snapshot.accounts.get(name)
        if account is None or account.acc_type not in {AccountType.ASSET, AccountType.LIABILITY}:
            raise ValueError(f"Only the balances of asset and liability accounts are corrected, not {name!r}")
        if isinstance(account, InvestmentAccount):
            raise ValueError(f"The balance of the investment account {name!r} comes from its investments")  # noqa: TRY004 (a bad pick)
        if not str(balance).strip():
            raise ValueError("The checked balance is required")
        checked = _parse_number(balance, "checked balance")
        correction = snapshot.correction_of(account, checked - snapshot.balances_today()[name])
        if correction is None:
            return None
        base_name, amount = correction
        if base_name not in snapshot.correction_base_movements():
            raise ValueError(
                f"Correcting balances needs {base_name!r}, a built-in "
                f"{'gain' if base_name == CORRECTION_GAIN else 'loss'} of the base movements YAML"
            )
        base = snapshot.base_movements[base_name]
        debit, credit = (name, base.acc_credit.name) if base_name == CORRECTION_GAIN else (base.acc_debit.name, name)
        comment = f"Checked balance: {checked:,.2f} {account.currency.name}"
        self.add(snapshot.today.isoformat(), base_name, debit, credit, amount, comment, correction=True)
        return base_name, amount

    def add_result_type(self, name: str, long_name: str, description: str, employment: bool = False) -> None:
        """
        Validate a new result type and add it to the base movements YAML, at the end of the
        chain of `after` (see result_type_order): right after the one before the LAST one,
        which stays last. It can be tagged `employment` (see ResultType).
        """
        snapshot = self.load()
        existing = {rt.name: rt for rt in snapshot.result_types.values()}
        name = _check_name(name, existing, "result type")
        # The name is a YAML key that later base movements are inserted under.
        if not yaml.safe_dump({name: 0}).startswith(f"{name}:"):
            raise ValueError(f"The result type name {name!r} needs quoting in YAML; use a simpler name")
        long_name = long_name.strip()
        if not long_name:
            raise ValueError("The result type long name is required")
        description = _check_description(description, "result type")
        fields = {
            AFTER: snapshot.result_types[len(snapshot.result_types) - 1].name,
            "long_name": long_name,
            "description": description,
        }
        if employment:
            fields["employment"] = True
        self._add_yaml_entry(self.settings.base_movements_path, ("result_types",), name, fields)

    def add_base_movement(
        self,
        name: str,
        move_type: str,
        description: str,
        debit: str = "",
        credit: str = "",
        result_type: str = "",
    ) -> None:
        """
        Validate a new base movement and add it to the base movements YAML: gains
        and losses under their result type, transfers in the `transfer` section.
        A side set to one of the RESERVED names takes any such account (see SPECIAL_SIDES).
        """
        snapshot = self.load()
        name = _check_name(name, snapshot.base_movements, "base movement")
        try:
            move_type = MovementType(move_type)
        except ValueError:
            raise ValueError(f"Invalid movement type: {move_type!r}") from None
        description = _check_description(description, "base movement")
        if move_type == MovementType.TRANSFER:
            section = (MovementType.TRANSFER.value,)
        else:
            result_types = {rt.name: rt for rt in snapshot.result_types.values()}
            if not result_type:
                raise ValueError("Gains and losses require a result type")
            if result_type not in result_types:
                raise ValueError(f"Unknown result type: {result_type!r}")
            if result_types[result_type].built_in:
                raise ValueError(f"Result type {result_type!r} is built-in and cannot get new base movements")
            section = ("result_types", result_type, "base_movements", move_type.value)
        # Gains always credit equity and losses always debit it.
        if move_type == MovementType.GAIN:
            credit = ""
        elif move_type == MovementType.LOSS:
            debit = ""
        free = {a.name for a in snapshot.free_accounts()}
        for acc in (debit, credit):
            if acc and acc not in SPECIAL_SIDES and acc not in free:
                raise ValueError(f"Unknown or non-selectable account: {acc!r}")
        if debit and debit not in SPECIAL_SIDES and debit == credit:
            raise ValueError("Debit and credit accounts must be different")

        fields = {"description": description}
        if debit:
            fields["debit"] = debit
        if credit:
            fields["credit"] = credit
        self._add_yaml_entry(self.settings.base_movements_path, section, name, fields)

    def add_person(self, name: str, amount: str | float = "", expected: str = "") -> None:
        """
        Add a person to the `people` of the creditors YAML (created if missing), with their
        initial debt in the base currency (positive: we owe them; negative: they owe us; 0
        by default) and, optionally, their expected role (a DebtRole value), which the
        initial debt must not contradict. Their name must not be taken by anyone of the
        debt accounts, not even in another case, as the comments name them ignoring it.
        """
        snapshot = self.load()
        path = self.settings.creditors_path
        if path is None:
            raise ValueError("No creditors YAML is set")
        before = path.read_bytes().decode("utf-8") if path.exists() else None
        data = yaml.safe_load(before or "") or {}
        sections = [data.get(k.value) for k in CREDITOR_SECTIONS] if isinstance(data, dict) else []
        taken = {n for a in snapshot.debt_accounts() for n in a.creditors}
        taken |= {str(n) for section in sections if isinstance(section, dict) for n in section}
        name = _check_name(name, {}, "person")
        same = next((n for n in sorted(taken) if n.casefold() == name.casefold()), None)
        if same is not None:
            raise ValueError(f"{same!r} already exists" if same == name else f"{same!r} already exists, as {name!r} would be")
        initial = _parse_number(amount, "initial debt") if str(amount).strip() else 0.0
        role = None
        if expected.strip():
            try:
                role = DebtRole(expected.strip())
            except ValueError:
                raise ValueError(f"Unknown expected role: {expected!r}") from None
        if (role == DebtRole.CREDITOR and initial < 0) or (role == DebtRole.DEBTOR and initial > 0):
            raise ValueError(
                f"A {role.value} can't start owing {'us' if role == DebtRole.CREDITOR else 'them'}: the initial debt "
                f"must be {'positive' if role == DebtRole.CREDITOR else 'negative'} or 0"
            )
        fields: float | dict = {"amount": initial, "expected": role.value} if role else initial
        _atomic_write(path, _insert_yaml_entry(before or "", (CreditorKind.PERSON.value,), name, fields))
        try:
            self.load()
        except (LedgerDataError, ValueError) as e:
            if before is None:
                path.unlink()
            else:
                _atomic_write(path, before)
            raise ValueError(f"Could not add {name!r}: {e}") from None

    def _add_yaml_entry(
        self, path: Path, section: tuple[str, ...], name: str, fields: dict
    ) -> None:
        """
        Insert `name: fields` at the end of a (nested) section, as text, so the
        rest of the file (comments, extra keys, ordering) is left as is. Rolls
        back if the files no longer load.
        """
        before = path.read_bytes().decode("utf-8")
        _atomic_write(path, _insert_yaml_entry(before, section, name, fields))
        try:
            self.load()
        except LedgerDataError as e:
            _atomic_write(path, before)
            raise ValueError(f"Could not add {name!r}: {e}") from None
