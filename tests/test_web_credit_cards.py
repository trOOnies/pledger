"""Tests for the Credit Cards tab."""

import datetime as dt
import re
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from helpers import (
    CARD_PAYMENT_YAML,
    CREDIT_CARDS_YAML,
    HTMX,
    card_labels,
    movement_ids,
    rows,
    with_built_in,
)

from pledger.models import CreditCardAccount
from pledger.web.app import create_app
from pledger.web.store import (
    LedgerDataError,
    LedgerStore,
    row_fingerprint,
)
from pledger.web.views import (
    build_credit_cards,
)
from pledger.web.views.credit_cards import card_payment_fields


class TestCreditCards:
    @pytest.fixture
    def settings(self, settings, tmp_path):
        path = tmp_path / "credit_cards.yaml"
        path.write_text(CREDIT_CARDS_YAML, encoding="utf-8")
        with settings.ledger_path.open("a", encoding="utf-8") as f:
            f.write("2026-01-05;Food;Eq;30;Vi;\n2026-02-05;Move;Vi;50;Bk;\n2026-02-06;Food;Eq;20;MM;\n")
        return replace(settings, credit_cards_path=path)

    @pytest.fixture
    def client(self, settings):
        return TestClient(create_app(settings))

    def test_are_liquid_liabilities(self, settings):
        accounts = LedgerStore(settings).load().accounts
        vi = accounts["Vi"]
        assert isinstance(vi, CreditCardAccount) and vi.acc_type.value == "liability" and vi.is_liquid
        assert vi.initial_amount == 100 and list(accounts)[-2:] == ["Vi", "MM"]
        assert LedgerStore(settings).load().ledger().balances()["Vi"] == 80

    @pytest.mark.parametrize(
        ("old", "new", "message"),
        [
            ("  initial_amount: 0\n", "  initial_amount: 0\n  is_liquid: false\n", "always liquid"),
            ("MM:\n", "Ca:\n", "Duplicated account name: 'Ca'"),
            ("  initial_amount: 0\n", "", "'MM' must have an initial_amount"),
        ],
    )
    def test_invalid(self, settings, old, new, message):
        settings.credit_cards_path.write_text(CREDIT_CARDS_YAML.replace(old, new), encoding="utf-8")
        with pytest.raises(LedgerDataError, match=message):
            LedgerStore(settings).load()

    def test_cannot_be_debt_accounts(self, settings, tmp_path):
        creditors = tmp_path / "creditors.yaml"
        creditors.write_text("Vi:\n  people:\n    Dad: 1\n", encoding="utf-8")
        with pytest.raises(LedgerDataError, match=re.escape("The creditors YAML has unknown sections ['Vi']")):
            LedgerStore(replace(settings, creditors_path=creditors)).load()

    @pytest.fixture
    def paying(self, settings):
        """With the built-in card payment base movement, debiting any credit card."""
        path = settings.base_movements_path
        with_built_in(path, transfers=CARD_PAYMENT_YAML)
        return settings

    def test_card_payments_are_added_from_their_tab(self, paying):
        client = TestClient(create_app(paying))
        pay = "Credit card - Payment"
        assert LedgerStore(paying).load().card_payment_base_movements().keys() == {pay, "Credit card - Surplus"}
        with pytest.raises(ValueError, match="'Credit card - Payment' are added from the Credit Cards tab"):
            LedgerStore(paying).add("2026-02-07", pay, "Vi", "Bk", "10")
        assert pay not in client.get("/form/bases", params={"move_type": "transfer"}).text
        r = client.get("/credit-cards", params={"month": ""})
        form = r.text.split('id="card-payment-form"')[1].split("</form>")[0]
        # The base movement is picked (a payment by default), and the debit is any credit card
        assert f'<label class="liability" title="{pay}">\n        <input type="radio" name="base_movement" value="{pay}" checked' in form
        assert '<label class="asset" title="Credit card - Surplus">' in form  # orange and blue buttons
        debit = form.split('name="acc_debit"')[1].split("</select>")[0]
        assert "<option >Vi</option>" in debit and "<option >MM</option>" in debit and "Bk" not in debit
        assert 'hx-trigger="credit-cards-changed from:body"' in r.text
        r = client.post("/credit-cards/payments", data={
            "move_date": "2026-02-07", "base_movement": pay, "acc_debit": "Vi", "acc_credit": "Bk", "amount": "10",
        })
        assert "Paid Vi: $10.00" in r.text and r.headers["HX-Trigger"] == "credit-cards-changed"
        assert rows(paying).iloc[-1][["base_movement", "acc_debit", "acc_credit"]].tolist() == [pay, "Vi", "Bk"]
        r = client.post("/credit-cards/payments", data={
            "move_date": "2026-02-07", "base_movement": pay, "acc_debit": "Bk", "acc_credit": "Ca", "amount": "10",
        })
        assert "must be a credit card account" in r.text
        body = {"move_date": "2026-02-07", "base_movement": pay, "acc_debit": "Vi", "acc_credit": "Bk", "amount": 1}
        assert client.post("/api/credit-cards/payments", json=body).status_code == 201
        assert client.post("/api/movements", json=body).status_code == 422
        # The Ledger tab links to them in the Credit Cards tab
        LedgerStore(paying).freeze_ids()
        assert 'href="/credit-cards?month=2026-02#movement-L-8" title="Added, edited and deleted from the Credit Cards tab"' in client.get("/ledger").text

    def test_edit_and_delete_card_payment(self, paying):
        client = TestClient(create_app(paying))
        pay = "Credit card - Payment"
        LedgerStore(paying).add("2026-02-07", pay, "Vi", "Bk", "10", card_payment=True)
        index = len(rows(paying)) - 1
        page = client.get("/credit-cards", params={"month": ""}).text
        assert page.count('hx-get="/credit-cards/payments/') == 1  # only the card payment
        assert f'hx-post="/credit-cards/payments/{index}/delete"' in page
        fp = row_fingerprint(rows(paying).iloc[index])
        r = client.get(f"/credit-cards/payments/{index}/edit", params={"fingerprint": fp})
        assert "Edit card payment" in r.text and 'value="10.00"' in r.text and "<option selected>Vi</option>" in r.text
        r = client.post(f"/credit-cards/payments/{index}/edit", data={
            "fingerprint": fp, "move_date": "2026-02-07", "base_movement": pay, "acc_debit": "MM",
            "acc_credit": "Bk", "amount": "15",
        })
        assert f"Updated L-{index + 1} payment of MM: $15.00" in r.text and r.headers["HX-Trigger"] == "credit-cards-changed"
        assert rows(paying).iloc[index][["acc_debit", "amount"]].tolist() == ["MM", "15.00"]
        fp = row_fingerprint(rows(paying).iloc[index])
        assert client.post(f"/movements/{index}/delete", data={"fingerprint": fp}).status_code == 422
        r = client.post(f"/credit-cards/payments/{index}/delete", data={"fingerprint": fp})
        assert r.status_code == 200 and r.headers["HX-Trigger"] == "credit-cards-changed"
        assert len(rows(paying)) == index

    def test_card_filter(self, paying, settings):
        data = build_credit_cards(LedgerStore(settings).load(), "", "MM")
        assert data["card"] == "MM" and data["movements"]
        assert all("MM" in (m["debit"], m["credit"]) for m in data["movements"])
        assert len(build_credit_cards(LedgerStore(settings).load(), "", "Nope")["movements"]) > len(data["movements"])
        # Of the whole tab: every part but the closing dates is of that card alone
        assert [a["name"] for a in data["accounts"]] == ["MM"] and data["card_options"] == ["Vi", "MM"]
        assert all(i["card"] == "MM" for i in data["installments"])
        assert [c["name"] for c in data["closing_cards"]] == ["Vi", "MM"]
        every = build_credit_cards(LedgerStore(settings).load(), "", "")
        assert data["owed"] == every["accounts"][1]["balance"] and len(every["accounts"]) == 2
        r = TestClient(create_app(settings)).get("/credit-cards", params={"month": "", "card": "Vi"})
        filters = r.text.split('<form id="filters"')[1].split("</form>")[0]
        assert '<select name="month">' in filters and "<option selected>Vi</option>" in filters
        assert "card-filter" not in r.text and 'hx-include="#filters"' in r.text

    def test_paid_is_only_card_payments(self, paying):
        # The debit of 50 to Vi (Move) isn't a card payment, say a charge given back: not paid
        assert [a["paid"] for a in build_credit_cards(LedgerStore(paying).load())["accounts"]] == [0.0, 0.0]
        LedgerStore(paying).add("2026-02-07", "Credit card - Payment", "Vi", "Bk", "10", card_payment=True)
        data = build_credit_cards(LedgerStore(paying).load())
        assert [a["paid"] for a in data["accounts"]] == [10.0, 0.0] and data["paid"] == 10.0

    def test_card_surplus(self, paying):
        client = TestClient(create_app(paying))
        surplus = "Credit card - Surplus"
        form = client.get("/form/card-payment", params={"base_movement": surplus}).text
        assert f'value="{surplus}" checked' in form
        fields = client.get("/form/accounts", params={"base_movement": surplus}).text  # picking its button
        assert fields == form.split('<div id="card-account-fields">')[1].split("</div>\n  <label>Statement")[0]
        credit = fields.split('name="acc_credit"')[1].split("</select>")[0]
        assert "<option >Vi</option>" in credit and "Bk" not in credit  # any credit card
        r = client.post("/credit-cards/payments", data={
            "move_date": "2026-02-07", "base_movement": surplus, "acc_debit": "Bk", "acc_credit": "Vi", "amount": "10",
        })
        assert "Surplus of Vi: $10.00" in r.text
        assert rows(paying).iloc[-1]["base_movement"] == surplus

    def test_card_payment_statement(self, paying):
        store, pay = LedgerStore(paying), "Credit card - Payment"
        lines = lambda: {ln["statement"]: ln["paid"] for ln in next(
            c for c in build_credit_cards(store.load())["statement_check"] if c["name"] == "Vi"
        )["lines"]}
        # Without one, a payment is of the last statement closed before its date: February's here
        store.add_card_payment("2026-03-02", pay, "Vi", "Bk", "10")
        assert "statement" not in rows(paying).columns
        assert lines()["2026-02"] == 10 and lines()["2026-01"] == 0  # the debit of 50 (Move) isn't a payment
        # Set to January, it counts there, whatever its date
        store.add_card_payment("2026-03-02", pay, "Vi", "Bk", "7", statement="2026-01")
        assert rows(paying)["statement"].tolist()[-2:] == ["", "2026-01"]
        assert lines()["2026-01"] == 7 and lines()["2026-02"] == 10
        with pytest.raises(ValueError, match="must be a month, YYYY-MM"):
            store.add_card_payment("2026-03-02", pay, "Vi", "Bk", "7", statement="2026-13")
        with pytest.raises(ValueError, match="Only a card payment or surplus is of a statement"):
            store.add("2026-03-02", "Food", "Eq", "Bk", "7", statement="2026-01")
        # The form keeps it when editing, shows it in the movements, and changes it
        client = TestClient(create_app(paying))
        n, row = len(store.load().rows) - 1, store.load().rows.iloc[-1]
        form = client.get(f"/credit-cards/payments/{n}/edit", params={"fingerprint": row_fingerprint(row)}).text
        assert 'name="statement" value="2026-01"' in form and "data-touched" in form and "data-card-closings=" in form
        assert '<span class="badge" title="The statement it is of">2026-01</span>' in client.get("/credit-cards").text
        r = client.post(f"/credit-cards/payments/{n}/edit", data={
            "fingerprint": row_fingerprint(row), "move_date": "2026-03-02", "base_movement": pay,
            "acc_debit": "Vi", "acc_credit": "Bk", "amount": "7", "statement": "2026-02",
        })
        assert r.status_code == 200 and rows(paying)["statement"].tolist()[-1] == "2026-02"
        assert lines()["2026-01"] == 0 and lines()["2026-02"] == 17
        # And from the form and the API
        r = client.post("/credit-cards/payments", data={
            "move_date": "2026-03-02", "base_movement": pay, "acc_debit": "Vi", "acc_credit": "Bk", "amount": "1",
            "statement": "2026-02",
        })
        assert "Paid Vi: $1.00, of the statement of 2026-02" in r.text
        r = client.post("/api/credit-cards/payments", json={
            "move_date": "2026-03-02", "base_movement": pay, "acc_debit": "Vi", "acc_credit": "Bk", "amount": 2,
            "statement": "2026-01",
        })
        assert r.status_code == 201 and rows(paying)["statement"].tolist()[-2:] == ["2026-02", "2026-01"]

    def test_other_debits_take_off_assigned(self, paying):
        # A charge given back (here Move, a debit of 50 to Vi on 2026-02-05) isn't paid: it
        # takes off what was assigned to its statement, that of its date, or the one set to it
        store = LedgerStore(paying)
        vi = lambda: next(c for c in build_credit_cards(store.load())["statement_check"] if c["name"] == "Vi")
        lines = lambda: {ln["statement"]: (ln["assigned"], ln["paid"]) for ln in vi()["lines"]}
        statement = store.load().accounts["Vi"].statement_month(dt.date(2026, 2, 5))
        charged = 30 if statement == "2026-01" else 0
        assert lines()[statement] == (charged - 50, 0) and vi()["paid"] == 0

    def test_card_payment_statement_closings(self, paying):
        store = LedgerStore(paying)
        store.set_closing_date("MM", "2026-02", "2026-02-12")
        closings = card_payment_fields(store.load())["card_closings"]
        # From the month before the first one of the ledger to the one after today's
        assert closings["MM"]["2026-02"] == "2026-02-12" and closings["MM"]["2026-03"] == "2026-03-12"
        assert closings["Vi"]["2026-02"] == "2026-02-28" and min(closings["Vi"]) == "2025-11"  # the ledger starts in 2025-12

    def test_credit_cards_tab_without_card_payment_base_movements(self, client):
        assert "The Credit Cards tab needs these base movements" in client.get("/credit-cards").text

    def test_credit_cards_tab(self, client):
        r = client.get("/credit-cards", params={"month": ""})
        assert r.status_code == 200
        assert 'href="/credit-cards" aria-current="page"' in r.text
        assert card_labels(r.text) == ["Charged", "Paid", "Owed"]
        cards = r.text.split('<div class="cards">')[1].split("</div>\n  </div>")[0]
        # Owed 80 + 20; charged 30 + 20, without the initial 100 (the debit of 50 isn't a card payment)
        assert "$100.00" in cards and "$50.00" in cards
        assert '<span class="bar-name">Vi</span>' in r.text
        assert "<strong>Vi</strong></td>\n        <td class=\"muted\">Visa card</td>" in r.text
        # The Accounts tab marks them
        assert ">Credit card</td>" in client.get("/accounts").text

    def test_month_filter(self, client):
        r = client.get("/credit-cards", params={"month": "2026-01"})
        assert '<option value="2026-01" selected>' in r.text and "as of end of 2026-01" in r.text
        cards = r.text.split('<div class="cards">')[1].split("</div>\n  </div>")[0]
        assert "$130.00" in cards and "$30.00" in cards and "$0.00" in cards
        r = client.get("/credit-cards", params={"month": "2026-02"}, headers=HTMX)
        assert "<html" not in r.text and 'data-sort="20.0">$20.00</td>' in r.text

    def test_movements(self, client):
        r = client.get("/credit-cards", params={"month": ""})
        movements = r.text.split('data-sortable="credit-card-movements"')[1].split("</table>")[0]
        assert movement_ids(movements)[-1].startswith("A-")  # the ids of the Ledger tab, even filtered
        assert set(movement_ids(movements)) <= set(movement_ids(client.get("/ledger", params={"initial": True}).text))
        # With the initial ones, but not the ones of other accounts
        assert "<h2>Movements (includes Charges) <small>4, all time</small></h2>" in r.text
        assert movements.count("<tr") == 5 and "Initial (L)" in movements and "Salary" not in movements
        r = client.get("/credit-cards", params={"month": "2026-01"}, headers=HTMX)
        assert "<h2>Movements (includes Charges) <small>2, in 2026-01</small></h2>" in r.text  # with the initial one

    def test_net_owed_chart(self, settings, client):
        cards = build_credit_cards(LedgerStore(settings).load())
        # Nothing in December (the ledger starts with Bk); Vi's initial 100 and 30 more in January;
        # 50 paid off Vi and 20 charged to MM in February
        assert [(p["month"], p["value"], p["change"]) for p in cards["owed_amounts"]] == [
            ("2025-12", 0, 0), ("2026-01", 130, 130), ("2026-02", 100, -30),
        ]
        reals = [p["real"] for p in cards["owed_amounts"]]
        assert reals[0] == 0 and reals[1] == pytest.approx(130)  # at the prices of 2026-01-31
        assert reals[2] is None  # no CPI after 2026-01
        r = client.get("/credit-cards", params={"month": ""})
        panel = r.text.split("<h2>Net owed <small>")[1].split("</section>")[0]
        assert '--line: var(--series-2)' in panel and "Real <span class=\"muted\">(prices of 2026-01-31)" in panel
        assert 'data-sortable="owed"' in panel
        charged = r.text.split("<h2>Charged per month")[1].split("</section>")[0]
        ratio = r.text.split("<h2>Owed over equity")[1].split("</section>")[0]
        assert "--line: var(--series-8)" in charged and "--line: var(--series-liability-nested)" in ratio

    def test_charged_per_month_chart(self, settings, client):
        with settings.ledger_path.open("a", encoding="utf-8") as f:
            f.write("2026-02-07;Food;Eq;5;Vi;\n")
        series = build_credit_cards(LedgerStore(settings).load())["charged_series"]
        # Only the charges (credits): not the initial 100 nor the payment of 50
        assert [(p["month"], p["value"], p["count"]) for p in series] == [
            ("2025-12", 0.0, 0), ("2026-01", 30.0, 1), ("2026-02", 25.0, 2)
        ]
        r = client.get("/credit-cards", params={"month": "2026-01"})
        assert "Charged per month <small>up to 2026-01</small>" in r.text
        chart = r.text.split('class="line-chart columns"')[1].split('<div class="x-axis"')[0]
        assert chart.count('class="column"') == 2 and "height: 100.0%" in chart
        assert '"change_text": "1 charge"' in r.text and 'data-sortable="charged"' in r.text

    def test_owed_over_equity_chart(self, settings, client):
        series = build_credit_cards(LedgerStore(settings).load())["owed_series"]
        # Vi starts at 100 on the first ledger date; equity counts every account
        assert [(p["month"], p["amount"]) for p in series] == [("2025-12", 0.0), ("2026-01", 130.0), ("2026-02", 100.0)]
        last = series[-1]
        assert last["value"] == pytest.approx(100 / last["equity"])
        r = client.get("/credit-cards", params={"month": "2026-01"})
        assert "Owed over equity <small>up to 2026-01, at each month end</small>" in r.text
        assert 'data-sortable="owed-ratio"' in r.text and "2026-02</td>" not in r.text.split("Owed over equity")[1]
        # The Accounts tab still has its own ratio panels
        charts = client.get("/accounts", params={"month": ""}).text
        assert "Debt over equity <small>" in charts and "Net liquidity over equity <small>" in charts

    def test_negative_balance_warning(self, settings, client):
        assert "a negative\n      balance" not in client.get("/credit-cards", params={"month": ""}).text
        with settings.ledger_path.open("a", encoding="utf-8") as f:
            f.write("2026-02-07;Move;MM;25.5;Bk;\n")
        r = client.get("/credit-cards", params={"month": ""})
        alert = r.text.split('class="msg warn alert"')[1].split("</details>")[0]
        assert "1 credit card has a negative" in alert
        assert "<strong>MM</strong>" in alert and "-$5.50" in alert and "Vi" not in alert
        assert "⚠ -$5.50</td>" in r.text
        # Not before it went negative
        assert "a negative\n      balance" not in client.get("/credit-cards", params={"month": "2026-01"}).text

    def test_without_credit_cards(self, settings):
        settings.ledger_path.write_text("".join(settings.ledger_path.read_text().splitlines(True)[:-3]))
        r = TestClient(create_app(replace(settings, credit_cards_path=None))).get("/credit-cards")
        assert "No credit card accounts yet" in r.text


