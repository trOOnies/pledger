"""forms.py: HTMX endpoints behind the movement and setup forms."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, Response
from markupsafe import Markup

from pledger.models import BUILT_IN_DEBTS, INTERMEDIARY, WORK_LOAN, DebtAccount
from pledger.web.dependencies import StoreDep
from pledger.web.store import (
    CARD_SURPLUS,
    INSTALLMENTS_COLUMN,
    LOAN_COLLECTED,
    OTHER_AMOUNT,
    STATEMENT_COLUMN,
    LedgerDataError,
    LedgerStore,
    Snapshot,
    StaleRowError,
    foreign_card,
    foreign_result_account,
    linked_conversion,
)
from pledger.web.store.common import _amount_of, _value_on
from pledger.web.templating import (
    money,
    render_card_payment_form,
    render_collection_form,
    render_conversion_form,
    render_currency_week_form,
    render_debt_currency_form,
    render_debt_exchange_form,
    render_debt_form,
    render_form,
    render_inflation_form,
    render_invest_form,
    render_new_investment_form,
    render_person_form,
    render_prices_form,
    render_repaid_form,
    render_service_form,
    render_service_payment_form,
    templates,
)
from pledger.web.views import (
    EDITABLE_ACCOUNT_TYPES,
    account_editing,
    account_fields,
    account_form,
    account_values,
    audit_entries,
    audit_form,
    audit_history,
    audit_results,
    base_fields,
    base_sides,
    build_conversions,
    build_invest_movements,
    build_work,
    closing_dates,
    conversion_fields,
    conversion_filter,
    currency_change_fields,
    debt_difference,
    debt_form_fields,
    exchange_fields,
    holdings_left,
    invest_fields,
    invest_filter,
    ledger_link,
    people_fields,
    setup_context,
    work_form,
)

router = APIRouter(tags=["forms"], default_response_class=HTMLResponse)


@router.get("/form/bases")
def form_bases(request: Request, store: StoreDep, move_type: str = ""):
    return templates.TemplateResponse(
        request,
        "_base_fields.html",
        {**base_fields(store.load(), move_type), "values": {}},
    )


@router.get("/form/accounts")
def form_accounts(request: Request, store: StoreDep, base_movement: str = "", people: bool = False):
    """The account fields of a base movement; with `people`, those of the People tab (see views.people_fields)."""
    snapshot = store.load()
    fields = account_fields(snapshot, base_movement)
    return templates.TemplateResponse(
        request,
        "_account_fields.html",
        {"fields": people_fields(snapshot, fields, base_movement) if people else fields, "values": {}},
    )


@router.get("/form/base-sides")
def form_base_sides(request: Request, store: StoreDep, move_type: str = ""):
    return templates.TemplateResponse(
        request,
        "_base_sides.html",
        {"sides": base_sides(store.load(), move_type), "values": {}},
    )


@router.post("/movements")
def create_movement(
    request: Request,
    store: StoreDep,
    move_date: Annotated[str, Form()],
    base_movement: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    move_type: Annotated[str, Form()] = "",
    acc_debit: Annotated[str, Form()] = "",
    acc_credit: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
    installments: Annotated[str, Form()] = "",  # of a charge to a credit card, 1 if empty
):
    values = {
        "move_date": move_date, "move_type": move_type, "base_movement": base_movement,
        "acc_debit": acc_debit, "acc_credit": acc_credit,
        "amount": amount, "comment": comment, "installments": installments,
    }
    try:
        store.add_ledger_movement(move_date, base_movement, acc_debit, acc_credit, amount, comment, installments)
    except ValueError as e:
        return render_form(request, store.load(), values, error=str(e))
    # Keep date, type and base movement to speed up entering similar movements.
    keep = {"move_date": move_date, "move_type": move_type, "base_movement": base_movement}
    value = float(amount.replace(",", ""))
    account = foreign_result_account(store.load(), base_movement, acc_debit, acc_credit)
    shown = f"{value:,.2f} {account.currency.name}" if account else money(value, store.settings.currency)
    n = int(installments.strip() or 1)
    snapshot = store.load()
    added = ledger_id_link(snapshot.ids.get(snapshot.rows.index[-1]), move_date)  # appended last to the ledger CSV
    response = render_form(
        request, snapshot, keep,
        success=Markup("Added {}{}: {}").format(added + " " if added else "", base_movement, shown)
        + (f" in {n} installments" if n > 1 else "")
        + (" (dated in the future)" if move_date > dt.date.today().isoformat() else ""),
    )
    response.headers["HX-Trigger"] = "ledger-changed"
    return response


@router.get("/form/movement")
def movement_form(request: Request, store: StoreDep):
    """A new movement form, e.g. to cancel editing one."""
    return render_form(request, store.load(), {})


# The rows of the movements each CSV gives the ledger, in its order: they have the ids.
LEDGER_ROWS = {"rows": "rows", "investments": "investment_rows", "interest": "interest_rows", "conversions": "conversion_rows"}


def editing_of(store: LedgerStore, field: str, index: int, fingerprint: str, url: str = "") -> tuple[dict, Snapshot]:
    """
    What a form needs to edit a row of the CSV of a Snapshot `field` (see
    LedgerStore.current_row), checking it is the expected one, and the snapshot.
    """
    snapshot = store.load()
    try:
        store.current_row(snapshot, field, index, fingerprint)
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    ix = getattr(snapshot, LEDGER_ROWS[field]).index[index]
    return {"index": index, "fingerprint": fingerprint, "id": snapshot.ids.get(ix), "url": url}, snapshot


def ledger_id_link(move_id: str | None, move_date: str) -> Markup:
    """The ID of a movement of the Ledger tab as a link to its row there, for a success message (empty without one)."""
    if not move_id:
        return Markup("")
    return Markup('<a class="id-link" href="{}" title="Go to this movement">{}</a>').format(ledger_link(move_id, move_date), move_id)


def updated(editing: dict, what: str, move_date: str) -> Markup:
    """The success message of an edit: its parts escaped, but an id given as Markup (see ledger_id_link)."""
    future = " (dated in the future)" if move_date > dt.date.today().isoformat() else ""
    return Markup("Updated {}{}{}").format(editing["id"] + " " if editing["id"] else "", what, future)


def copy_values(snapshot: Snapshot, index: int, own: str | None) -> dict:
    """
    The values of the movement form to add a movement like a row of the ledger CSV: as
    add_ledger_movement takes them, so with the account and amount of its linked conversion, if
    any, and the amount of a gain or loss of an account in another currency in that currency.
    """
    row = snapshot.rows.iloc[index]
    values = ledger_values(row)
    conversion = linked_conversion(snapshot, own)
    if conversion is not None:
        names = (conversion["acc_debit"], conversion["acc_credit"])
        account = next(n for n in names if not snapshot.accounts[n].currency.is_base_currency)
        side = "acc_debit" if values["acc_debit"] == INTERMEDIARY else "acc_credit"
        return {**values, side: account, "amount": conversion[OTHER_AMOUNT]}
    account = foreign_result_account(snapshot, row["base_movement"], row["acc_debit"], row["acc_credit"])
    if account is not None and str(row.get(OTHER_AMOUNT, "")).strip():
        values["amount"] = row[OTHER_AMOUNT]  # a debt account in another currency follows it exactly
    elif account is not None:
        rate = _value_on(account.currency, row["move_date"], "to copy the movement")
        values["amount"] = f"{_amount_of(row['amount']) / rate:,.2f}"
    return values


def amount_text(account, amount: str | float, symbol: str) -> str:
    """An amount in the currency of an account: with the symbol in the base one, else with its code."""
    value = float(str(amount).replace(",", ""))
    if account is None or account.currency.is_base_currency:
        return money(value, symbol)
    return money(value, account.currency.name)


def ledger_values(row) -> dict:
    """The values of the movement form of a ledger CSV row."""
    return {
        "move_date": row["move_date"], "base_movement": row["base_movement"],
        "acc_debit": row["acc_debit"], "acc_credit": row["acc_credit"],
        "amount": row["amount"], "comment": row.get("comment", ""),
        "installments": str(row.get(INSTALLMENTS_COLUMN, "")).strip(),
    }


@router.get("/movements/{index}/edit")
def edit_movement_form(request: Request, store: StoreDep, index: int, fingerprint: str):
    """The movement form filled with a row of the ledger CSV, to edit it."""
    editing, snapshot = editing_of(store, "rows", index, fingerprint)
    return render_form(request, snapshot, ledger_values(snapshot.rows.iloc[index]), editing=editing)


@router.get("/movements/{index}/copy")
def copy_movement_form(request: Request, store: StoreDep, index: int, fingerprint: str):
    """A new movement form filled with a row of the ledger CSV, which is left as it is."""
    origin, snapshot = editing_of(store, "rows", index, fingerprint)
    return render_form(request, snapshot, copy_values(snapshot, index, origin["id"]), copied=origin["id"] or "another movement")


@router.post("/movements/{index}/edit")
def edit_movement(
    request: Request,
    store: StoreDep,
    index: int,
    fingerprint: Annotated[str, Form()],
    move_date: Annotated[str, Form()],
    base_movement: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    move_type: Annotated[str, Form()] = "",
    acc_debit: Annotated[str, Form()] = "",
    acc_credit: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
    installments: Annotated[str, Form()] = "",  # of a charge to a credit card, 1 if empty
):
    values = {
        "move_date": move_date, "move_type": move_type, "base_movement": base_movement,
        "acc_debit": acc_debit, "acc_credit": acc_credit,
        "amount": amount, "comment": comment, "installments": installments,
    }
    editing, _ = editing_of(store, "rows", index, fingerprint)
    try:
        store.edit(index, fingerprint, move_date, base_movement, acc_debit, acc_credit, amount, comment, installments=installments)
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        return render_form(request, store.load(), values, error=str(e), editing=editing)
    value = money(float(amount.replace(",", "")), store.settings.currency)
    link = ledger_id_link(editing["id"], move_date)
    what = Markup("{}: {}").format(base_movement, value)
    response = render_form(request, store.load(), {}, success=updated({**editing, "id": link}, what, move_date))
    response.headers["HX-Trigger"] = "ledger-changed"
    return response


@router.post("/movements/{index}/delete", response_class=Response)
def delete_movement(store: StoreDep, index: int, fingerprint: Annotated[str, Form()]):
    """Delete a movement of the Ledger tab, a balance correction (see LedgerStore.correct_balance) or a Difference."""
    snapshot = store.load()
    rows = snapshot.rows
    base = rows.iloc[index]["base_movement"] if 0 <= index < len(rows) else None
    try:
        store.delete(
            index, fingerprint, correction=base in snapshot.correction_base_movements(),
            difference=base in snapshot.difference_base_movements(),
        )
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return Response(status_code=200, headers={"HX-Trigger": "ledger-changed"})


@router.get("/form/invest-bases")
def form_invest_bases(
    request: Request, store: StoreDep, move_type: str = "", acc_debit: str = "", acc_credit: str = "",
):
    """The base movements of a type; the accounts picked are kept to pick from (see views.invest_fields)."""
    invest = invest_fields(store.load(), move_type=move_type, keep={acc_debit, acc_credit})
    return templates.TemplateResponse(request, "_invest_bases.html", {**invest, "values": {}, "oob": True})


@router.get("/form/invest-fields")
def form_invest_fields(
    request: Request, store: StoreDep, base_movement: str = "", acc_debit: str = "", acc_credit: str = "",
):
    """The fields of a base movement; the accounts picked are kept to pick from (see views.invest_fields)."""
    invest = invest_fields(store.load(), base_movement, keep={acc_debit, acc_credit})
    return templates.TemplateResponse(request, "_invest_fields.html", {**invest, "values": {}, "oob": True})


@router.get("/investments/movements")
def investment_movements(request: Request, store: StoreDep, account: str = "", investment: str = "", base: str = ""):
    """
    The investment movements, of the investment account and investment picked in the filter
    if any (see views.invest_filter), with the filter itself, out of band.
    """
    snapshot = store.load()
    return templates.TemplateResponse(
        request, "_invest_movements.html",
        {
            **invest_filter(build_invest_movements(snapshot), account, investment, base),
            "holdings_left": holdings_left(snapshot), "oob": True,
        },
    )


@router.post("/investments/movements")
def create_investment_movement(
    request: Request,
    store: StoreDep,
    move_date: Annotated[str, Form()],
    base_movement: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    move_type: Annotated[str, Form()] = "",
    acc_debit: Annotated[str, Form()] = "",
    acc_credit: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
    investment: Annotated[str, Form()] = "",
    quantity: Annotated[str, Form()] = "",
    investment_account: Annotated[str, Form()] = "",  # only narrows down the investments of the form
    currency: Annotated[str, Form()] = "",
    fees: Annotated[str, Form()] = "",
    repaid: Annotated[str, Form()] = "",  # the percentage of the original capital, of a capital repayment
):
    values = {
        "move_date": move_date, "move_type": move_type, "base_movement": base_movement,
        "acc_debit": acc_debit, "acc_credit": acc_credit,
        "amount": amount, "comment": comment,
        "investment": investment, "quantity": quantity, "investment_account": investment_account,
        "currency": currency, "fees": fees, "repaid": repaid,
    }
    try:
        closed = store.add_investment_movement(
            move_date, base_movement, acc_debit, acc_credit, amount, comment,
            investment=investment, quantity=quantity, currency=currency, fees=fees, repaid=repaid,
        )
    except ValueError as e:
        return render_invest_form(request, store.load(), values, error=str(e))
    # Keep date, type and base movement to speed up entering similar movements.
    keep = {"move_date": move_date, "move_type": move_type, "base_movement": base_movement, "currency": currency}
    value = float(amount.replace(",", ""))
    of = f" of {investment.strip()}" if investment.strip() else ""
    base_name = store.load().base_currency.name
    shown = money(value, store.settings.currency) if currency in ("", base_name) else f"{value:,.2f} {currency}"
    response = render_invest_form(
        request, store.load(), keep,
        success=f"Added {base_movement}{of}: {shown}"
        + (f". All its capital is repaid: its price is now {money(0, store.settings.currency)}, and its whole "
           "quantity was sold at it" if closed else "")
        + (" (dated in the future)" if move_date > dt.date.today().isoformat() else ""),
    )
    response.headers["HX-Trigger"] = "investments-changed"
    return response


@router.post("/investments/new")
def create_investment(
    request: Request,
    store: StoreDep,
    account: Annotated[str, Form()],
    name: Annotated[str, Form()],
    investment_type: Annotated[str, Form()],
    quantity: Annotated[str, Form()] = "",
    price: Annotated[str, Form()] = "",
):
    values = {"account": account, "name": name, "investment_type": investment_type, "quantity": quantity, "price": price}
    try:
        store.add_investment(account, name, investment_type, quantity, price)
    except ValueError as e:
        return render_new_investment_form(request, store.load(), values, error=str(e))
    # Keep the account and type to speed up adding similar investments.
    response = render_new_investment_form(
        request, store.load(), {"account": account, "investment_type": investment_type},
        success=f"Added {name.strip()} to {account}",
    )
    response.headers["HX-Trigger"] = "investment-added"
    return response


@router.get("/currencies/week-form")
def currency_week_form(request: Request, store: StoreDep, date: str = ""):
    """The weekly values form of the Currencies tab, filled with a date's values to edit it."""
    return render_currency_week_form(request, store.load(), date.strip())


