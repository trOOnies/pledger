"""currencies.py: the weekly values of the other currencies, and the monthly inflation of the base one."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from pledger.web.dependencies import StoreDep
from pledger.web.schemas import CurrencyWeekIn, InflationIn
from pledger.web.views import build_currencies, currency_weeks

router = APIRouter(prefix="/api/currencies", tags=["currencies"])


@router.get("")
def list_currency_weeks(store: StoreDep):
    """
    The weekly values of the other currencies in the base currency (newest first, a cell
    per currency of `week_currencies`), and the past weeks of each one without a known value.
    """
    return currency_weeks(store.load())


@router.put("")
def save_currency_week(store: StoreDep, week: CurrencyWeekIn):
    """Save the values of a date of the currencies CSV; the Foreign currency movements follow from them."""
    try:
        date = store.save_currency_week(week.date, {k: str(v) for k, v in week.values.items()})
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return {"ok": True, "date": date}


@router.get("/inflation")
def list_inflation(store: StoreDep):
    """
    The inflation of each month of the base currency (a ratio), oldest first, with the CPI at its
    end, and the past months still estimated.
    """
    data = build_currencies(store.load())
    return {"months": data["inflation_months"], "overdue": data["overdue_inflation"]}


@router.put("/inflation")
def save_inflation(store: StoreDep, inflation: InflationIn):
    """Save the inflation of a month of the base currency CSV, a percentage; none leaves it estimated."""
    try:
        month = store.save_inflation(inflation.month, "" if inflation.value is None else inflation.value)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return {"ok": True, "month": month}