class TestInstallments:
    @pytest.fixture
    def settings(self, settings, tmp_path, monkeypatch):
        monkeypatch.setattr("pledger.web.store.common.today", lambda: dt.date(2026, 2, 15))
        path = tmp_path / "credit_cards.yaml"
        path.write_text(CREDIT_CARDS_YAML, encoding="utf-8")
        with settings.ledger_path.open("a", encoding="utf-8") as f:
            f.write("2026-01-05;Food;Eq;30;Vi;\n2026-02-06;Food;Eq;20;MM;\n")
        return replace(settings, credit_cards_path=path)

    @pytest.fixture
    def store(self, settings):
        return LedgerStore(settings)

    def test_a_charge_to_a_card_can_be_in_installments(self, settings, store):
        store.add_ledger_movement("2026-01-31", "Food", "Eq", "Vi", "100", installments="3")
        header = settings.ledger_path.read_text(encoding="utf-8").splitlines()[0]
        assert "installments" in header.split(";")
        assert rows(settings)["installments"].tolist()[-3:] == ["", "", "3"]
        # The card is charged the whole amount all the same
        assert store.load().ledger().balances()["Vi"] == pytest.approx(230)

    @pytest.mark.parametrize("installments", ["", "1", " 1 "])
    def test_one_installment_is_the_default(self, settings, store, installments):
        store.add_ledger_movement("2026-01-31", "Food", "Eq", "Vi", "100", installments=installments)
        assert "installments" not in rows(settings).columns

    @pytest.mark.parametrize(
        ("credit", "installments", "message"),
        [
            ("Ca", "2", "Only a movement crediting a credit card can be in installments"),
            ("Vi", "0", "whole number from 1 to 120"),
            ("Vi", "1.5", "whole number from 1 to 120"),
            ("Vi", "121", "whole number from 1 to 120"),
        ],
    )
    def test_invalid(self, store, credit, installments, message):
        with pytest.raises(ValueError, match=message):
            store.add_ledger_movement("2026-01-31", "Food", "Eq", credit, "100", installments=installments)

    def test_invalid_in_the_csv(self, settings):
        text = settings.ledger_path.read_text(encoding="utf-8").splitlines()
        text[0] += ";installments"
        text[-1] += ";x"
        settings.ledger_path.write_text("\n".join(text) + "\n", encoding="utf-8")
        with pytest.raises(LedgerDataError, match="installments of the movement of 2026-02-06"):
            LedgerStore(settings).load()

    def test_from_the_form(self, settings, store):
        client = TestClient(create_app(settings))
        form = client.get("/ledger").text.split('id="movement-form"')[1].split("</form>")[0]
        assert """data-credit-cards='["Vi", "MM"]'""" in form
        assert '<label data-installments hidden>' in form and 'name="installments"' in form
        body = {"move_date": "2026-01-31", "move_type": "loss", "base_movement": "Food", "acc_debit": "Eq",
                "acc_credit": "Vi", "amount": "100", "installments": "4"}
        r = client.post("/movements", data=body, headers=HTMX)
        assert "Added Food: $100.00 in 4 installments" in r.text
        assert rows(settings)["installments"].tolist()[-1] == "4"
        # Editing it shows them, and can change them
        index = len(rows(settings)) - 1
        fingerprint = row_fingerprint(rows(settings).iloc[index])
        r = client.get(f"/movements/{index}/edit", params={"fingerprint": fingerprint})
        assert 'value="4" placeholder="1"' in r.text and "<label data-installments >" in r.text
        store.edit(index, fingerprint, "2026-01-31", "Food", "Eq", "Vi", "100", installments="")
        assert rows(settings)["installments"].tolist()[-1] == ""

    def test_the_api(self, settings):
        client = TestClient(create_app(settings))
        body = {"move_date": "2026-01-31", "base_movement": "Food", "acc_debit": "Eq", "acc_credit": "Vi",
                "amount": 100, "installments": 2}
        assert client.post("/api/movements", json=body).status_code == 201
        assert rows(settings)["installments"].tolist()[-1] == "2"
        assert client.post("/api/movements", json={**body, "acc_credit": "Ca"}).status_code == 422

    def test_paid_per_month(self, settings, store):
        store.add_ledger_movement("2026-01-31", "Food", "Eq", "Vi", "100", installments="3")
        data = build_credit_cards(store.load())
        # Without closing dates, a statement a calendar month: 33.33 in January (closed on 01-31), 33.33 in
        # February (not closed on 02-15, like the 20 of MM), and the cents left in March
        assert [(p["month"], round(p["made"], 2), round(p["due"], 2), p["count"]) for p in data["paid_series"]] == [
            ("2025-12", 0.0, 0.0, 0),
            ("2026-01", 63.33, 0.0, 2),
            ("2026-02", 0.0, 53.33, 2),
            ("2026-03", 0.0, 33.34, 1),
        ]
        assert data["paid_due"] == pytest.approx(86.67)
        columns = data["paid_chart"]["columns"]
        assert columns[1]["due_share"] == 0 and columns[2]["due_share"] == 100 and columns[3]["due_share"] == 100
        page = TestClient(create_app(settings)).get("/credit-cards", params={"month": ""}).text
        assert "Paid per month <small>all time, installments included</small>" in page
        assert '<span class="due" style="height: 100.0%"></span>' in page
        # With the month filter, only the charges up to it, with all their installments
        series = build_credit_cards(store.load(), month="2026-01")["paid_series"]
        assert [p["month"] for p in series] == ["2025-12", "2026-01", "2026-02", "2026-03"]
        assert series[2]["made"] == 0.0 and series[2]["due"] == pytest.approx(33.33)

    @pytest.mark.parametrize(("paid", "difference"), [("163.33", 0.0), ("150", 13.33), ("180", -16.67)])
    def test_owed_is_checked_against_the_statements(self, settings, store, paid, difference):
        with_built_in(settings.base_movements_path, transfers=CARD_PAYMENT_YAML)
        store.add_ledger_movement("2026-01-31", "Food", "Eq", "Vi", "100", installments="3")
        store.add_card_payment("2026-02-09", "Credit card - Payment", "Vi", "Bk", paid)
        check = {c["name"]: c for c in build_credit_cards(store.load())["statement_check"]}
        # Vi: the initial 100 and January's 30 + 33.33, paid in February; still to pay, the other installments
        vi = check["Vi"]
        assert vi["due"] == pytest.approx(66.67) and vi["unpaid"] == 0
        assert vi["difference"] == pytest.approx(difference, abs=1e-6) and vi["off"] == bool(difference)
        assert [(ln["statement"], round(ln["assigned"], 2), round(ln["paid"], 2), round(ln["running"], 2)) for ln in vi["lines"]] == [
            ("2026-01", 63.33, float(paid), difference),
            ("Initial", 100.0, 0.0, 100.0),
        ]
        # MM: its February statement hasn't closed, so all of it is still to pay
        assert check["MM"]["due"] == pytest.approx(20) and not check["MM"]["off"]
        # Assigned: the initial 100 and January's 63.33, against what was paid for them
        assert vi["assigned"] == pytest.approx(163.33) and vi["paid"] == pytest.approx(float(paid))
        page = TestClient(create_app(settings)).get("/credit-cards", params={"month": ""}).text
        assert 'id="statement-check"' in page and ("doesn't match what its" in page) == bool(difference)
        assert "Assigned vs paid <small>" in page and ("Paid more than assigned" in page) == (difference < 0)

    def test_unpaid_last_statement_is_still_to_pay(self, settings, store):
        data = build_credit_cards(store.load())
        vi = next(c for c in data["statement_check"] if c["name"] == "Vi")
        # Nothing paid since January closed: its 30 is still to pay, with the initial 100
        assert vi["unpaid"] == pytest.approx(30) and vi["owed"] == pytest.approx(130)
        assert vi["difference"] == pytest.approx(100) and vi["off"]

    def test_installments_split_the_amount(self):
        from pledger.web.views.credit_cards import installments

        assert installments(100, 3) == [33.33, 33.33, 33.34]
        assert installments(10, 1) == [10]