@router.post("/currencies/weeks")
async def save_currency_week(request: Request, store: StoreDep, date: Annotated[str, Form()] = ""):
    # One "currency:<currency>" field per other currency
    values = {
        k.removeprefix("currency:"): str(v) for k, v in (await request.form()).items() if k.startswith("currency:")
    }
    # Async only to read the form: the rest blocks, so it runs in a thread, like the routes that are def
    return await run_in_threadpool(_save_currency_week, request, store, date, values)


def _save_currency_week(request: Request, store: LedgerStore, date: str, values: dict[str, str]):
    try:
        saved = store.save_currency_week(date, values)
    except ValueError as e:
        return render_currency_week_form(request, store.load(), date.strip(), values, error=str(e))
    # On to the next week to fill in
    response = render_currency_week_form(request, store.load(), success=f"Saved {saved}")
    response.headers["HX-Trigger"] = "currencies-changed"
    return response


@router.get("/currencies/inflation-form")
def inflation_form(request: Request, store: StoreDep, month: str = ""):
    """The monthly inflation form of the Currencies tab, filled with a month's to edit it."""
    return render_inflation_form(request, store.load(), month.strip())


@router.post("/currencies/inflation")
def save_inflation(
    request: Request, store: StoreDep, month: Annotated[str, Form()] = "", value: Annotated[str, Form()] = "",
):
    try:
        saved = store.save_inflation(month, value)
    except ValueError as e:
        return render_inflation_form(request, store.load(), month.strip(), value, error=str(e))
    # On to the next month to fill in
    snapshot = store.load()
    estimated = saved in {str(m) for m in snapshot.base_currency.estimated}
    response = render_inflation_form(request, snapshot, success=f"Saved {saved}{' as estimated' if estimated else ''}")
    response.headers["HX-Trigger"] = "currencies-changed"
    return response


