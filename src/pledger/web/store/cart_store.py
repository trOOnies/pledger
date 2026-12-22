"""cart_store.py: the carts of the Cart tab, whose products are movements of the ledger CSV."""

from __future__ import annotations

import re
from dataclasses import replace

from pandas import DataFrame, concat, read_csv

from pledger.enums import AccountType, LedgerSide, MovementType
from pledger.models import (
    INTERMEDIARY,
    Account,
    DebtAccount,
    InvestmentAccount,
    is_foreign,
)
from pledger.web.store.common import (
    StaleRowError,
    _amount_of,
    _fit_row,
    _parse_amount,
    _parse_date,
    _value_on,
    _with_row,
    stored_ids,
)
from pledger.web.store.constants import (
    CART_COLUMN,
    CART_COLUMNS,
    CONVERSION_COLUMNS,
    CONVERSION_ID,
    INSTALLMENTS_COLUMN,
    LEDGER_ID,
    LINKED_COLUMN,
)
from pledger.web.store.linked_store import NEGATIVE, _fi_leg
from pledger.web.store.movement_store import MovementStore
from pledger.web.store.movements import _installments_text, _movement_row, cart_of
from pledger.web.store.plan_store import PlanStore
from pledger.web.store.snapshot import Snapshot


def _clean(text: str) -> str:
    """A text of a CSV cell on one line, without the separator."""
    return re.sub(r"\s*[;\r\n]+\s*", ", ", str(text)).strip()


def product_comment(store: str, name: str) -> str:
    """The comment of the movement of a product of a cart: the store, then the product."""
    return f"{store}: {name}" if name else store


def product_name(store: str, comment: str) -> str:
    """The product of the comment of a movement of a cart (see product_comment)."""
    comment = str(comment or "")
    if comment == store:
        return ""
    return comment.removeprefix(f"{store}: ")


def cart_positions(snapshot: Snapshot, cart_id: str) -> list[int]:
    """The positions in the ledger CSV of the movements of a cart, in their order there."""
    rows = snapshot.rows
    if CART_COLUMN not in rows.columns:
        return []
    return [i for i, (_, row) in enumerate(rows.iterrows()) if cart_of(row) == cart_id]


def cart_conversions(snapshot: Snapshot, ids) -> list[int]:
    """
    The positions in the conversions CSV of the conversions linked to these ids of
    movements: those of the products of a cart paid from an account in another currency.
    """
    ids = {i for i in ids if i}
    conversions = snapshot.conversions
    if not ids or LINKED_COLUMN not in conversions.columns:
        return []
    return [i for i, text in enumerate(conversions[LINKED_COLUMN]) if ids & set(str(text).split())]


def bag_of(row) -> int:
    """The number of the bag of a movement of a cart (see CART_COLUMN), 1 if it has none."""
    _, _, bag = str(row.get(CART_COLUMN, "")).partition("/")
    return int(bag) if bag.strip().isdigit() else 1


