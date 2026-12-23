"""investments.py: the Investments tab: holdings, results, interest on money and their forms."""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection

from pledger.enums import InterestFrequency, InvestmentType, MovementType
from pledger.models import (
    INVESTMENT,
    InvestmentAccount,
    month_last_day,
    next_month,
    rounds_to_zero,
)
from pledger.web.store import (
    BEFORE_COLUMN,
    BROKER_FEES,
    CAPITAL_REPAYMENT,
    FEE_BASES,
    GENERATED,
    INTEREST,
    INTEREST_ACCOUNT,
    INTEREST_GAIN,
    INVESTMENT_COLUMN,
    INVESTMENT_SOLD,
    QUANTITY_COLUMN,
    QUANTITY_REQUIRED,
    REPAID_COLUMN,
    Snapshot,
    interest_fingerprint,
    is_capital,
    row_fingerprint,
)
from pledger.web.store.common import _quantity_text
from pledger.web.store.investments import capital_left
from pledger.web.views.charts import column_chart, line_chart, with_real
from pledger.web.views.common import grouped_composition, month_end, movement_rows
from pledger.web.views.forms import (
    account_fields,
    bases_by_type,
    by_group,
    default_move_type,
)
from pledger.weeks import Week

INVESTMENT_TYPE_LABELS = {
    InvestmentType.PUBLIC_BOND: "Public bond",
    InvestmentType.PRIVATE_BOND: "Private bond",
    InvestmentType.MUTUAL_FUND: "Mutual fund",
    InvestmentType.ETF: "ETF",
    InvestmentType.FOREX: "Forex",
    InvestmentType.STOCK: "Stock",
    InvestmentType.DERIVATIVE: "Derivative",
    InvestmentType.FIXED_TERM: "Fixed term",
}


NO_TYPE = "No type"  # label of the investments only in the ledger, not in the investments YAML


def is_closed(holding: dict) -> bool:
    """An investment no longer held (or never held): no quantity and no amount."""
    return holding["total_quantity"] == 0 and rounds_to_zero(holding["total_amount"])


