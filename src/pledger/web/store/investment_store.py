"""investment_store.py: the movements of the investments, their prices and the interest on money."""

from __future__ import annotations

import csv
import io
from dataclasses import replace

from pandas import DataFrame, concat

from pledger.enums import InvestmentType
from pledger.models import INVESTMENTS, REPAID, InvestmentAccount
from pledger.web.store.base_store import StoreBase
from pledger.web.store.common import (
    LedgerDataError,
    _amount_of,
    _atomic_write,
    _check_name,
    _fit_row,
    _parse_amount,
    _parse_date,
    _quantity_text,
    _with_row,
    stored_ids,
)
from pledger.web.store.constants import (
    CAPITAL_REPAYMENT,
    INITIAL_PRICE,
    INVESTMENT_COLUMN,
    INVESTMENT_ID,
    LINKED_COLUMN,
    PRICE_COLUMNS,
    REPAID_COLUMN,
)
from pledger.web.store.investments import _check_known_investment, capital_left
from pledger.web.store.movements import _movement_row
from pledger.web.store.snapshot import Snapshot
from pledger.web.store.yaml_edit import _insert_yaml_entry, _set_yaml_key


class InvestmentStore(StoreBase):
    """Adds, edits and deletes the movements of the investments and the interest, and adds prices."""

    def add_investment(
        self, account: str, name: str, investment_type: str, quantity: str | float = "", price: str | float = ""
    ) -> None:
        """
        Add an investment to an investment account in the investments YAML, with its
        type and, optionally, its initial quantity (0 by default), which needs its
        initial price, added to the prices CSV (see Account.load_yaml). An investment
        only in the ledger gets its type this way; one in the YAML already has it.
        """
        snapshot = self.load()
        path, prices_path = self.settings.investments_path, self.settings.prices_path
        if path is None:
            raise ValueError("No investments YAML is set")
        accounts = {a.name: a for a in snapshot.accounts.values() if isinstance(a, InvestmentAccount)}
        if account not in accounts:
            raise ValueError(f"{account!r} is not an investment account")
        name = _check_name(name, accounts[account].investments, "investment")
        try:
            inv_type = InvestmentType(investment_type)
        except ValueError:
            raise ValueError(f"Unknown investment type: {investment_type!r}") from None
        units = _parse_amount(quantity, "initial quantity") if str(quantity).strip() else 0.0
        value = _parse_amount(price, "initial price") if str(price).strip() else None
        if units and value is None:
            raise ValueError("An initial quantity needs its initial price")
        if value is not None and prices_path is None:
            raise ValueError("No prices CSV is set")
        fields: str | dict = {"type": inv_type.value, "quantity": units} if units else inv_type.value
        before = path.read_bytes().decode("utf-8") if path.exists() else None
        prices_before = prices_path.read_bytes() if prices_path is not None and prices_path.exists() else None
        _atomic_write(path, _insert_yaml_entry(before or "", (account, INVESTMENTS), name, fields))
        try:
            if value is not None:
                self._append_price(snapshot, INITIAL_PRICE, account, name, value)
            self.load()
        except (LedgerDataError, ValueError) as e:
            if before is None:
                path.unlink()
            else:
                _atomic_write(path, before)
            if value is not None and prices_before is None:
                prices_path.unlink(missing_ok=True)
            elif value is not None:
                _atomic_write(prices_path, prices_before.decode("utf-8"))
            raise ValueError(f"Could not add {name!r}: {e}") from None

    def add_price(self, date: str, account: str, investment: str, price: str | float) -> None:
        """
        Add a price of an investment of an investment account on a date to the prices
        CSV: it is revalued at it at the end of that date (see _capital_rows). An
        investment has one price on each date at most.
        """
        snapshot = self.load()
        self._write_prices(snapshot, date, [self._checked_price(snapshot, date, account, investment, price)])

    def add_prices(self, date: str, prices: list[tuple[str, str, str | float]]) -> tuple[int, int]:
        """
        Add these prices (account, investment, price) to the prices CSV on the same date,
        all of them or none, like add_price. A blank price is ignored, and so is one that
        wouldn't revalue the investment, as it generates no movement (see _capital_rows):
        it isn't added either. Returns how many were added, and how many left out for that.
        """
        snapshot = self.load()
        held = {a.name: a.investments for a in snapshot.investment_accounts()}
        checked, unchanged = [], 0
        for account, investment, price in prices:
            if not str(price).strip():
                continue
            row = self._checked_price(snapshot, date, account, investment, price)
            holding = held[account][row[1]]
            if abs(round(holding["total_quantity"] * row[2] - holding["total_amount"], 2)) < 0.005:
                unchanged += 1
            else:
                checked.append(row)
        if checked:
            self._write_prices(snapshot, date, checked)
        return len(checked), unchanged

    @staticmethod
    def _checked_price(
        snapshot: Snapshot, date: str, account: str, investment: str, price: str | float,
    ) -> tuple[str, str, float]:
        """A valid new price of an investment on a date: its account, investment and value."""
        if _parse_date(date, "date") is None:
            raise ValueError("The date is required")
        accounts = {a.name: a for a in snapshot.investment_accounts()}
        if account not in accounts:
            raise ValueError(f"{account!r} is not an investment account")
        investment = investment.strip()
        if investment not in accounts[account].investments:
            raise ValueError(f"{investment!r} is not an investment of {account}: add it as a new investment first")
        value = _parse_amount(price, "price")
        date = date.strip()
        taken = zip(snapshot.prices["date"], snapshot.prices["account"], snapshot.prices[INVESTMENT_COLUMN])
        if (date, account, investment) in {(d.strip(), a.strip(), n.strip()) for d, a, n in taken}:
            raise ValueError(f"{investment} of {account} already has a price on {date}: change it in the prices CSV")
        return account, investment, value

    def _write_prices(self, snapshot: Snapshot, date: str, prices: list[tuple[str, str, float]]) -> None:
        """Check these valid prices against the ledger, then add them all to the prices CSV."""
        date = date.strip()
        new_rows = [
            {"date": date, "account": account, INVESTMENT_COLUMN: investment, "price": _quantity_text(value)}
            for account, investment, value in prices
        ]
        changed = replace(snapshot, prices=concat([snapshot.prices, DataFrame(new_rows)], ignore_index=True))
        changed.ledger().check_accounts()
        changed.investment_accounts()
        self._append_prices(snapshot, [(date, *price) for price in prices])

    def _append_price(self, snapshot: Snapshot, date: str, account: str, investment: str, price: float) -> None:
        """Append a price to the prices CSV, created with its header if missing."""
        self._append_prices(snapshot, [(date, account, investment, price)])

    def _append_prices(self, snapshot: Snapshot, prices: list[tuple[str, str, str, float]]) -> None:
        """Append these prices (date, account, investment, price) to the prices CSV, created with its header if missing."""
        path = self.settings.prices_path
        if path is None:
            raise ValueError("No prices CSV is set")
        csv_file = self._read_file(len(snapshot.prices), path, header=PRICE_COLUMNS)
        header = next(csv.reader([csv_file.lines[0]], delimiter=";"))
        for date, account, investment, price in prices:
            values = {"date": date, "account": account, INVESTMENT_COLUMN: investment, "price": _quantity_text(price)}
            buf = io.StringIO()
            csv.writer(buf, delimiter=";", lineterminator="").writerow([values.get(c, "") for c in header])
            csv_file.lines.append(buf.getvalue())
        self._write_file(csv_file)

    def edit_investment(
        self,
        source: str,
        index: int,
        fingerprint: str | None,
        move_date: str,
        base_movement: str,
        acc_debit: str,
        acc_credit: str,
        amount: str | float,
        comment: str = "",
        investment: str = "",
        quantity: str | float = "",
        repaid: str | float = "",
    ) -> None:
        """
        Replace a row of the investments CSV, or of the interest CSV with `source`
        "interest", by position with a movement of the Investments tab, checked like
        add. It stays in its CSV, and keeps its id and any other column. A capital repayment
        can't become one of all the capital left, which takes a sale too, and only the comment
        of one that is, or of its sale, changes (see LinkedStore.add_investment_movement).
        """
        snapshot = self.load()
        current = self.current_row(snapshot, source, index, fingerprint)
        closing = source == "investments" and self._is_closing(snapshot, index)
        if (
            source == "investments" and not closing and self._linked_group(snapshot, source, index)
            and _parse_amount(amount, "amount") != _amount_of(current["amount"])
        ):
            raise ValueError("This amount was added with its conversion: delete the movement and add it again")
        field, new_row = _movement_row(
            snapshot, move_date, base_movement, acc_debit, acc_credit, amount, comment,
            True, investment, quantity, False, False, repaid=repaid,
        )
        if field != source:
            where = {"interest": "interest on money", "investments": "investments"}
            raise ValueError(
                f"A movement of the {where[source]} can't become one of the {where[field]}: "
                "delete it and add it again instead"
            )
        if closing and any(str(current.get(c, "")).strip() != v for c, v in new_row.items() if c not in ("comment", "amount")):
            closing = "changed"
        if closing == "changed" or (closing and _amount_of(current["amount"]) != _amount_of(new_row["amount"])):
            raise ValueError(
                "This repayment of all the capital left and the sale that closes the investment were added together: "
                "only their comments can be edited. Delete them (either one deletes both) and add the repayment again"
            )
        frame = getattr(snapshot, field)
        if field == "investments" and (REPAID_COLUMN in frame.columns or REPAID_COLUMN in new_row):
            new_row = {REPAID_COLUMN: "", **new_row}
            if REPAID_COLUMN not in frame.columns:
                frame = frame.assign(**{REPAID_COLUMN: ""})
        _fit_row(new_row, frame.columns, field)  # every value has a column
        changed = replace(snapshot, **{field: _with_row(frame, index, new_row)})
        changed.ledger().check_accounts()
        accounts = changed.investment_accounts()  # e.g. not selling more than is held
        if field != "investments":
            self._replace_line(snapshot, field, index, new_row)
            return
        _check_known_investment(snapshot, acc_debit, acc_credit, new_row[INVESTMENT_COLUMN])
        if base_movement == CAPITAL_REPAYMENT:
            held = next(a.investments[new_row[INVESTMENT_COLUMN]] for a in accounts if a.name == acc_credit)
            if held["total_quantity"] and not capital_left(held):
                raise ValueError(
                    f"That repays all the capital left of {new_row[INVESTMENT_COLUMN]}: delete the movement and add it "
                    "again, so that pledger closes the investment too"
                )
        path = self.settings.investment_movements_path
        with self._all_or_nothing(path):  # a column added for an edit refused isn't left behind
            if REPAID_COLUMN in new_row:
                self._add_column(path, len(frame), REPAID_COLUMN)
            self._replace_line(snapshot, field, index, new_row)

    def _is_closing(self, snapshot: Snapshot, index: int) -> bool:
        """Whether a row of the investments CSV is a repayment of all the capital left, or the sale linked to it."""
        rows = snapshot.investments
        if LINKED_COLUMN not in rows.columns:
            return False
        ids = stored_ids(rows, INVESTMENT_ID)
        pairs = [{own, *str(text).split()} for own, text in zip(ids, rows[LINKED_COLUMN]) if str(text).split()]
        return any(ids[index] in pair for pair in pairs)

    def set_repaid(self, repaid: list[tuple[str, str, str | float]]) -> int:
        """
        Set the percentage of the original capital of these investments (account, investment,
        percentage; 0 if blank) already repaid before their first movement, in the investments
        YAML (see InvestmentAccount.investments_from_dict): all of them or none. Returns how many changed.
        """
        snapshot = self.load()
        path = self.settings.investments_path
        if path is None:
            raise ValueError("No investments YAML is set")
        changes = {}
        for account, name, text in repaid:
            holding = getattr(snapshot.accounts.get(account), "investments", {}).get(name)
            if holding is None:
                raise ValueError(f"{name!r} is not an investment of {account} in {path.name}: add it as a new investment first")
            text = str(text).strip().removesuffix("%").strip()
            value = _parse_amount(text, f"percentage repaid of {name}") if text else 0.0
            if value >= 100:
                raise ValueError(f"The percentage of {name} already repaid must be under 100, not {text}")
            if abs(value - holding.get(REPAID, 0.0)) > 1e-9:
                changes[account, name] = value
        if not changes:
            return 0
        with self._all_or_nothing(path):
            text = path.read_bytes().decode("utf-8")
            for (account, name), value in changes.items():
                text = _set_yaml_key(text, (account, INVESTMENTS, name), REPAID, value or None, "type")
            _atomic_write(path, text)
            try:
                accounts = {a.name: a.investments for a in self.load().investment_accounts()}
            except LedgerDataError as e:
                raise ValueError(f"Could not set the percentage repaid: {e}") from None
            for account, name in changes:
                if accounts[account][name]["total_quantity"] and not capital_left(accounts[account][name]):
                    raise ValueError(f"That leaves no capital of {name} to be repaid, but it is still held: add its last repayment instead")
        return len(changes)

    def delete_investment(self, index: int, fingerprint: str | None = None) -> None:
        """Delete a row of the investments CSV by position, like delete."""
        self._delete_row("investments", index, fingerprint)

    def delete_interest(self, index: int, fingerprint: str | None = None) -> None:
        """Delete a row of the interest CSV by position, like delete."""
        self._delete_row("interest", index, fingerprint)