@router.get("/services/form")
def services_month_form(request: Request, store: StoreDep, month: str = ""):
    """The services month form, filled with a month's values to edit it."""
    return render_service_form(request, store.load(), month.strip())


@router.post("/services/months")
async def save_service_month(request: Request, store: StoreDep, month: Annotated[str, Form()] = ""):
    # One "service:<service>" field per service of the services CSV
    values = {
        k.removeprefix("service:"): str(v) for k, v in (await request.form()).items() if k.startswith("service:")
    }
    return await run_in_threadpool(_save_service_month, request, store, month, values)


def _save_service_month(request: Request, store: LedgerStore, month: str, values: dict[str, str]):
    try:
        store.save_service_month(month, values)
    except ValueError as e:
        return render_service_form(request, store.load(), month.strip(), values, error=str(e))
    response = render_service_form(request, store.load(), month, success=f"Saved {month}")
    response.headers["HX-Trigger"] = "services-changed"
    return response


@router.get("/services/payment-form")
def service_payment_form(
    request: Request, store: StoreDep, service: str = "", month: str = "", move_date: str = "", acc_credit: str = "",
):
    """The service payment form, with the known value of the service and month picked as the amount."""
    values = {k: v for k, v in {"move_date": move_date, "acc_credit": acc_credit}.items() if v}
    return render_service_payment_form(request, store.load(), service.strip(), month.strip(), values)


@router.post("/services/payments")
def create_service_payment(
    request: Request,
    store: StoreDep,
    service: Annotated[str, Form()],
    month: Annotated[str, Form()],
    move_date: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    acc_credit: Annotated[str, Form()] = "",
    set_value: Annotated[bool, Form()] = False,
):
    values = {"move_date": move_date, "acc_credit": acc_credit, "amount": amount, "set_value": set_value}
    try:
        base = store.add_service_payment(service, month, move_date, acc_credit, amount, set_value)
    except ValueError as e:
        return render_service_payment_form(request, store.load(), service, month, values, error=str(e))
    snapshot = store.load()
    what = f"Added {base} ({service.strip()}): {amount_text(snapshot.accounts.get(acc_credit), amount, store.settings.currency)} for {month}"
    if set_value:
        what += ", now its value"
    future = " (dated in the future)" if move_date > dt.date.today().isoformat() else ""
    response = render_service_payment_form(
        request, snapshot, service, month, {"move_date": move_date, "acc_credit": acc_credit}, success=what + future,
    )
    response.headers["HX-Trigger"] = "services-changed"
    return response


def entered_prices(account: list[str] | None, investment: list[str] | None, price: list[str] | None) -> dict:
    """What the prices form (or that of the capital already repaid) has typed in, row by row, by account and investment."""
    rows = zip(account or [], investment or [], price or [])
    return {(a, name): value for a, name, value in rows}


@router.get("/form/prices")
def prices_form(
    request: Request,
    store: StoreDep,
    date: str = "",
    account: Annotated[list[str] | None, Query()] = None,
    investment: Annotated[list[str] | None, Query()] = None,
    price: Annotated[list[str] | None, Query()] = None,
):
    """The prices form, up to date with the investments, keeping what was typed in."""
    return render_prices_form(request, store.load(), date, entered_prices(account, investment, price))


@router.post("/investments/prices")
def update_prices(
    request: Request,
    store: StoreDep,
    date: Annotated[str, Form()],
    account: Annotated[list[str] | None, Form()] = None,
    investment: Annotated[list[str] | None, Form()] = None,
    price: Annotated[list[str] | None, Form()] = None,
):
    entered = entered_prices(account, investment, price)
    try:
        added, unchanged = store.add_prices(date, [(*key, value) for key, value in entered.items()])
    except ValueError as e:
        return render_prices_form(request, store.load(), date, entered, error=str(e))
    # Keep the date, for other investments priced on it.
    skipped = f"; {unchanged} unchanged left out" if unchanged else ""
    if not added:
        message = "No price changed: nothing to add" if unchanged else "Fill in a new price to add it"
        return render_prices_form(request, store.load(), date, entered, error=message)
    response = render_prices_form(
        request, store.load(), date, success=f"Added {added} price{'s' if added > 1 else ''} on {date}{skipped}",
    )
    response.headers["HX-Trigger"] = "prices-changed"
    return response


@router.get("/form/repaid")
def repaid_form(
    request: Request,
    store: StoreDep,
    account: Annotated[list[str] | None, Query()] = None,
    investment: Annotated[list[str] | None, Query()] = None,
    repaid: Annotated[list[str] | None, Query()] = None,
):
    """The form of the capital already repaid, up to date with the investments, keeping what was typed in."""
    return render_repaid_form(request, store.load(), entered_prices(account, investment, repaid))


@router.post("/investments/repaid")
def set_repaid(
    request: Request,
    store: StoreDep,
    account: Annotated[list[str] | None, Form()] = None,
    investment: Annotated[list[str] | None, Form()] = None,
    repaid: Annotated[list[str] | None, Form()] = None,
):
    entered = entered_prices(account, investment, repaid)
    try:
        changed = store.set_repaid([(*key, value) for key, value in entered.items()])
    except ValueError as e:
        return render_repaid_form(request, store.load(), entered, error=str(e))
    if not changed:
        return render_repaid_form(request, store.load(), error="No percentage changed: nothing to save")
    response = render_repaid_form(request, store.load(), success=f"Saved the capital already repaid of {changed} investment{'s' if changed > 1 else ''}")
    response.headers["HX-Trigger"] = "repaid-changed"
    return response


