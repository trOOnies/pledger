"""schemas.py"""

from __future__ import annotations

from pydantic import BaseModel

from pledger.enums import (
    AccountCheck,
    AccountType,
    DebtRole,
    InterestFrequency,
    InvestmentType,
    MovementType,
)


class MovementIn(BaseModel):
    move_date: str
    base_movement: str
    acc_debit: str
    acc_credit: str
    amount: float
    comment: str = ""


class LedgerMovementIn(MovementIn):
    installments: int | None = None  # of a charge to a credit card, 1 by default


class InvestMovementIn(MovementIn):
    investment: str = ""  # required with an INVESTMENT side
    quantity: float | None = None  # required to buy, sell and split
    currency: str = ""  # of the amount and the fees, the base one by default
    fees: float | None = None  # broker fees, added as their own movement
    repaid: float | None = None  # percentage of the original capital, required for a capital repayment


class CardPaymentIn(MovementIn):
    amount_card: float | None = None  # in the currency of a card in another one
    statement: str = ""  # the YYYY-MM statement it is of, else of the last one closed before its date


class InvestmentIn(BaseModel):
    account: str  # an investment account
    name: str
    type: InvestmentType
    quantity: float | None = None  # initial, 0 by default
    price: float | None = None  # initial, required with an initial quantity


class ServiceValueIn(BaseModel):
    month: str  # YYYY-MM
    service: str  # of the debt account, with a base movement: its column of the services CSV
    amount: float | None = None  # None clears it


class InflationIn(BaseModel):
    month: str  # YYYY-MM: one of the base currency CSV, the one before its first or the one after its last
    value: float | str | None = None  # a percentage (2.9 is 2.90%); None or "estimated" if it isn't known yet


class CurrencyWeekIn(BaseModel):
    date: str  # YYYY-MM-DD: replaces its row of the currencies CSV, else the unknown one of its week
    # Each other currency's value in the base currency, or "estimated"; those left out are emptied
    values: dict[str, float | str]


class PriceIn(BaseModel):
    date: str
    account: str  # an investment account
    investment: str  # one of its investments
    price: float  # of one unit


class DebtMovementIn(MovementIn):
    who: str  # someone of its debt account, named first in its comment
    remaining_as_difference: bool = False  # settle what remains with them with a Difference
    # In the currency of its debt account, when the other account is in another one (see add_debt_movement)
    amount_debt: float | None = None


class DebtExchangeIn(BaseModel):
    """Debt moved between two debt or loan accounts of the people of the same currency (see add_debt_exchange)."""
    move_date: str
    acc_debit: str  # what we owe who_debit in it goes down (in a loan account, what they owe us goes up)
    who_debit: str
    acc_credit: str  # what we owe who_credit in it goes up (in a loan account, what they owe us goes down)
    who_credit: str
    amount: float  # in the currency of both accounts
    comment: str = ""


class DebtCurrencyChangeIn(BaseModel):
    """What is owed with someone in one currency, changed to another (see add_debt_currency_change)."""
    move_date: str
    who: str
    acc_from: str  # a debt account of the people (or a loan one)
    acc_to: str  # another one of the same role, of another currency
    amount_from: float  # in the currency of acc_from
    amount_to: float  # in the currency of acc_to
    comment: str = ""


class PersonIn(BaseModel):
    name: str
    amount: float | None = None  # initial debt in the base currency (positive: we owe them), 0 by default
    expected: DebtRole | None = None  # their expected role, none by default


class SplitItemIn(BaseModel):
    name: str
    price: float
    # Per person, the user first: 1 if they front it (0 if not), or their percentage with `percentages`
    shares: list[float]


class SplitIn(BaseModel):
    others: list[str]  # the other people, 1 to 7, besides the user
    items: list[SplitItemIn]
    paid: list[float]  # what each one put into the tab, the user first
    percentages: bool = False


class ConversionIn(BaseModel):
    move_date: str
    base_movement: str  # a transfer
    acc_debit: str
    acc_credit: str
    amount_base: float  # in the base currency
    amount_other: float  # in the currency of the account not in the base one
    comment: str = ""


class AccountIn(BaseModel):
    name: str
    type: AccountType
    description: str
    initial_amount: float
    currency: str = ""  # the base currency if empty
    is_liquid: bool = False
    initial_date: str = ""  # the first date of the ledger if empty
    checks: list[AccountCheck] = []  # on its daily balance
    interest_frequency: InterestFrequency | None = None  # of its interest on money; None if it has none


class WorkMonthIn(BaseModel):
    month: str  # YYYY-MM
    company: str = ""  # empty for a month without a job
    position: str = ""
    gross: float | None = None
    deductions: dict[str, float] = {}  # by base movement, taking the gross salary to the net one
    payment_date: str = ""  # empty if not received yet


class ResultTypeIn(BaseModel):
    name: str
    long_name: str
    description: str
    employment: bool = False  # its gains and losses rely on being employed (see ResultType)


class BaseMovementIn(BaseModel):
    name: str
    type: MovementType
    description: str
    debit: str | None = None
    credit: str | None = None
    result_type: str | None = None  # required for gains and losses