def build_investments(snapshot: Snapshot) -> dict:
    """
    Investments held in each investment account, after the ledger movements, grouped
    by type and by account, with their results: the net capital gains (capital
    gains minus losses, whatever was bought or sold since), the totals of the other
    results (dividends, broker fees...) by base movement and their net total. The
    closed ones (see is_closed) are listed apart, and the ones with no type and the
    results naming an unknown investment are flagged.
    """
    unattributed: list[dict] = []
    accounts = snapshot.investment_accounts(unattributed)
    bases = snapshot.invest_base_movements()
    sign = result_signs(snapshot)
    capital = {n for n, b in bases.items() if is_capital(b)}
    # The other base movements with results, in their defined order, and whether they are losses.
    result_bases = {
        n: b.move_type == MovementType.LOSS
        for n, b in bases.items()
        if n not in capital and any(n in r for a in accounts for r in a.results.values())
    }

    def results_of(a: InvestmentAccount, name: str) -> dict:
        results = a.results.get(name, {})
        return {
            "capital": sum(sign[n] * v for n, v in results.items() if n in capital),
            "results": {n: v for n, v in results.items() if n not in capital},
            "total": sum(sign[n] * v for n, v in results.items()),
        }

    closed = sorted(
        (
            {
                "name": name,
                "account": a.name,
                "type": INVESTMENT_TYPE_LABELS.get(h["investment"].type, NO_TYPE),
                **results_of(a, name),
            }
            for a in accounts for name, h in a.investments.items() if is_closed(h)
        ),
        key=lambda c: (c["name"], c["account"]),
    )
    for a in accounts:
        a.investments = {n: h for n, h in a.investments.items() if not is_closed(h)}
    holdings = [
        {
            "account": a.name,
            "name": name,
            "type": INVESTMENT_TYPE_LABELS.get(h["investment"].type, NO_TYPE),
            "amount": h["total_amount"],
            "quantity": h["total_quantity"],
            # Amount per unit; none without a quantity.
            "price": h["total_amount"] / h["total_quantity"] if h["total_quantity"] else None,
            "capital_left": capital_left(h),
            **results_of(a, name),
        }
        for a in accounts
        for name, h in a.investments.items()
    ]
    total = sum(h["amount"] for h in holdings)
    for h in holdings:
        h["share"] = round(100 * h["amount"] / total, 1) + 0.0 if total else 0.0
    held = {
        "amount": total,
        "capital": sum(h["capital"] for h in holdings),
        "results": {n: sum(h["results"].get(n, 0.0) for h in holdings) for n in result_bases},
        "total": sum(h["total"] for h in holdings),
    }
    for i in [*holdings, held]:
        i["fees_share"] = fees_share(i)

    # Types and accounts keep their defined order, listing only the ones with
    # investments. Investment names are only unique within an account.
    by_type = {
        t: {f"{h['name']} ({h['account']})": h["amount"] for h in holdings if h["type"] == t}
        for t in [*INVESTMENT_TYPE_LABELS.values(), NO_TYPE]
        if any(h["type"] == t for h in holdings)
    }
    by_account = {
        a.name: {name: h["total_amount"] for name, h in a.investments.items()}
        for a in accounts
        if a.investments
    }
    interest = build_interest(snapshot)
    return {
        "accounts": [
            {
                "name": a.name,
                "description": a.description,
                "currency": a.currency.name,
                "holdings": len(a.investments),
                "amount": sum(h["total_amount"] for h in a.investments.values()),
            }
            for a in accounts
        ],
        "holdings": holdings,
        "held": held,  # the totals of the holdings
        "has_fees": BROKER_FEES in result_bases,
        "has_repaid": any(h["capital_left"] < 100 for h in holdings),
        "closed": closed,
        "result_bases": result_bases,
        "has_capital": bool(capital),
        "has_results": bool(capital or result_bases),
        # Of the held and closed investments, and the interest on money
        "result_totals": {
            "capital": sum(i["capital"] for i in [*holdings, *closed]),
            **{n: sum(i["results"].get(n, 0.0) for i in [*holdings, *closed]) for n in result_bases},
            "interest": interest["interest_totals"]["net"],
            "total": sum(i["total"] for i in [*holdings, *closed]) + interest["interest_totals"]["net"],
        },
        **interest,
        "unattributed": unattributed,
        "untyped": [h for h in holdings if h["type"] == NO_TYPE],
        "total": total,
        "groupings": {
            "type": grouped_composition(by_type),
            "account": grouped_composition(by_account),
        },
        **investment_charts(snapshot),
    }


def fees_share(results: dict) -> float | None:
    """
    The broker fees of an investment (or of several) as a share of its amount, or
    None without fees or a positive amount.
    """
    fees = results["results"].get(BROKER_FEES, 0.0)
    return fees / results["amount"] if fees and results["amount"] > 0 else None


def interest_movements(snapshot: Snapshot) -> list:
    """
    The movements of interest on money, of the interest CSV: the interest earned or
    paid on the money of a regular account.
    """
    return snapshot.ledger(snapshot.interest_rows).movements