@router.post("/investments/movements/{index}/delete", response_class=Response)
def delete_investment_movement(store: StoreDep, index: int, fingerprint: Annotated[str, Form()]):
    try:
        store.delete_investment(index, fingerprint)
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return Response(status_code=200, headers={"HX-Trigger": "investments-changed"})


@router.post("/investments/interest/{index}/delete", response_class=Response)
def delete_interest_movement(store: StoreDep, index: int, fingerprint: Annotated[str, Form()]):
    try:
        store.delete_interest(index, fingerprint)
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return Response(status_code=200, headers={"HX-Trigger": "investments-changed"})


@router.get("/form/conversion-fields")
def form_conversion_fields(
    request: Request, store: StoreDep, sold: str = "", bought: str = "", changed: str = "",
    acc_from: str = "", acc_to: str = "", amount_sold: str = "", amount_bought: str = "",
):
    snapshot = store.load()
    values = {"acc_from": acc_from, "acc_to": acc_to, "amount_sold": amount_sold, "amount_bought": amount_bought}
    return templates.TemplateResponse(
        request,
        "_conversion_fields.html",
        {
            **conversion_fields(snapshot, sold, bought, changed),
            "currency": store.settings.currency,
            "base_currency": snapshot.base_currency.name,
            "values": values,
        },
    )


@router.get("/conversions")
def conversions(request: Request, store: StoreDep, currency: str = "", account: str = "", initial: bool = False):
    """
    The conversions, of the currency and account picked in the filter if any, and the
    initial movements if asked (see views.conversion_filter), with the filter itself, out of band.
    """
    return templates.TemplateResponse(
        request, "_conversions.html", {**conversion_filter(store.load(), currency, account, initial), "oob": True}
    )


@router.post("/conversions")
def create_conversion(
    request: Request,
    store: StoreDep,
    move_date: Annotated[str, Form()],
    sold: Annotated[str, Form()],
    bought: Annotated[str, Form()],
    amount_sold: Annotated[str, Form()],
    amount_bought: Annotated[str, Form()],
    acc_from: Annotated[str, Form()] = "",
    acc_to: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
):
    values = {
        "move_date": move_date, "sold": sold, "bought": bought, "acc_from": acc_from, "acc_to": acc_to,
        "amount_sold": amount_sold, "amount_bought": amount_bought, "comment": comment,
    }
    try:
        base_movement = store.add_exchange(
            move_date, sold, bought, acc_from, acc_to, amount_sold, amount_bought, comment
        )
    except ValueError as e:
        return render_conversion_form(request, store.load(), values, error=str(e))
    # Keep date, currencies and accounts to speed up entering similar conversions.
    keep = {
        "move_date": move_date, "sold": sold, "bought": bought, "acc_from": acc_from, "acc_to": acc_to,
    }
    value = float(amount_sold.replace(",", ""))
    response = render_conversion_form(
        request, store.load(), keep,
        success=f"Added {base_movement}: {value:,.2f} {sold} sold for {float(amount_bought.replace(',', '')):,.2f} {bought}"
        + (" (dated in the future)" if move_date > dt.date.today().isoformat() else ""),
    )
    response.headers["HX-Trigger"] = "conversions-changed"
    return response


@router.post("/conversions/{index}/delete", response_class=Response)
def delete_conversion(store: StoreDep, index: int, fingerprint: Annotated[str, Form()]):
    try:
        store.delete_conversion(index, fingerprint)
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return Response(status_code=200, headers={"HX-Trigger": "conversions-changed"})


@router.post("/debt/movements")
def create_debt_movement(
    request: Request,
    store: StoreDep,
    move_date: Annotated[str, Form()],
    base_movement: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    who: Annotated[str, Form()] = "",
    acc_debit: Annotated[str, Form()] = "",
    acc_credit: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
    remaining_as_difference: Annotated[bool, Form()] = False,
    amount_debt: Annotated[str, Form()] = "",
):
    values = {
        "move_date": move_date, "base_movement": base_movement, "acc_debit": acc_debit,
        "acc_credit": acc_credit, "amount": amount, "who": who, "comment": comment,
        "remaining_as_difference": remaining_as_difference, "amount_debt": amount_debt,
    }
    try:
        difference = store.add_debt_movement(
            move_date, base_movement, acc_debit, acc_credit, amount, who, comment, remaining_as_difference,
            amount_debt,
        )
    except ValueError as e:
        return render_debt_form(request, store.load(), values, error=str(e))
    # Keep date and base movement to speed up entering similar movements.
    snapshot = store.load()
    keep = {"move_date": move_date, "base_movement": base_movement}
    debt = snapshot.debt_account_of(base_movement, acc_debit, acc_credit)
    other = snapshot.accounts.get(acc_credit if debt is not None and debt.name == acc_debit else acc_debit)
    symbol = store.settings.currency
    what = amount_text(other, amount, symbol)
    if debt is not None and other is not None and debt.currency.name != other.currency.name and amount_debt.strip():
        what += f" for {amount_text(debt, amount_debt, symbol)}"  # converted when it was made
    if difference:
        what += f" and {difference[0]}: {amount_text(debt, difference[1], symbol)}"
    future = " (dated in the future)" if move_date > dt.date.today().isoformat() else ""
    response = render_debt_form(request, snapshot, keep, success=f"Added {base_movement} ({who.strip()}): {what}{future}")
    response.headers["HX-Trigger"] = "debt-changed"
    return response


@router.post("/debt/exchanges")
def create_debt_exchange(
    request: Request,
    store: StoreDep,
    move_date: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    acc_debit: Annotated[str, Form()] = "",
    who_debit: Annotated[str, Form()] = "",
    acc_credit: Annotated[str, Form()] = "",
    who_credit: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
):
    values = {
        "move_date": move_date, "acc_debit": acc_debit, "who_debit": who_debit, "acc_credit": acc_credit,
        "who_credit": who_credit, "amount": amount, "comment": comment,
    }
    try:
        store.add_debt_exchange(move_date, acc_debit, who_debit, acc_credit, who_credit, amount, comment)
    except ValueError as e:
        return render_debt_exchange_form(request, store.load(), values, error=str(e))
    snapshot = store.load()
    what = amount_text(snapshot.accounts[acc_debit], amount, store.settings.currency)
    future = " (dated in the future)" if move_date > dt.date.today().isoformat() else ""
    response = render_debt_exchange_form(
        request, snapshot, {"move_date": move_date},
        success=f"Added an exchange of {what}: {who_debit.strip()} in {acc_debit}, {who_credit.strip()} in {acc_credit}{future}",
    )
    response.headers["HX-Trigger"] = "debt-changed"
    return response


@router.post("/debt/currency-changes")
def create_debt_currency_change(
    request: Request,
    store: StoreDep,
    move_date: Annotated[str, Form()],
    amount_from: Annotated[str, Form()],
    amount_to: Annotated[str, Form()],
    who: Annotated[str, Form()] = "",
    debt_kind: Annotated[str, Form()] = "",
    acc_from: Annotated[str, Form()] = "",
    acc_to: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
):
    values = {
        "move_date": move_date, "who": who, "debt_kind": debt_kind, "acc_from": acc_from, "acc_to": acc_to,
        "amount_from": amount_from, "amount_to": amount_to, "comment": comment,
    }
    try:
        store.add_debt_currency_change(move_date, who, acc_from, acc_to, amount_from, amount_to, comment)
    except ValueError as e:
        return render_debt_currency_form(request, store.load(), values, error=str(e))
    snapshot = store.load()
    symbol = store.settings.currency
    source, target = snapshot.accounts[acc_from], snapshot.accounts[acc_to]
    future = " (dated in the future)" if move_date > dt.date.today().isoformat() else ""
    response = render_debt_currency_form(
        request, snapshot, {"move_date": move_date, "debt_kind": debt_kind},
        success=f"Changed {amount_text(source, amount_from, symbol)} with {who.strip()} in {acc_from} to "
        f"{amount_text(target, amount_to, symbol)} in {acc_to}{future}",
    )
    response.headers["HX-Trigger"] = "debt-changed"
    return response