class TestClosingDates:
    @pytest.fixture
    def settings(self, settings, tmp_path):
        path = tmp_path / "credit_cards.yaml"
        path.write_text(CREDIT_CARDS_YAML, encoding="utf-8")
        return replace(settings, credit_cards_path=path)

    @pytest.fixture
    def client(self, settings):
        return TestClient(create_app(settings))

    def card(self, settings, name="Vi") -> CreditCardAccount:
        return LedgerStore(settings).load().accounts[name]

    def test_without_any_set_they_are_the_last_day_of_each_month(self, settings):
        vi = self.card(settings)
        assert vi.closing_dates == {}
        assert [vi.closing_date(m) for m in ("2026-01", "2026-02", "2028-02", "2026-04")] == [
            dt.date(2026, 1, 31), dt.date(2026, 2, 28), dt.date(2028, 2, 29), dt.date(2026, 4, 30),
        ]
        assert not vi.is_closing_set("2026-01")

    def test_the_others_follow_the_last_one_set(self, settings):
        store = LedgerStore(settings)
        store.set_closing_date("Vi", "2026-01", "2026-01-31")
        store.set_closing_date("Vi", "2026-06", "2026-06-24")
        vi = self.card(settings)
        assert vi.closing_dates == {"2026-01": dt.date(2026, 1, 31), "2026-06": dt.date(2026, 6, 24)}
        assert vi.is_closing_set("2026-01") and not vi.is_closing_set("2026-02")
        got = {m: vi.closing_date(m) for m in ("2025-12", "2026-02", "2026-03", "2026-04", "2026-05", "2026-07", "2027-02")}
        assert got == {
            "2025-12": dt.date(2025, 12, 31),  # none set before: the last day
            "2026-02": dt.date(2026, 3, 1),  # no 31st in February: the 1st of March
            "2026-03": dt.date(2026, 3, 31),  # no drift from that 1st
            "2026-04": dt.date(2026, 5, 1),
            "2026-05": dt.date(2026, 5, 31),
            "2026-07": dt.date(2026, 7, 24),
            "2027-02": dt.date(2027, 2, 24),
        }
        # The other card stays on the last days
        assert self.card(settings, "MM").closing_date("2026-02") == dt.date(2026, 2, 28)

    def test_written_to_the_yaml_and_unset(self, settings):
        store = LedgerStore(settings)
        store.set_closing_date("Vi", "2026-03", "2026-03-27")
        store.set_closing_date("Vi", "2026-01", "2026-01-26")
        text = settings.credit_cards_path.read_text()
        assert "  closing_dates:\n    2026-01: 2026-01-26\n    2026-03: 2026-03-27\nMM:" in text
        assert "long_name: Visa (L)" in text
        store.set_closing_date("Vi", "2026-01", "")
        store.set_closing_date("Vi", "2026-03")
        assert settings.credit_cards_path.read_text() == CREDIT_CARDS_YAML

    @pytest.mark.parametrize(
        ("card", "month", "date", "message"),
        [
            ("Ca", "2026-01", "2026-01-26", "Unknown credit card: 'Ca'"),
            ("Vi", "2026-13", "2026-01-26", "Invalid month"),
            ("Vi", "2026-01", "26/01/2026", "Invalid closing date"),
            ("Vi", "2026-01", "2026-03-01", "must be in that month or the next one"),
            ("Vi", "2026-02", "2026-01-31", "must be in that month or the next one"),
            ("Vi", "2026-04", "2026-04-01", "must be after that of 2026-03"),
        ],
    )
    def test_invalid(self, settings, card, month, date, message):
        store = LedgerStore(settings)
        store.set_closing_date("Vi", "2026-03", "2026-04-01")
        before = settings.credit_cards_path.read_text()
        with pytest.raises(ValueError, match=message):
            store.set_closing_date(card, month, date)
        assert settings.credit_cards_path.read_text() == before

    def test_invalid_in_the_yaml(self, settings):
        settings.credit_cards_path.write_text(
            CREDIT_CARDS_YAML.replace("MM:\n", "  closing_dates: [2026-01-26]\nMM:\n"), encoding="utf-8"
        )
        with pytest.raises(LedgerDataError, match="closing_dates must map YYYY-MM months to dates"):
            LedgerStore(settings).load()

    def test_in_the_tab(self, settings, client):
        LedgerStore(settings).set_closing_date("Vi", "2026-01", "2026-01-31")
        r = client.get("/credit-cards", params={"month": "2026-01"})
        assert r.status_code == 200
        section = r.text[r.text.index('id="closing-dates"'):]
        assert "Statement closing dates <small>2026</small>" in section
        # A column per card, a row per month
        assert re.search(r"<thead><tr><th>Month</th><th[^>]*>Vi</th><th[^>]*>MM</th></tr></thead>", section)
        assert section[:section.index("</section>")].count("<td class=\"nowrap\">2026-") == 12
        assert section.count('type="date"') == 24
        assert 'class="closing set"' in section and 'value="2026-01-31"' in section
        assert 'value="2026-03-01"' in section and 'value="2026-03-31"' in section  # Vi, February and March
        assert 'value="2026-02-28"' in section  # MM, February

    def test_set_from_the_tab(self, settings, client):
        r = client.post("/credit-cards/closing-dates", data={"card": "MM", "month": "2025-11", "date": "2025-11-20", "year": "2025"}, headers=HTMX)
        assert r.status_code == 200 and "Set the closing date of 2025-11 of MM: 2025-11-20" in r.text
        assert "Statement closing dates <small>2025</small>" in r.text and 'value="2025-12-20"' in r.text
        assert self.card(settings, "MM").closing_dates == {"2025-11": dt.date(2025, 11, 20)}
        r = client.post("/credit-cards/closing-dates", data={"card": "MM", "month": "2025-12", "date": "2025-11-30"}, headers=HTMX)
        assert 'class="msg error"' in r.text and "must be in that month or the next one" in r.text
        r = client.post("/credit-cards/closing-dates", data={"card": "MM", "month": "2025-11", "date": ""}, headers=HTMX)
        assert "autocompleted again" in r.text and self.card(settings, "MM").closing_dates == {}

    def test_pick_a_year(self, client):
        r = client.get("/credit-cards/closing-dates", params={"year": "1990"}, headers=HTMX)
        this_year = dt.date.today().year
        assert f"Statement closing dates <small>{this_year}</small>" in r.text
        assert f">{this_year + 1}</option>" in r.text

    def test_statement_month(self, settings):
        store = LedgerStore(settings)
        mm = self.card(settings, "MM")
        assert mm.statement_month(dt.date(2026, 1, 1)) == "2026-01"  # without any set, the calendar month
        assert mm.statement_month(dt.date(2026, 1, 31)) == "2026-01"
        store.set_closing_date("Vi", "2026-01", "2026-01-25")
        store.set_closing_date("Vi", "2026-02", "2026-03-01")
        vi = self.card(settings)
        assert vi.statement_month(dt.date(2026, 1, 25)) == "2026-01"  # on the closing day
        assert vi.statement_month(dt.date(2026, 1, 26)) == "2026-02"  # after it
        assert vi.statement_month(dt.date(2026, 3, 1)) == "2026-02"  # February closes on 03-01
        assert vi.statement_month(dt.date(2026, 3, 2)) == "2026-03"  # March: on 04-01
        assert vi.statement_month(dt.date(2025, 12, 31)) == "2025-12"

    def test_the_charts_follow_the_statements(self, settings, monkeypatch):
        monkeypatch.setattr("pledger.web.store.common.today", lambda: dt.date(2026, 3, 1))
        store = LedgerStore(settings)
        store.set_closing_date("Vi", "2026-01", "2026-01-25")
        store.add_ledger_movement("2026-01-28", "Food", "Eq", "Vi", "90", installments="3")
        data = build_credit_cards(store.load())
        charged = {p["month"]: p["value"] for p in data["charged_series"]}
        assert charged["2026-01"] == 0.0 and charged["2026-02"] == 90.0
        # One a statement from February on; February's closes on 02-25, March's on 03-25
        paid = {p["month"]: (p["made"], p["due"]) for p in data["paid_series"]}
        assert paid["2026-02"] == (30.0, 0.0) and paid["2026-03"] == (0.0, 30.0) and paid["2026-04"] == (0.0, 30.0)
        assert data["paid_due"] == pytest.approx(60)
        # The month filter takes the statements up to it
        assert build_credit_cards(store.load(), month="2026-01")["charged_series"][-1] == {
            "month": "2026-01", "value": 0.0, "count": 0
        }
        assert build_credit_cards(store.load(), month="2026-01")["paid_due"] == 0.0
        # Everything else counts it in its own month
        assert build_credit_cards(store.load(), month="2026-01")["charged"] == 90.0

    def test_installments_table(self, settings, monkeypatch):
        monkeypatch.setattr("pledger.web.store.common.today", lambda: dt.date(2026, 3, 1))
        store = LedgerStore(settings)
        store.set_closing_date("Vi", "2026-01", "2026-01-25")
        store.add_ledger_movement("2026-01-28", "Food", "Eq", "Vi", "90", "Dinner", installments="3")
        store.add_ledger_movement("2026-01-10", "Food", "Eq", "MM", "40")
        data = build_credit_cards(store.load())
        got = [(p["card"], p["statement"], p["closes"], p["number"], p["of"], p["amount"], p["made"]) for p in data["installments"]]
        assert got == [
            ("Vi", "2026-04", "2026-04-25", 3, 3, 30.0, False),
            ("Vi", "2026-03", "2026-03-25", 2, 3, 30.0, False),
            ("Vi", "2026-02", "2026-02-25", 1, 3, 30.0, True),
            ("MM", "2026-01", "2026-01-31", 1, 1, 40.0, True),
        ]
        assert data["installments"][0]["comment"] == "Dinner" and data["installments"][0]["date"] == "2026-01-28"
        assert data["installments_made"] == 70.0 and data["installments_due"] == 60.0
        # By statement month, while the movements go by their date
        january = build_credit_cards(store.load(), month="2026-01")
        assert [p["card"] for p in january["installments"]] == ["MM"]
        assert {m["credit"] for m in january["movements"] if m["base"] == "Food"} == {"Vi", "MM"}
        february = build_credit_cards(store.load(), month="2026-02", card="Vi")
        assert [(p["card"], p["number"]) for p in february["installments"]] == [("Vi", 1)]
        assert build_credit_cards(store.load(), month="2026-02", card="MM")["installments"] == []
        # In the tab
        r = TestClient(create_app(settings)).get("/credit-cards", params={"month": "2026-03", "card": "Vi"}, headers=HTMX)
        assert "<h2>Movements (includes Charges) <small>" in r.text
        table = r.text.split("<h2>Installments <small>")[1].split("</table>")[0]
        assert table.startswith("1, of the statement of 2026-03:")
        assert "2/3" in table and "Due" in table and "2026-03-25" in table