def missing_interest(snapshot: Snapshot) -> list[dict]:
    """
    The accounts of the interest CSV with the periods ended by today with no movement of
    theirs, from the period of their first one on: weeks, each as its Monday, or calendar
    months (YYYY-MM), after the interest frequency of the account (see InterestFrequency), which
    every account of the interest CSV has. Each account has its currency and the `dates` of its
    periods, the date of the movement of interest of each in the form: a week's Monday, a month's
    last day.
    """
    dates: dict[str, set[dt.date]] = {}
    for date, name in zip(snapshot.interest["move_date"], snapshot.interest[INTEREST_ACCOUNT]):
        dates.setdefault(name.strip(), set()).add(dt.date.fromisoformat(date.strip()))
    last_week = Week.of(snapshot.today - dt.timedelta(days=7))  # the last one ended, at the latest yesterday
    last_month = (snapshot.today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")  # the last one ended
    found = []
    for name, seen in dates.items():
        monthly = snapshot.accounts[name].interest_frequency == InterestFrequency.MONTHLY
        missing = []
        if monthly:
            months = {d.strftime("%Y-%m") for d in seen}
            month = min(months)
            while month <= last_month:
                if month not in months:
                    missing.append(month)
                month = next_month(month)
        else:
            weeks = {Week.of(d) for d in seen}
            week = min(weeks)
            while week <= last_week:
                if week not in weeks:
                    missing.append(week.start.isoformat())
                week = Week(week.start + dt.timedelta(days=7))
        if missing:
            frequency = InterestFrequency.MONTHLY if monthly else InterestFrequency.WEEKLY
            found.append({
                "name": name, "frequency": frequency.value, "periods": missing,
                "currency": snapshot.accounts[name].currency.name,
                "dates": [month_last_day(p).isoformat() for p in missing] if monthly else missing,
            })
    return found


def build_interest(snapshot: Snapshot) -> dict:
    """
    The interest on money (see interest_movements) earned and paid in each account with an
    interest frequency (and only those, with movements or not), in their defined order, and its net in each month, from the first month of the
    ledger to the last one. `has_interest` if its base movements are defined.
    """
    moves = interest_movements(snapshot)
    by_account: dict[str, dict] = {}
    for a in snapshot.accounts.values():
        if a.interest_frequency is None:
            continue  # only those with an interest frequency have interest on money
        # Each movement counts for its account on the side that isn't equity.
        mine = [m for m in moves if a in (m.acc_debit, m.acc_credit)]
        gains = sum(m.amount for m in mine if m.move_type == MovementType.GAIN)
        losses = sum(m.amount for m in mine if m.move_type == MovementType.LOSS)
        by_account[a.name] = {
            "name": a.name, "description": a.description, "currency": a.currency.name,
            "frequency": a.interest_frequency.value,
            "gains": gains, "losses": losses, "net": gains - losses, "count": len(mine),
        }
    totals: dict[str, float] = {}  # month to its net interest
    for m in moves:
        sign = 1 if m.move_type == MovementType.GAIN else -1
        month = str(m.move_date)[:7]
        totals[month] = totals.get(month, 0.0) + sign * m.amount
    series = []
    dates = snapshot.all_rows.move_date
    if moves and len(dates):
        cur, last = min(dates)[:7], max(dates)[:7]
        while cur <= last:
            series.append({"month": cur, "value": totals.get(cur, 0.0)})
            cur = next_month(cur)
    accounts = list(by_account.values())
    return {
        "has_interest": bool(INTEREST & snapshot.base_movements.keys()),
        "interest_accounts": accounts,
        "missing_interest": missing_interest(snapshot),
        "interest_gain": INTEREST_GAIN,
        "interest_totals": {k: sum(a[k] for a in accounts) for k in ("gains", "losses", "net")},
        "interest_chart": column_chart(series) if series else None,
        "interest_series": series,
    }


def result_signs(snapshot: Snapshot) -> dict[str, int]:
    """The sign each investment base movement adds to a result with: -1 for losses."""
    return {
        n: -1 if b.move_type == MovementType.LOSS else 1
        for n, b in snapshot.invest_base_movements().items()
    }


def investment_charts(snapshot: Snapshot) -> dict:
    """
    The total invested (the amounts of all investments) and the total result of
    the investments, held or not, and of the interest on money, at the end of each
    month of the ledger. The total invested also gets its real value (see with_real).
    """
    dates = snapshot.all_rows.move_date
    if not len(dates):
        return {"invested_chart": None, "invested_series": [], "result_chart": None, "result_series": []}
    sign = result_signs(snapshot)
    interest = [
        (str(m.move_date)[:7], m.amount if m.move_type == MovementType.GAIN else -m.amount)
        for m in interest_movements(snapshot)
    ]
    invested, result = [], []
    month, last = min(dates)[:7], max(dates)[:7]
    while month <= last:
        accounts = snapshot.investment_accounts(month=month)
        for series, value in (
            (invested, sum(h["total_amount"] for a in accounts for h in a.investments.values())),
            (result, sum(sign[n] * v for a in accounts for r in a.results.values() for n, v in r.items())
                + sum(v for m, v in interest if m <= month)),
        ):
            change = value - series[-1]["value"] if series else value
            series.append({"date": f"{month}-01", "month": month, "value": value, "change": change})
        month = next_month(month)
    invested_real = with_real(
        invested, snapshot.base_currency.customer_price_index, [month_end(p["month"]) for p in invested]
    )
    invested_chart = line_chart(invested)
    if invested_chart:
        invested_chart["real_date"] = invested_real
    return {
        "invested_chart": invested_chart,
        "invested_series": invested,
        "result_chart": line_chart(result),
        "result_series": result,
    }


def build_invest_movements(snapshot: Snapshot) -> list[dict]:
    """
    The movements of the investment base movements, newest first: those of the
    investments CSV, with their investment and quantity, their capital gains and losses
    (see store._capital_rows), right before the movement they come from or at the end of
    the date of their price, and those of the interest CSV. The `index` of the ones of a
    CSV is their row in the CSV of their `source`. Their `account` is the
    investment account on a side, else, like for their results (e.g. broker fees),
    the first one with an investment of their name, else an interest-bearing account on
    a side (one with an interest_frequency, e.g. of its interest on money), if any. Each one has the total amount
    of its investment account, and the amount and quantity of its investment, right after
    it, all the movements counted (see _apply_investments), or None without them.
    """
    holders = [a for a in snapshot.investment_accounts() if a.investments]

    def account_of(m: dict, investment: str) -> str | None:
        sides = [snapshot.accounts[n] for n in (m["debit"], m["credit"])]
        return next(
            (a.name for a in sides if isinstance(a, InvestmentAccount)),
            next(
                (a.name for a in holders if investment and investment in a.investments),
                next((a.name for a in sides if a.interest_frequency is not None), None),
            ),
        )

    # The capital gains and losses by the row of the investments CSV they come right before
    capital, before = snapshot.capital_rows, {}
    generated = capital.drop(columns=[INVESTMENT_COLUMN, BEFORE_COLUMN])
    for m, (_, row) in zip(movement_rows(snapshot, generated, snapshot.ledger(generated))[::-1], capital.iterrows()):
        before.setdefault(row[BEFORE_COLUMN], []).append({
            **m, "fingerprint": "", "editable": False,
            "account": account_of(m, row[INVESTMENT_COLUMN]), "investment": row[INVESTMENT_COLUMN], "quantity": "", "repaid": "",
        })
    movements = []
    for source, rows, generated, fingerprint in (
        ("investments", snapshot.investments, snapshot.investment_rows, row_fingerprint),
        ("interest", snapshot.interest, snapshot.interest_rows, interest_fingerprint),
    ):
        # movement_rows lists them newest first: back to the order of the CSV
        moves = movement_rows(snapshot, generated, snapshot.ledger(generated))[::-1]
        for i, (m, (_, row)) in enumerate(zip(moves, rows.iterrows())):
            investment = row.get(INVESTMENT_COLUMN, "")
            if source == "investments":
                movements.extend(before.pop(str(i), []))
            movements.append({
                **m, "index": i, "fingerprint": fingerprint(row), "source": source, "editable": True,
                "account": account_of(m, investment),  # the investment account, if any
                "investment": investment, "quantity": row.get(QUANTITY_COLUMN, ""),
                "repaid": row.get(REPAID_COLUMN, "") if source == "investments" else "",
            })
        if source == "investments":
            movements.extend(before.pop("", []))  # of the prices, at the end of their date
    movements.sort(key=lambda m: m["date"])  # stable: in their order on each date
    # From the initial amounts and quantities of the investments file
    totals = {a.name: sum(h["total_amount"] for h in a.investments.values())
              for a in snapshot.accounts.values() if isinstance(a, InvestmentAccount)}
    held = {(a.name, n): [h["total_amount"], h["total_quantity"]]
            for a in snapshot.accounts.values() if isinstance(a, InvestmentAccount) for n, h in a.investments.items()}
    for m in movements:
        units = float(str(m["quantity"]).replace(",", "") or 0)
        for name, sign in ((m["debit"], 1), (m["credit"], -1)):
            if name in totals and m["investment"]:
                totals[name] += sign * m["amount"]
                holding = held.setdefault((name, m["investment"]), [0.0, 0.0])
                holding[0] += sign * m["amount"]
                holding[1] += sign * units
        holding = held.get((m["account"], m["investment"])) if m["investment"] else None
        m["account_total"] = totals.get(m["account"])
        m["investment_amount"], m["investment_quantity"] = holding if holding else (None, None)
    movements.reverse()
    return movements


def invest_filter(movements: list[dict], account: str = "", investment: str = "", base: str = "") -> dict:
    """
    The investment movements of an investment `account`, of an `investment` and of a
    `base` movement (all of them without any), whatever accounts are their debit and
    credit ones, with the accounts, the investments (of the account picked, if any) and
    the base movements to pick from. An investment not of the account picked is dropped.
    """
    by_account: dict[str, set[str]] = {}
    for m in movements:
        if m["account"]:
            by_account.setdefault(m["account"], set())
            if m["investment"]:
                by_account[m["account"]].add(m["investment"])
    account = account if account in by_account else ""
    names = by_account[account] if account else {m["investment"] for m in movements if m["investment"]}
    investment = investment if investment in names else ""
    bases = sorted({m["base"] for m in movements})
    base = base if base in bases else ""
    return {
        "movements": [
            m for m in movements
            if (not account or m["account"] == account) and (not investment or m["investment"] == investment)
            and (not base or m["base"] == base)
        ],
        "invest_bases": bases,
        "invest_base": base,
        "invest_accounts": sorted(by_account),
        "invest_names": sorted(names),
        "invest_account": account,
        "investment": investment,
    }


def _regular_sides(snapshot: Snapshot, fields: dict, keep: Collection[str]) -> dict:
    """These account fields (see account_fields) without the built-in accounts to pick from, but those to `keep`."""
    fields = dict(fields)
    for side in ("debit", "credit"):
        names = [n for n in fields[f"{side}_options"] if n in keep or not snapshot.accounts[n].built_in]
        fields |= {f"{side}_options": names, f"{side}_groups": by_group(snapshot, names)}
    return fields


def invest_fields(
    snapshot: Snapshot, base_movement: str = "", move_type: str = "", keep: Collection[str] = (),
) -> dict:
    """
    The investment base movements to pick from for a movement type (without one,
    that of the base movement, else a loss: see default_move_type), but the
    conversions, and the fields of the selected one (the first one by default): its
    accounts, whether it names an investment ("required" with an INVESTMENT side,
    else "optional"), has a quantity ("required" or None) and can add its
    broker `fees`, plus the known investments and the currencies to pick from. The built-in
    accounts aren't there to pick, but those to `keep`: the ones a movement edited already has,
    e.g. Fi, which those in another currency go through.
    """
    bases = {
        n: b for n, b in snapshot.invest_base_movements().items()
        if n not in snapshot.conversion_base_names and n not in GENERATED
    }
    by_type = {t: [n for n in bases if bases[n].move_type.value == t] for t in bases_by_type(bases)}
    if move_type not in by_type:
        move_type = bases[base_movement].move_type.value if base_movement in bases else default_move_type(by_type)
    if base_movement not in by_type[move_type]:
        base_movement = next(iter(by_type[move_type]), "")
    base = bases.get(base_movement)
    side = base is not None and INVESTMENT in {base.debit_special, base.credit_special}
    return {
        "move_types": list(by_type),
        "move_type": move_type,
        "bases": by_type[move_type],
        "base_movement": base_movement,
        "fields": _regular_sides(snapshot, account_fields(snapshot, base_movement), keep),
        "investment": None if base_movement in INTEREST else "required" if side else "optional",
        "quantity": "required" if base_movement in QUANTITY_REQUIRED else None,
        "sells": base_movement == INVESTMENT_SOLD,  # its quantity can be all that is held (see holdings_left)
        "repays": base_movement == CAPITAL_REPAYMENT,  # a percentage of the original capital
        "fees": base_movement in FEE_BASES and BROKER_FEES in bases,
        # Those of the investments YAML and those only in the ledger, by account
        "investments_by_account": {
            a.name: sorted(a.investments) for a in snapshot.investment_accounts() if a.investments
        },
        "currencies": list(snapshot.currencies),
        "account_currencies": {
            a.name: a.currency.name for a in snapshot.free_accounts() if not isinstance(a, InvestmentAccount)
        },
    }


def holdings_left(snapshot: Snapshot) -> dict[str, dict[str, dict]]:
    """
    What the "All" buttons of the movement form fill in, by investment account and
    investment: the `quantity` held, and the percentage `left` to be repaid of its original capital.
    """
    return {
        a.name: {n: {"quantity": round(h["total_quantity"], 6), "left": capital_left(h)} for n, h in a.investments.items()}
        for a in snapshot.investment_accounts()
    }


def own_holding(snapshot: Snapshot, index: int) -> dict:
    """
    What a row of the investments CSV takes from what holdings_left has of its investment, so
    that editing it can take all of it again: the `quantity` out and the percentage `left` repaid.
    """
    row = snapshot.investments.iloc[index]
    debit = isinstance(snapshot.accounts[row["acc_debit"]], InvestmentAccount)
    units = float(str(row[QUANTITY_COLUMN]).replace(",", "") or 0)
    return {
        "account": row["acc_debit"] if debit else row["acc_credit"], "investment": row[INVESTMENT_COLUMN].strip(),
        "quantity": -units if debit else units,
        "left": float(str(row.get(REPAID_COLUMN, "")).replace(",", "") or 0),
    }


REPAID_TYPES = {InvestmentType.PUBLIC_BOND, InvestmentType.PRIVATE_BOND}  # those with capital that is repaid


def repaid_rows(snapshot: Snapshot, entered: dict[tuple[str, str], str] | None = None) -> list[dict]:
    """
    The bonds held of the investments YAML, and its other investments with capital repaid, each
    with the percentage of its original capital repaid `before` its first movement (what is
    `entered` for it, by account and name, if any), `since` then, and `left`.
    """
    rows = []
    for a in snapshot.investment_accounts():
        initial = snapshot.accounts[a.name].investments
        for name, h in sorted(a.investments.items()):
            if name not in initial:
                continue
            before = initial[name].get(REPAID_COLUMN, 0.0)
            if not h.get(REPAID_COLUMN) and (h["investment"].type not in REPAID_TYPES or is_closed(h)):
                continue
            rows.append({
                "account": a.name, "name": name, "quantity": h["total_quantity"],
                "before": (entered or {}).get((a.name, name), _quantity_text(before) if before else ""),
                "since": round(h.get(REPAID_COLUMN, 0.0) - before, 6), "left": capital_left(h),
            })
    return rows


def price_rows(snapshot: Snapshot, entered: dict[tuple[str, str], str] | None = None) -> list[dict]:
    """
    The investments held, of the investments YAML and those only in the ledger, each with
    its price (amount over quantity, also unrounded as last_price) and the new price `entered` for it, by account and name.
    """
    return [
        {
            "account": a.name,
            "name": name,
            "type": INVESTMENT_TYPE_LABELS.get(h["investment"].type, NO_TYPE),
            "quantity": h["total_quantity"],
            "price": _quantity_text(round(h["total_amount"] / h["total_quantity"], 4)) if h["total_quantity"] else None,
            # Unrounded, for the change of a new price over it (see base.html)
            "last_price": h["total_amount"] / h["total_quantity"] if h["total_quantity"] else None,
            "value": (entered or {}).get((a.name, name), ""),
        }
        for a in snapshot.investment_accounts()
        for name, h in sorted(a.investments.items())
        if not is_closed(h)
    ]


def new_investment_fields(snapshot: Snapshot) -> dict:
    """The investment accounts and investment types to pick from for a new investment."""
    return {
        "accounts": [a.name for a in snapshot.accounts.values() if isinstance(a, InvestmentAccount)],
        "types": INVESTMENT_TYPE_LABELS,
    }