@router.post("/debt/people")
def create_person(
    request: Request,
    store: StoreDep,
    name: Annotated[str, Form()],
    amount: Annotated[str, Form()] = "",
    expected: Annotated[str, Form()] = "",
):
    values = {"name": name, "amount": amount, "expected": expected}
    try:
        store.add_person(name, amount, expected)
    except ValueError as e:
        return render_person_form(request, values, error=str(e))
    response = render_person_form(request, {}, success=f"Added {name.strip()} to the people")
    # The debt movement form can be about them now, and the tables list them.
    response.headers["HX-Trigger"] = "person-added, debt-changed"
    return response


@router.post("/credit-cards/payments")
def create_card_payment(
    request: Request,
    store: StoreDep,
    move_date: Annotated[str, Form()],
    base_movement: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    acc_debit: Annotated[str, Form()] = "",
    acc_credit: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
    amount_card: Annotated[str, Form()] = "",
    statement: Annotated[str, Form()] = "",
):
    values = {
        "move_date": move_date, "base_movement": base_movement, "acc_debit": acc_debit,
        "acc_credit": acc_credit, "amount": amount, "comment": comment, "amount_card": amount_card,
        "statement": statement,
    }
    try:
        store.add_card_payment(move_date, base_movement, acc_debit, acc_credit, amount, comment, amount_card, statement)
    except ValueError as e:
        return render_card_payment_form(request, store.load(), values, error=str(e))
    # Keep date and base movement to speed up entering similar payments.
    keep = {"move_date": move_date, "base_movement": base_movement}
    response = render_card_payment_form(
        request, store.load(), keep,
        success=(f"Surplus of {acc_credit}" if base_movement == CARD_SURPLUS else f"Paid {acc_debit}")
        + f": {card_amount_text(store, acc_debit, acc_credit, amount)}"
        + (f", of the statement of {statement.strip()}" if statement.strip() else "")
        + (" (dated in the future)" if move_date > dt.date.today().isoformat() else ""),
    )
    response.headers["HX-Trigger"] = "credit-cards-changed"
    return response


def render_closing_dates(request: Request, store: LedgerStore, year: str = "", **extra):
    """The statement closing dates of the credit cards in a year (see views.closing_dates)."""
    context = {**closing_dates(store.load(), year), "settings": store.settings, **extra}
    return templates.TemplateResponse(request, "_closing_dates.html", context)


@router.get("/credit-cards/closing-dates")
def get_closing_dates(request: Request, store: StoreDep, year: str = ""):
    return render_closing_dates(request, store, year)


@router.post("/credit-cards/closing-dates")
def set_closing_date(
    request: Request,
    store: StoreDep,
    card: Annotated[str, Form()],
    month: Annotated[str, Form()],
    date: Annotated[str, Form()] = "",
    year: Annotated[str, Form()] = "",
):
    """Set the closing date of a credit card for a month, or, without a date, autocomplete it again."""
    try:
        store.set_closing_date(card, month, date)
    except ValueError as e:
        return render_closing_dates(request, store, year, closing_error=str(e))
    success = f"Set the closing date of {month} of {card}: {date}" if date.strip() else (
        f"The closing date of {month} of {card} is autocompleted again"
    )
    return render_closing_dates(request, store, year, closing_success=success)


def card_amount_text(store: LedgerStore, acc_debit: str, acc_credit: str, amount: str) -> str:
    """A card payment in the success message: in the currency of the other account, for a card in another one."""
    snapshot, value = store.load(), float(amount.replace(",", ""))
    card = foreign_card(snapshot, acc_debit, acc_credit)
    if card is None:
        return money(value, store.settings.currency)
    return f"{value:,.2f} {snapshot.accounts[acc_credit if card.name == acc_debit else acc_debit].currency.name}"


def render_setup(request: Request, store: LedgerStore, values: dict, **extra):
    return templates.TemplateResponse(
        request,
        "_setup.html",
        {**setup_context(store.load(), values), "settings": store.settings, **extra},
    )


def render_account_form(
    request: Request, store: LedgerStore, values: dict, editing: dict | None = None,
    changed: bool = False, **extra,
):
    """
    The account form alone (see views.account_form); `changed` tells the rest of the
    Accounts tab to reload.
    """
    response = templates.TemplateResponse(
        request, "_account_form.html", {**account_form(store.load(), values, editing), **extra}
    )
    if changed:
        response.headers["HX-Trigger"] = "accounts-changed"
    return response


@router.get("/form/account")
def new_account_form(request: Request, store: StoreDep):
    """A new account form, e.g. to cancel editing an account."""
    return render_account_form(request, store, {})


@router.post("/accounts")
def create_account(
    request: Request,
    store: StoreDep,
    name: Annotated[str, Form()],
    acc_type: Annotated[str, Form()],
    description: Annotated[str, Form()] = "",
    # Required, but checked by the store so the form shows a readable error
    initial_amount: Annotated[str, Form()] = "",
    currency: Annotated[str, Form()] = "",
    is_liquid: Annotated[bool, Form()] = False,
    initial_date: Annotated[str, Form()] = "",
    check: Annotated[str, Form()] = "",  # one AccountCheck value, or none
    interest_frequency: Annotated[str, Form()] = "",  # an InterestFrequency value, or none
):
    try:
        store.add_account(
            name, acc_type, description, initial_amount, currency, is_liquid, initial_date,
            [check] if check else [], interest_frequency,
        )
    except ValueError as e:
        values = {
            "acc_type": acc_type, "acc_name": name, "acc_description": description,
            "acc_currency": currency, "acc_is_liquid": is_liquid,
            "acc_initial_amount": initial_amount, "acc_initial_date": initial_date,
            "acc_check": check, "acc_interest_frequency": interest_frequency,
        }
        return render_account_form(request, store, values, account_error=str(e))
    return render_account_form(
        request, store, {"acc_type": acc_type, "acc_currency": currency},
        changed=True, account_success=f"Added account {name.strip()}",
    )


def editable_account(store: LedgerStore, name: str):
    """An account that can be edited in the Accounts tab (see views.EDITABLE_ACCOUNT_TYPES)."""
    account = store.load().accounts.get(name)
    if account is None or account.acc_type not in EDITABLE_ACCOUNT_TYPES:
        raise HTTPException(status_code=404, detail=f"No asset or liability account {name!r}")
    if isinstance(account, DebtAccount):
        where = "accounts" if name in BUILT_IN_DEBTS else "currencies"
        raise HTTPException(status_code=422, detail=f"The debt account {name!r} is edited in the {where} YAML")
    return account


@router.get("/accounts/edit")
def edit_account_form(request: Request, store: StoreDep, name: str):
    """The account form filled with an account, to edit it."""
    account = editable_account(store, name)
    return render_account_form(request, store, account_values(account), editing=account_editing(account))