class CartStore(MovementStore):
    """
    Adds, edits and deletes the carts: a purchase at a store on a date, paid from an
    account, in the carts CSV, whose products are movements of the ledger CSV, in bags.

    Each bag is a group of products of the same loss base movement and, paid with a
    credit card, the same installments: each product is a movement of it from equity,
    crediting the account of the cart, its comment naming the store then the product, and
    its cart and bag in its CART_COLUMN. Two bags may share both: they only organize the cart.

    A cart paid from an account in another currency has its amounts in that currency, like a
    loss of the Ledger tab (see LinkedStore.add_ledger_movement): each product is a movement
    in the base currency, at the value of the currency on the date of the cart, crediting
    the INTERMEDIARY account, with its own conversion out of the account linked to it. Its
    bags can't be in installments.
    """

    def load_carts(self) -> DataFrame:
        return PlanStore._plan_rows(self.settings.carts_path, CART_COLUMNS, "carts")

    def save_cart(
        self, cart_id: str, move_date: str, store: str, account: str, bags: list[dict],
    ) -> str:
        """
        Add a cart (with no `cart_id`) or replace one, with its movements, and give its
        id. Each bag has its `base_movement`, its `installments` (1 if empty) and its
        `products`, each with its `name` (optional), `amount` and, if it is already a movement
        of the cart, its `id`: that movement is replaced in its line, keeping its id, while
        the products without one are appended to the ledger CSV, and the movements of the cart
        left out are deleted. The empty products and bags are left out. Paid from an account
        in another currency, the amounts are in that currency, and the conversions of the cart
        are replaced by one per product. All of it or nothing.
        """
        snapshot = self.load()
        carts = self.load_carts()
        cart_id = str(cart_id).strip()
        if cart_id and cart_id not in set(carts["id"]):
            raise StaleRowError(f"No cart {cart_id}: it may have been deleted; reload and try again")
        if _parse_date(move_date, "date") is None:
            raise ValueError("The date is required")
        store = _clean(store)
        if not store:
            raise ValueError("The store is required")
        paid_from = _check_cart_account(snapshot, account)
        foreign = is_foreign(paid_from)
        rate = _value_on(paid_from.currency, move_date, f"to convert from {paid_from.currency.name}") if foreign else 1.0
        credit = INTERMEDIARY if foreign else account
        new_id = cart_id or str(max((int(i) for i in carts["id"] if str(i).isdigit()), default=0) + 1)

        rows = snapshot.rows
        positions = cart_positions(snapshot, cart_id) if cart_id else []
        ids = stored_ids(rows, LEDGER_ID)
        own = {ids[i]: i for i in positions if ids[i]}
        replaced: dict[int, dict] = {}
        appended: list[dict] = []
        # The conversion of each product paid in another currency, by where its movement goes:
        # ("replaced", its position in the ledger CSV) or ("appended", its position in `appended`)
        legs: dict[tuple[str, int], dict] = {}
        number = 0
        for bag in bags:
            products = [p for p in bag.get("products", []) if str(p.get("name", "")).strip() or str(p.get("amount", "")).strip()]
            if not products:
                continue
            number += 1
            base_name = str(bag.get("base_movement", "")).strip()
            base = _check_cart_base(snapshot, base_name, account, number)
            installments = _installments_text(snapshot, bag.get("installments", ""), account)
            if foreign and installments:
                raise ValueError(f"A cart paid from a card in another currency ({account}) can't be in installments")
            for product in products:
                name = _clean(product.get("name", ""))
                what = f"{name or 'a product'} (bag {number})"
                if not str(product.get("amount", "")).strip():
                    raise ValueError(f"The amount of {what} is required")
                amount = product["amount"]
                if foreign:
                    value = _parse_amount(amount, f"amount of {what}", NEGATIVE)
                    amount = f"{round(value * rate, 2):.2f}"
                _, row = _movement_row(
                    snapshot, move_date, base_name, base.acc_debit.name, credit, amount,
                    product_comment(store, name), False, "", "", False, False,
                )
                if _amount_of(row["amount"]) == 0:
                    raise ValueError(f"The amount of {what} must be more than 0" + (
                        f", in {snapshot.base_currency.name} too" if foreign else ""
                    ))
                row[INSTALLMENTS_COLUMN] = installments
                row[CART_COLUMN] = f"{new_id}/{number}"
                own_id = str(product.get("id", "")).strip()
                if own_id:
                    if own_id not in own or own[own_id] in replaced:
                        raise StaleRowError(f"The cart changed since this page was loaded ({own_id}); reload and try again")
                    replaced[own[own_id]] = row
                    key = ("replaced", own[own_id])
                else:
                    appended.append(row)
                    key = ("appended", len(appended) - 1)
                if foreign:
                    legs[key] = _fi_leg(
                        snapshot, move_date, paid_from, False, _amount_of(row["amount"]), value, row["comment"],
                    )
        if not replaced and not appended:
            raise ValueError("Add at least one product, with its amount")
        deleted = [i for i in positions if i not in replaced]

        new_columns = [
            c for c in (INSTALLMENTS_COLUMN, CART_COLUMN)
            if c not in rows.columns and any(r.get(c) for r in [*replaced.values(), *appended])
        ]
        frame = rows.assign(**{c: "" for c in new_columns}) if new_columns else rows
        changed = frame
        for i, row in replaced.items():
            changed = _with_row(changed, i, row)
        changed = changed.drop(index=changed.index[deleted])
        fitted = [_fit_row(row, frame.columns, "ledger") for row in appended]
        if fitted:
            changed = concat([changed, DataFrame(fitted)], ignore_index=True)
        # The conversions of the cart as it was go, and those of its products now come
        old_legs = cart_conversions(snapshot, [ids[i] for i in positions])
        conversions = snapshot.conversions.drop(index=snapshot.conversions.index[old_legs])
        if legs:
            self._movement_file("conversions")  # a conversions CSV is set
            conversions = concat([conversions, DataFrame(list(legs.values()))], ignore_index=True).fillna("")
        replace(snapshot, rows=changed, conversions=conversions).ledger().check_accounts()

        s = self.settings
        with self._all_or_nothing(s.ledger_path, s.conversions_path, s.carts_path):
            path = s.ledger_path
            for column in new_columns:
                self._add_column(path, len(rows), column)
            csv_file = self._appended(path, LEDGER_ID, fitted, list(frame.columns))
            header = csv_file.lines[0].removeprefix("\ufeff")
            for i, row in replaced.items():
                line = csv_file.row_lines[i]
                csv_file.lines[line] = self._replaced_line(header, csv_file.lines[line], row)
            for i in sorted(deleted, reverse=True):
                del csv_file.lines[csv_file.row_lines[i]]
            self._write_file(csv_file)
            if old_legs or legs:
                # The ids the appended movements got, the last ones of the ledger CSV (not loaded: it
                # doesn't hold together without the conversions)
                written = read_csv(path, sep=";", dtype=str, keep_default_na=False, encoding="utf-8-sig")
                new_ids = stored_ids(written, LEDGER_ID)[len(written) - len(fitted):]
                self._write_cart_conversions(snapshot, old_legs, [
                    leg | {LINKED_COLUMN: ids[i] if where == "replaced" else new_ids[i]}
                    for (where, i), leg in legs.items()
                ])

            cart = {"id": new_id, "date": move_date, "store": store, "account": account}
            carts = carts[carts["id"] != new_id]
            PlanStore._write_plan(s.carts_path, PlanStore._with_row(carts, cart), "carts")
        return new_id

    def _write_cart_conversions(self, snapshot: Snapshot, deleted: list[int], new_rows: list[dict]) -> None:
        """Delete these rows of the conversions CSV (by position), then append these ones, linked to their products."""
        path = self.settings.conversions_path
        n_rows = len(snapshot.conversions)
        if deleted:
            csv_file = self._read_file(n_rows, path)
            for i in reversed(deleted):
                del csv_file.lines[csv_file.row_lines[i]]
            self._write_file(csv_file)
            n_rows -= len(deleted)
        if new_rows:
            self._add_column(path, n_rows, LINKED_COLUMN)
            self._write_file(self._appended(path, CONVERSION_ID, new_rows, [*CONVERSION_COLUMNS, LINKED_COLUMN]))

    def delete_cart(self, cart_id: str) -> None:
        """Delete a cart and its movements of the ledger CSV, with their conversions, all of them or none."""
        snapshot = self.load()
        carts = self.load_carts()
        cart_id = str(cart_id).strip()
        positions = cart_positions(snapshot, cart_id)
        if cart_id not in set(carts["id"]) and not positions:
            raise StaleRowError(f"No cart {cart_id}: it may have been deleted; reload and try again")
        s = self.settings
        with self._all_or_nothing(s.ledger_path, s.conversions_path, s.carts_path):
            if positions:
                rows = snapshot.rows
                legs = cart_conversions(snapshot, [stored_ids(rows, LEDGER_ID)[i] for i in positions])
                conversions = snapshot.conversions.drop(index=snapshot.conversions.index[legs])
                replace(snapshot, rows=rows.drop(index=rows.index[positions]), conversions=conversions).ledger().check_accounts()
                csv_file = self._read_file(len(rows), s.ledger_path)
                for i in reversed(positions):
                    del csv_file.lines[csv_file.row_lines[i]]
                self._write_file(csv_file)
                if legs:
                    self._write_cart_conversions(snapshot, legs, [])
            PlanStore._write_plan(s.carts_path, carts[carts["id"] != cart_id], "carts")