@router.post("/accounts/edit")
def edit_account(
    request: Request,
    store: StoreDep,
    name: Annotated[str, Form()],
    description: Annotated[str, Form()] = "",
    initial_amount: Annotated[str, Form()] = "",
    is_liquid: Annotated[bool, Form()] = False,
    initial_date: Annotated[str, Form()] = "",
    check: Annotated[str, Form()] = "",  # one AccountCheck value, or none
    interest_frequency: Annotated[str, Form()] = "",  # an InterestFrequency value, or none
    # Of an investment account: whether it only moves money with these accounts; None to leave it as it is
    limit_accounts: Annotated[bool | None, Form()] = None,
    balance_accounts: Annotated[list[str], Form()] = [],  # noqa: B006 (FastAPI copies it)
):
    account = editable_account(store, name)
    try:
        store.edit_account(
            name, description, initial_amount, is_liquid, initial_date, [check] if check else [], interest_frequency,
            limit_accounts, balance_accounts,
        )
    except ValueError as e:
        values = {
            "acc_type": account.acc_type.value, "acc_name": name, "acc_description": description,
            "acc_currency": account.currency.name, "acc_is_liquid": is_liquid,
            "acc_initial_amount": initial_amount, "acc_initial_date": initial_date,
            "acc_check": check, "acc_interest_frequency": interest_frequency,
            "acc_limit_accounts": limit_accounts, "acc_balance_accounts": balance_accounts,
        }
        return render_account_form(request, store, values, editing=account_editing(account), account_error=str(e))
    return render_account_form(request, store, {}, changed=True, account_success=f"Updated account {name}")


def audit_values(form) -> dict[str, str]:
    """The balances filled in, by account, from a "balance:<account>" field per account."""
    return {k.removeprefix("balance:"): str(v) for k, v in form.items() if k.startswith("balance:")}


def render_audit(request: Request, store: LedgerStore, values: dict[str, str], save: bool = False, **extra):
    """
    The results of an audit, saved to the history with `save`, or the form again with what
    is wrong with it (see views.audit_results).
    """
    snapshot = store.load()
    try:
        context = audit_results(snapshot, values)
        if save:
            context["audit_id"] = store.add_audit(audit_entries(context["results"]))
    except ValueError as e:
        context = {**audit_form(snapshot, values), "audit_error": str(e)}
    context["history"] = audit_history(snapshot, store.load_audits())
    return templates.TemplateResponse(request, "_audit.html", {**context, **extra})


@router.post("/audit")
async def audit(request: Request, store: StoreDep):
    """Confirm the balances filled in: only now are they shown next to the actual ones, and saved as an audit."""
    values = audit_values(await request.form())
    return await run_in_threadpool(lambda: render_audit(request, store, values, save=True))


@router.post("/audit/correct")
async def correct_balance(request: Request, store: StoreDep):
    """
    Correct an account to its balance filled in (see LedgerStore.correct_balance), marking
    it in its audit, keeping the results.
    """
    form = await request.form()
    name, values, audit_id = str(form.get("account", "")), audit_values(form), str(form.get("audit", ""))
    return await run_in_threadpool(_correct_balance, request, store, name, values, audit_id)


def _correct_balance(request: Request, store: LedgerStore, name: str, values: dict, audit_id: str):
    try:
        corrected = store.correct_audited_balance(audit_id, name, values.get(name, ""))
    except (ValueError, LedgerDataError) as e:
        return render_audit(request, store, values, audit_failure=str(e), audit_id=audit_id)
    if corrected is None:
        return render_audit(request, store, values, audit_success=f"The balance of {name} was already right", audit_id=audit_id)
    base_movement, amount = corrected
    return render_audit(
        request, store, values, audit_id=audit_id,
        audit_success=f"Corrected {name}: {base_movement} of {money(amount, store.settings.currency)}",
    )


def render_work(request: Request, store: LedgerStore, form: dict | None = None, **extra):
    """The work history of the Work tab, refreshing what the companies owe in Wo after it (see work.html)."""
    response = templates.TemplateResponse(
        request, "_work.html", {**build_work(store.load_work(), form, store.load_cpi()), **extra}
    )
    response.headers["HX-Trigger"] = "work-changed"
    return response


@router.get("/work/form")
def work_month_form(request: Request, store: StoreDep, month: str = ""):
    """The work month form, filled with a month's values to edit it."""
    return templates.TemplateResponse(
        request, "_work_form.html", {"form": work_form(store.load_work(), month.strip())}
    )


@router.post("/work/months")
async def save_work_month(
    request: Request,
    store: StoreDep,
    month: Annotated[str, Form()] = "",
    company: Annotated[str, Form()] = "",
    position: Annotated[str, Form()] = "",
    gross: Annotated[str, Form()] = "",
    payment_date: Annotated[str, Form()] = "",
):
    # One "deduction:<base movement>" field per deduction of the salary
    deductions = {
        k.removeprefix("deduction:"): str(v) for k, v in (await request.form()).items() if k.startswith("deduction:")
    }
    return await run_in_threadpool(
        _save_work_month, request, store, month, company, position, gross, payment_date, deductions,
    )


def _save_work_month(
    request: Request, store: LedgerStore, month: str, company: str, position: str, gross: str, payment_date: str,
    deductions: dict[str, str],
):
    try:
        created = store.save_month(month, company, position, gross, deductions, payment_date)
    except ValueError as e:
        values = {
            "company": company, "position": position, "gross": gross, "deductions": deductions,
            "payment_date": payment_date,
        }
        work = store.load_work()
        form = {**work_form(work, month.strip(), values), "error": str(e)}
        return render_work(request, store, form)
    work = store.load_work()
    what = f"{position.strip()} at {company.strip()}" if company.strip() else "no job"
    form = {
        **work_form(work),
        "success": f"{'Added' if created else 'Updated'} {month.strip()} ({what})",
    }
    return render_work(request, store, form)


@router.get("/work/collection-form")
def work_collection_form(request: Request, store: StoreDep, company: str = "", move_date: str = "", acc_debit: str = ""):
    """The Salary received form, with what the company picked owes as the amount."""
    values = {k: v for k, v in {"move_date": move_date, "acc_debit": acc_debit}.items() if v}
    return render_collection_form(request, store.load(), company.strip(), values)


@router.post("/work/collections")
def create_collection(
    request: Request,
    store: StoreDep,
    company: Annotated[str, Form()],
    move_date: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    acc_debit: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
):
    """A company paying what it owes in Wo: a Loan - Collected crediting it."""
    values = {"move_date": move_date, "acc_debit": acc_debit, "amount": amount, "comment": comment}
    try:
        store.add_debt_movement(move_date, LOAN_COLLECTED, acc_debit, WORK_LOAN, amount, company, comment)
    except ValueError as e:
        return render_collection_form(request, store.load(), company, values, error=str(e))
    snapshot = store.load()
    what = f"Added {LOAN_COLLECTED} ({company.strip()}): {amount_text(snapshot.accounts.get(acc_debit), amount, store.settings.currency)}"
    future = " (dated in the future)" if move_date > dt.date.today().isoformat() else ""
    response = render_collection_form(
        request, snapshot, company, {"move_date": move_date, "acc_debit": acc_debit}, success=what + future,
    )
    response.headers["HX-Trigger"] = "work-changed"
    return response


@router.post("/work/months/{index}/delete")
def delete_work_month(
    request: Request, store: StoreDep, index: int, fingerprint: Annotated[str, Form()]
):
    try:
        store.delete_month(index, fingerprint)
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return render_work(request, store)


@router.post("/results/result-types")
def create_result_type(
    request: Request,
    store: StoreDep,
    name: Annotated[str, Form()],
    long_name: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    employment: Annotated[bool, Form()] = False,
):
    try:
        store.add_result_type(name, long_name, description, employment)
    except ValueError as e:
        values = {"rt_name": name, "rt_long_name": long_name, "rt_description": description, "rt_employment": employment}
        return render_setup(request, store, values, result_type_error=str(e))
    return render_setup(
        request, store, {}, result_type_success=f"Added result type {name.strip()}"
    )


@router.post("/results/base-movements")
def create_base_movement(
    request: Request,
    store: StoreDep,
    name: Annotated[str, Form()],
    move_type: Annotated[str, Form()],
    description: Annotated[str, Form()] = "",
    debit: Annotated[str, Form()] = "",
    credit: Annotated[str, Form()] = "",
    result_type: Annotated[str, Form()] = "",
):
    try:
        store.add_base_movement(name, move_type, description, debit, credit, result_type)
    except ValueError as e:
        values = {
            "move_type": move_type, "base_name": name, "base_description": description,
            "debit": debit, "credit": credit, "result_type": result_type,
        }
        return render_setup(request, store, values, base_error=str(e))
    return render_setup(
        request, store, {"move_type": move_type, "result_type": result_type},
        base_success=f"Added base movement {name.strip()}",
    )


INVEST_SOURCES = {"movements": "investments", "interest": "interest"}  # in the URLs, the CSV of the movement


@router.get("/form/invest-movement")
def invest_movement_form(
    request: Request, store: StoreDep, move_date: str = "", move_type: str = "", base_movement: str = "",
    acc_debit: str = "", acc_credit: str = "", currency: str = "",
):
    """
    A new investment movement form, e.g. to cancel editing one, or filled in with these
    values, e.g. the interest on money of a period without it (see views.missing_interest).
    """
    given = {
        "move_date": move_date, "move_type": move_type, "base_movement": base_movement,
        "acc_debit": acc_debit, "acc_credit": acc_credit, "currency": currency,
    }
    return render_invest_form(request, store.load(), {k: v for k, v in given.items() if v})


@router.get("/investments/{source}/{index}/edit")
def edit_investment_movement_form(
    request: Request, store: StoreDep, source: Literal["movements", "interest"], index: int, fingerprint: str
):
    """The investment movement form filled with a row of the investments or interest CSV, to edit it."""
    field = INVEST_SOURCES[source]
    editing, snapshot = editing_of(store, field, index, fingerprint, f"/investments/{source}/{index}/edit")
    m = next(m for m in build_invest_movements(snapshot) if m["source"] == field and m["index"] == index)
    values = {
        "move_date": m["date"], "move_type": m["type"], "base_movement": m["base"],
        "acc_debit": m["debit"], "acc_credit": m["credit"], "amount": f"{m['amount']:,.2f}",
        "comment": m["comment"], "investment": m["investment"], "quantity": m["quantity"], "repaid": m["repaid"],
        "investment_account": m["account"] or "",
    }
    return render_invest_form(request, snapshot, values, editing=editing)


@router.post("/investments/{source}/{index}/edit")
def edit_investment_movement(
    request: Request,
    store: StoreDep,
    source: Literal["movements", "interest"],
    index: int,
    fingerprint: Annotated[str, Form()],
    move_date: Annotated[str, Form()],
    base_movement: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    move_type: Annotated[str, Form()] = "",
    acc_debit: Annotated[str, Form()] = "",
    acc_credit: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
    investment: Annotated[str, Form()] = "",
    quantity: Annotated[str, Form()] = "",
    investment_account: Annotated[str, Form()] = "",  # only narrows down the investments of the form
    fees: Annotated[str, Form()] = "",
    repaid: Annotated[str, Form()] = "",
):
    values = {
        "move_date": move_date, "move_type": move_type, "base_movement": base_movement,
        "acc_debit": acc_debit, "acc_credit": acc_credit,
        "amount": amount, "comment": comment, "repaid": repaid,
        "investment": investment, "quantity": quantity, "investment_account": investment_account,
    }
    field = INVEST_SOURCES[source]
    editing, _ = editing_of(store, field, index, fingerprint, f"/investments/{source}/{index}/edit")
    try:
        if fees.strip():
            raise ValueError("Add the broker fees of a movement already saved as their own movement")
        store.edit_investment(
            field, index, fingerprint, move_date, base_movement, acc_debit, acc_credit, amount, comment,
            investment, quantity, repaid,
        )
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        return render_invest_form(request, store.load(), values, error=str(e), editing=editing)
    of = f" of {investment.strip()}" if investment.strip() else ""
    value = money(float(amount.replace(",", "")), store.settings.currency)
    response = render_invest_form(
        request, store.load(), {}, success=updated(editing, f"{base_movement}{of}: {value}", move_date)
    )
    response.headers["HX-Trigger"] = "investments-changed"
    return response


@router.get("/form/conversion")
def conversion_form(request: Request, store: StoreDep):
    """A new conversion form, e.g. to cancel editing one."""
    return render_conversion_form(request, store.load(), {})


@router.get("/conversions/{index}/edit")
def edit_conversion_form(request: Request, store: StoreDep, index: int, fingerprint: str):
    """
    The conversion form filled with a row of the conversions CSV, to edit it: with both
    rows of a cross conversion (see store.conversion_pairs).
    """
    editing, snapshot = editing_of(store, "conversions", index, fingerprint)
    conversions = {c["index"]: c for c in build_conversions(snapshot)}
    c = conversions[index]
    if c["pair"] is not None:
        # Its Foreign currency - Sold row, then its Foreign currency - Bought one
        out, into = sorted([c, conversions[c["pair"]]], key=lambda r: r["index"])
        values = {
            "move_date": c["date"], "sold": out["currency"], "bought": into["currency"], "acc_from": out["credit"],
            "acc_to": into["debit"], "amount_sold": f"{out['other_amount']:,.4f}",
            "amount_bought": f"{into['other_amount']:,.4f}", "comment": c["comment"],
        }
        return render_conversion_form(request, snapshot, values, editing=editing)
    base, other = snapshot.base_currency.name, c["currency"]
    base_amount, other_amount = f"{c['amount']:,.2f}", f"{c['other_amount']:,.4f}"
    # The account to (debit) gets the currency bought, from the account from (credit).
    sold, bought, amount_sold, amount_bought = (
        (base, other, base_amount, other_amount) if c["bought"] else (other, base, other_amount, base_amount)
    )
    values = {
        "move_date": c["date"], "sold": sold, "bought": bought, "acc_from": c["credit"], "acc_to": c["debit"],
        "amount_sold": amount_sold, "amount_bought": amount_bought, "comment": c["comment"],
    }
    return render_conversion_form(request, snapshot, values, editing=editing)


@router.post("/conversions/{index}/edit")
def edit_conversion(
    request: Request,
    store: StoreDep,
    index: int,
    fingerprint: Annotated[str, Form()],
    move_date: Annotated[str, Form()],
    sold: Annotated[str, Form()],
    bought: Annotated[str, Form()],
    amount_sold: Annotated[str, Form()],
    amount_bought: Annotated[str, Form()],
    acc_from: Annotated[str, Form()] = "",
    acc_to: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
):
    values = {
        "move_date": move_date, "sold": sold, "bought": bought, "acc_from": acc_from, "acc_to": acc_to,
        "amount_sold": amount_sold, "amount_bought": amount_bought, "comment": comment,
    }
    editing, _ = editing_of(store, "conversions", index, fingerprint)
    try:
        base_movement = store.edit_exchange(
            index, fingerprint, move_date, sold, bought, acc_from, acc_to, amount_sold, amount_bought, comment
        )
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        return render_conversion_form(request, store.load(), values, error=str(e), editing=editing)
    what = (
        f"{base_movement}: {float(amount_sold.replace(',', '')):,.2f} {sold} sold for "
        f"{float(amount_bought.replace(',', '')):,.2f} {bought}"
    )
    response = render_conversion_form(request, store.load(), {}, success=updated(editing, what, move_date))
    response.headers["HX-Trigger"] = "conversions-changed"
    return response