def cart_accounts(snapshot: Snapshot, foreign: bool = False) -> list[str]:
    """
    The accounts a cart can be paid from: the asset and liability accounts but the built-in,
    investment and debt ones (credit cards included), in the base currency, and with
    `foreign` (the Cart tab) in the other currencies too.
    """
    return [
        a.name for a in snapshot.accounts.values()
        if a.acc_type != AccountType.EQUITY and not a.built_in and (foreign or not is_foreign(a))
        and not isinstance(a, InvestmentAccount | DebtAccount)
    ]


def cart_bases(snapshot: Snapshot, account: str = "") -> list[str]:
    """
    The base movements of the bags of a cart: the loss ones of the Ledger tab, those whose
    credit side takes this account if any.
    """
    found = []
    for name, base in snapshot.ledger_base_movements().items():
        if base.move_type != MovementType.LOSS:
            continue
        if account and not _takes(snapshot, base, account):
            continue
        found.append(name)
    return found


def _takes(snapshot: Snapshot, base, account: str) -> bool:
    """
    Whether the credit side of a base movement takes this account: never fixed to one in
    another currency, whose products are paid through the INTERMEDIARY account.
    """
    if base.acc_credit is not None:
        return base.acc_credit.name == account and not is_foreign(snapshot.accounts[account])
    return account in {a.name for a in snapshot.side_accounts(base, LedgerSide.CREDIT)}


def _check_cart_account(snapshot: Snapshot, account: str) -> Account:
    """The account a cart is paid from, of cart_accounts, in any currency."""
    if not account:
        raise ValueError("Pick the account the cart is paid from")
    found = snapshot.accounts.get(account)
    if found is None:
        raise ValueError(f"Unknown account: {account!r}")
    if account not in cart_accounts(snapshot, foreign=True):
        raise ValueError(f"A cart can't be paid from {account}: pick an asset or liability account of your own")
    return found


def _check_cart_base(snapshot: Snapshot, base_name: str, account: str, number: int):
    """The base movement of a bag: a loss of the Ledger tab, which takes the account of the cart."""
    if not base_name:
        raise ValueError(f"Pick the base movement of bag {number}")
    base = snapshot.ledger_base_movements().get(base_name)
    if base is None or base.move_type != MovementType.LOSS:
        raise ValueError(f"The base movement of a bag is a loss of the Ledger tab, not {base_name!r}")
    if not _takes(snapshot, base, account):
        raise ValueError(f"The base movement {base_name!r} (bag {number}) can't be paid from {account}")
    return base