@router.get("/form/debt-bases")
def form_debt_bases(request: Request, store: StoreDep, debt_kind: str = "", who: str = ""):
    """
    The debt base movements of a kind of the People tab (see views.debt_form_fields), still
    about `who` if they can be (see Creditor.accounts).
    """
    return templates.TemplateResponse(
        request, "_debt_bases.html", {**debt_form_fields(store.load(), kind=debt_kind), "values": {"who": who}}
    )


@router.get("/form/debt-difference")
def form_debt_difference(
    request: Request, store: StoreDep, base_movement: str = "", who: str = "", amount: str = "",
    remaining_as_difference: bool = False, acc_debit: str = "", acc_credit: str = "", amount_debt: str = "",
):
    """What the debt movement form would leave with someone, and the Difference settling it."""
    context = (
        debt_difference(store.load(), base_movement, who, amount, acc_debit, acc_credit, amount_debt)
        if remaining_as_difference else {}
    )
    return templates.TemplateResponse(request, "_debt_difference.html", {"asked": remaining_as_difference, **context})


@router.get("/form/debt-exchange-fields")
def form_debt_exchange_fields(
    request: Request, store: StoreDep, acc_debit: str = "", who_debit: str = "", acc_credit: str = "",
    who_credit: str = "", amount: str = "",
):
    """The fields of the Debt/loan exchange form for the accounts picked, still about who was picked if they can be."""
    values = {"acc_debit": acc_debit, "who_debit": who_debit, "acc_credit": acc_credit, "who_credit": who_credit, "amount": amount}
    return templates.TemplateResponse(
        request, "_debt_exchange_fields.html",
        {"currency": store.settings.currency, "values": values, **exchange_fields(store.load(), values)},
    )


@router.get("/form/debt-currency-fields")
def form_debt_currency_fields(
    request: Request, store: StoreDep, debt_kind: str = "", who: str = "", acc_from: str = "", acc_to: str = "",
    amount_from: str = "", amount_to: str = "",
):
    """The fields of the Change debt/loan currency form for the kind and accounts picked."""
    values = {
        "debt_kind": debt_kind, "who": who, "acc_from": acc_from, "acc_to": acc_to,
        "amount_from": amount_from, "amount_to": amount_to,
    }
    return templates.TemplateResponse(
        request, "_debt_currency_fields.html",
        {"currency": store.settings.currency, "values": values, **currency_change_fields(store.load(), values)},
    )


@router.get("/form/debt-movement")
def debt_movement_form(request: Request, store: StoreDep):
    """A new debt movement form, e.g. to cancel editing one."""
    return render_debt_form(request, store.load(), {})


@router.get("/debt/movements/{index}/edit")
def edit_debt_movement_form(request: Request, store: StoreDep, index: int, fingerprint: str):
    """
    The debt movement form filled with a row of the ledger CSV, to edit it: who its
    comment names, and the rest of the comment.
    """
    editing, snapshot = editing_of(store, "rows", index, fingerprint)
    values = ledger_values(snapshot.rows.iloc[index])
    debts = [a for n in (values["acc_debit"], values["acc_credit"]) if isinstance(a := snapshot.accounts.get(n), DebtAccount)]
    who = debts[0].creditor_in(values["comment"]) if debts else None
    values["amount_debt"] = snapshot.rows.iloc[index].get(OTHER_AMOUNT, "")
    if who:
        comment = values["comment"]
        rest = comment[len(who):].lstrip(":").strip() if comment.lower().startswith(who.lower()) else comment
        values |= {"who": who, "comment": rest}
    return render_debt_form(request, snapshot, values, editing=editing)


@router.post("/debt/movements/{index}/edit")
def edit_debt_movement(
    request: Request,
    store: StoreDep,
    index: int,
    fingerprint: Annotated[str, Form()],
    move_date: Annotated[str, Form()],
    base_movement: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    who: Annotated[str, Form()] = "",
    acc_debit: Annotated[str, Form()] = "",
    acc_credit: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
    amount_debt: Annotated[str, Form()] = "",
):
    values = {
        "move_date": move_date, "base_movement": base_movement, "acc_debit": acc_debit,
        "acc_credit": acc_credit, "amount": amount, "who": who, "comment": comment, "amount_debt": amount_debt,
    }
    editing, _ = editing_of(store, "rows", index, fingerprint)
    try:
        store.edit_debt_movement(
            index, fingerprint, move_date, base_movement, acc_debit, acc_credit, amount, who, comment, amount_debt,
        )
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        return render_debt_form(request, store.load(), values, error=str(e), editing=editing)
    value = money(float(amount.replace(",", "")), store.settings.currency)
    response = render_debt_form(
        request, store.load(), {}, success=updated(editing, f"{base_movement} ({who.strip()}): {value}", move_date)
    )
    response.headers["HX-Trigger"] = "debt-changed"
    return response


@router.get("/form/card-payment")
def card_payment_form(request: Request, store: StoreDep, base_movement: str = ""):
    """A new card payment form, e.g. to cancel editing one."""
    return render_card_payment_form(request, store.load(), {"base_movement": base_movement})


@router.get("/credit-cards/payments/{index}/edit")
def edit_card_payment_form(request: Request, store: StoreDep, index: int, fingerprint: str):
    """The card payment form filled with a row of the ledger CSV, to edit it."""
    editing, snapshot = editing_of(store, "rows", index, fingerprint)
    row = snapshot.rows.iloc[index]
    values = {**ledger_values(row), "amount_card": row.get(OTHER_AMOUNT, ""), "statement": str(row.get(STATEMENT_COLUMN, "")).strip()}
    return render_card_payment_form(request, snapshot, values, editing=editing)


@router.post("/credit-cards/payments/{index}/edit")
def edit_card_payment(
    request: Request,
    store: StoreDep,
    index: int,
    fingerprint: Annotated[str, Form()],
    move_date: Annotated[str, Form()],
    base_movement: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    acc_debit: Annotated[str, Form()] = "",
    acc_credit: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
    amount_card: Annotated[str, Form()] = "",
    statement: Annotated[str, Form()] = "",
):
    values = {
        "move_date": move_date, "base_movement": base_movement, "acc_debit": acc_debit,
        "acc_credit": acc_credit, "amount": amount, "comment": comment, "amount_card": amount_card,
        "statement": statement,
    }
    editing, _ = editing_of(store, "rows", index, fingerprint)
    try:
        store.edit_card_payment(
            index, fingerprint, move_date, base_movement, acc_debit, acc_credit, amount, comment, amount_card, statement,
        )
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        return render_card_payment_form(request, store.load(), values, error=str(e), editing=editing)
    value = money(float(amount.replace(",", "")), store.settings.currency)
    response = render_card_payment_form(
        request, store.load(), {}, success=updated(editing, f"payment of {acc_debit}: {value}", move_date)
    )
    response.headers["HX-Trigger"] = "credit-cards-changed"
    return response


@router.post("/debt/movements/{index}/delete", response_class=Response)
def delete_debt_movement(store: StoreDep, index: int, fingerprint: Annotated[str, Form()]):
    try:
        store.delete_debt_movement(index, fingerprint)
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return Response(status_code=200, headers={"HX-Trigger": "debt-changed, services-changed, work-changed"})


@router.post("/credit-cards/payments/{index}/delete", response_class=Response)
def delete_card_payment(store: StoreDep, index: int, fingerprint: Annotated[str, Form()]):
    try:
        store.delete(index, fingerprint, card_payment=True)
    except StaleRowError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return Response(status_code=200, headers={"HX-Trigger": "credit-cards-changed"})
