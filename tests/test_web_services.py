"""Tests for the Services tab."""

import datetime as dt
import html
import re
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from helpers import DEBT_YAML, HTMX, SERVICES_HEADER, card_labels, with_built_in

from pledger.enums import CreditorKind
from pledger.web.app import create_app
from pledger.web.store import (
    LedgerDataError,
    LedgerStore,
    row_fingerprint,
)


class TestServices:
    """The monthly values of the services of the debt accounts, a column each, owed to them week by week."""

    @pytest.fixture
    def settings(self, settings, tmp_path, monkeypatch):
        monkeypatch.setattr("pledger.web.store.common.today", lambda: dt.date(2026, 2, 15))
        creditors = tmp_path / "creditors.yaml"
        creditors.write_text(
            "people:\n  Dad: 0\nservices:\n"
            "  Rent:\n    amount: 0\n    base_movement: Food\n"
            "  Expenses:\n    base_movement: Food\n"
            "  Gas:\n    amount: 5\n    base_movement: Food\n"
            "  Water: 0\n",
            encoding="utf-8",
        )
        services = tmp_path / "services.csv"
        services.write_text(SERVICES_HEADER + "2025-12;100;;\n2026-01;100;30;50\n2026-02;;30;\n", encoding="utf-8")
        return replace(settings, creditors_path=creditors, services_path=services)

    @pytest.fixture
    def client(self, settings):
        return TestClient(create_app(settings))

    @staticmethod
    def owed(settings):
        snapshot = LedgerStore(settings).load()
        return [(r.id, r.move_date, r.base_movement, r.acc_debit, r.acc_credit, r.amount, r.comment)
                for r in snapshot.service_rows.itertuples()]

    def test_services_are_owed_up_to_today(self, settings):
        assert self.owed(settings) == [
            # Week 1 of 2026-01 starts on 2025-12-29, before the ledger, like 2025-12
            ("S-Rent-2026-01-2", "2026-01-05", "Food", "Eq", "SeD", "20.00", "Rent: week 2/5 of 2026-01"),
            ("S-Rent-2026-01-3", "2026-01-12", "Food", "Eq", "SeD", "20.00", "Rent: week 3/5 of 2026-01"),
            ("S-Rent-2026-01-4", "2026-01-19", "Food", "Eq", "SeD", "20.00", "Rent: week 4/5 of 2026-01"),
            ("S-Rent-2026-01-5", "2026-01-26", "Food", "Eq", "SeD", "20.00", "Rent: week 5/5 of 2026-01"),
            ("S-Expenses-2026-01-2", "2026-01-05", "Food", "Eq", "SeD", "6.00", "Expenses: week 2/5 of 2026-01"),
            ("S-Expenses-2026-01-3", "2026-01-12", "Food", "Eq", "SeD", "6.00", "Expenses: week 3/5 of 2026-01"),
            ("S-Expenses-2026-01-4", "2026-01-19", "Food", "Eq", "SeD", "6.00", "Expenses: week 4/5 of 2026-01"),
            ("S-Expenses-2026-01-5", "2026-01-26", "Food", "Eq", "SeD", "6.00", "Expenses: week 5/5 of 2026-01"),
            ("S-Gas-2026-01-2", "2026-01-05", "Food", "Eq", "SeD", "10.00", "Gas: week 2/5 of 2026-01"),
            ("S-Gas-2026-01-3", "2026-01-12", "Food", "Eq", "SeD", "10.00", "Gas: week 3/5 of 2026-01"),
            ("S-Gas-2026-01-4", "2026-01-19", "Food", "Eq", "SeD", "10.00", "Gas: week 4/5 of 2026-01"),
            ("S-Gas-2026-01-5", "2026-01-26", "Food", "Eq", "SeD", "10.00", "Gas: week 5/5 of 2026-01"),
            # Up to the Monday of today's week, the third of 2026-02; empty values are none
            ("S-Expenses-2026-02-1", "2026-02-02", "Food", "Eq", "SeD", "7.50", "Expenses: week 1/4 of 2026-02"),
            ("S-Expenses-2026-02-2", "2026-02-09", "Food", "Eq", "SeD", "7.50", "Expenses: week 2/4 of 2026-02"),
        ]
        sed, sel = LedgerStore(settings).load().debt_accounts(kind=CreditorKind.SERVICE)[::-1]
        creditors = sed.creditors  # the services, owed in SeD (none charges in advance)
        assert sel.creditors == {} and "Rent" not in LedgerStore(settings).load().accounts["De"].creditors
        assert creditors["Rent"].amount == 80 and creditors["Expenses"].amount == 24 + 15
        assert creditors["Gas"].amount == 5 + 40

    def test_the_month_of_a_week_is_that_of_its_thursday(self, settings, monkeypatch):
        monkeypatch.setattr("pledger.web.store.common.today", lambda: dt.date(2026, 6, 30))
        # Monday 2026-04-27 has its Thursday in April, and Monday 2026-05-25 in May
        settings.services_path.write_text(SERVICES_HEADER + "2026-05;10;;\n")
        assert [(r[0], r[1], r[5]) for r in self.owed(settings)] == [
            ("S-Rent-2026-05-1", "2026-05-04", "2.50"), ("S-Rent-2026-05-2", "2026-05-11", "2.50"),
            ("S-Rent-2026-05-3", "2026-05-18", "2.50"), ("S-Rent-2026-05-4", "2026-05-25", "2.50"),
        ]

    def test_weeks_split_the_cents(self, settings, monkeypatch):
        monkeypatch.setattr("pledger.web.store.common.today", lambda: dt.date(2026, 3, 31))
        settings.services_path.write_text(SERVICES_HEADER + "2026-02;10.01;;\n")
        assert [r[5] for r in self.owed(settings)] == ["2.51", "2.50", "2.50", "2.50"]

    def test_not_in_the_previous_month(self, settings):
        path = settings.accounts_path
        path.write_text("previous_month: 2025-12\n" + path.read_text().replace("    initial_date: 2025-12-31\n", ""))
        assert [r[0] for r in self.owed(settings)][:2] == ["S-Rent-2026-01-1", "S-Rent-2026-01-2"]

    @pytest.mark.parametrize(
        ("old", "new", "message"),
        [
            ("month;Rent;", "month;Water;", "columns ['Water'] aren't services of the debt accounts with a base movement"),
            ("2026-02;;30;\n", "2026-02;;30;\n2026-01;1;;\n", "more than one row of 2026-01"),
            ("2026-02;;30;", "2026-2;;30;", "Invalid month of the services CSV"),
            ("2026-02;;30;", "2026-02;;-30;", "value of Expenses in 2026-02 of the services CSV cannot be negative"),
        ],
    )
    def test_invalid_csv(self, settings, old, new, message):
        text = settings.services_path.read_text()
        settings.services_path.write_text(text.replace(old, new, 1))
        with pytest.raises(LedgerDataError, match=re.escape(message)):
            LedgerStore(settings).load()

    @pytest.mark.parametrize(
        ("old", "new", "message"),
        [
            ("    amount: 5\n    base_movement: Food\n", "    base_movement: Salary\n", "must be a loss, not built-in, that may credit its debt account, SeD: not 'Salary' (Gas)"),
            ("    amount: 5\n    base_movement: Food\n", "    base_movement: Card fee\n", "not 'Card fee'"),
            ("    amount: 5\n    base_movement: Food\n", "    base_movement: Nope\n", "not 'Nope'"),
            ("    amount: 5\n    base_movement: Food\n", "    base_movement: 3\n", "'Gas' base_movement must be a name: 3"),
            ("    amount: 5\n", "    amount: 5\n    day: 31\n", "'Gas' has unknown keys ['day']"),
            ("    amount: 5\n", "    amount: 5\n    columns: {Gas: Food}\n", "'Gas' has unknown keys ['columns']"),
            ("  Water: 0\n", "  Water: 0\npeople:\n  Dad:\n    amount: 0\n    base_movement: Food\n", "'Dad' has unknown keys ['base_movement']"),
        ],
    )
    def test_invalid_services(self, settings, old, new, message):
        text = settings.creditors_path.read_text()
        if "people" in new:
            text = text.replace("people:\n  Dad: 0\n", "")
        settings.creditors_path.write_text(text.replace(old, new, 1))
        with pytest.raises(LedgerDataError, match=re.escape(message)):
            LedgerStore(settings).load()

    def test_set_values(self, settings):
        store = LedgerStore(settings)
        store.set_service_value("2026-02", "Rent", "80")  # the others of its row kept
        store.set_service_value("2026-01", " Expenses ", "")  # cleared
        store.set_service_value("2025-11", "Gas", "1,000")  # a new month, before the others
        store.save_service_month("2026-03", {"Gas": "7", "Rent": ""})  # a new month, after them
        assert settings.services_path.read_text() == (
            SERVICES_HEADER + "2025-11;;;1,000.00\n2025-12;100;;\n2026-01;100.00;;50.00\n2026-02;80.00;30.00;\n"
            "2026-03;;;7.00\n"
        )
        store.save_service_month("2026-01", {"Gas": "5"})  # the whole month, replaced
        assert "\n2026-01;;;5.00\n" in settings.services_path.read_text()
        assert [r[5] for r in self.owed(settings) if r[0].startswith("S-Rent-2026-02")] == ["20.00", "20.00"]
        for args, error in [
            (("2026-02", "Water", "1"), "'Water' is not a service with a base movement"),
            (("2026-02", "Rent", "x"), "Invalid value of Rent"),
            (("2026-02", "Rent", "-1"), "cannot be negative"),
            (("2026-2", "Rent", "1"), "Invalid month"),
        ]:
            with pytest.raises(ValueError, match=re.escape(error)):
                store.set_service_value(*args)

    def test_a_new_column_and_csv(self, settings):
        settings.services_path.unlink()
        settings.creditors_path.write_text(settings.creditors_path.read_text().replace("  Water: 0\n", "  Water:\n    base_movement: Food\n"))
        store = LedgerStore(settings)
        store.set_service_value("2026-01", "Rent", "1")
        store.set_service_value("2026-01", "Water", "2")  # its column is added
        assert settings.services_path.read_text() == "month;Rent;Water\n2026-01;1.00;2.00\n"

    def test_the_ones_charging_in_advance_are_owed_in_sel(self, settings):
        path = settings.creditors_path
        path.write_text(path.read_text().replace("    amount: 0\n    base_movement: Food\n", "    amount: 0\n    expected: debtor\n    base_movement: Food\n", 1))
        owed = self.owed(settings)
        assert {r[4] for r in owed if r[0].startswith("S-Rent")} == {"SeL"}
        assert {r[4] for r in owed if not r[0].startswith("S-Rent")} == {"SeD"}
        accounts = LedgerStore(settings).load().accounts
        sed = accounts["SeD"]
        debts = {a.name: a for a in LedgerStore(settings).load().debt_accounts()}
        assert "Rent" not in sed.creditors and debts["SeL"].creditors["Rent"].amount == 80
        assert "Rent" not in accounts["Lo"].creditors  # never in the loan accounts of the people
        r = TestClient(create_app(settings)).get("/services")
        table = r.text.split('data-sortable="services"')[1].split("</table>")[0]
        assert "<strong>Rent</strong></td>\n        <td>SeL</td>" in table and "<strong>Gas</strong></td>\n        <td>SeD</td>" in table
        # Its base movement must be able to credit SeL
        base = settings.base_movements_path
        base.write_text(base.read_text().replace("        Food:\n          description: Groceries\n", "        Food:\n          description: Groceries\n          credit: SeD\n"))
        with pytest.raises(LedgerDataError, match=re.escape("that may credit its debt account, SeL: not 'Food' (Rent)")):
            LedgerStore(settings).load()

    def test_services_tab(self, settings, client):
        r = client.get("/services")
        assert r.status_code == 200 and 'href="/services" aria-current="page"' in r.text
        assert card_labels(r.text) == ["This month's value", "Owed this month", "We owe them"]
        cards = r.text.split('<div class="cards">')[1].split("</div>\n  </div>")[0]
        assert "$30.00" in cards and "$15.00" in cards and "$164.00" in cards  # 80 + 39 + 45
        table = r.text.split('data-sortable="services"')[1].split("</table>")[0]
        assert "<td>Food</td>" in table and "None: add its <code>base_movement</code>" in table  # Water
        values = r.text.split('data-sortable="service-values"')[1].split("</table>")[0]
        assert "<th class=\"num\">Expenses</th>" in values and "2026-02" in values
        form = r.text.split('id="service-form"')[1].split("</form>")[0]
        # The month after the last one, a field per service, and filled in from the last month
        assert "<h2>New month</h2>" in form and 'value="2026-03"' in form
        assert 'name="service:Expenses"' in form and "Water" not in form
        assert "Fill in from 2026-02" in form and '"service:Expenses": "30.00"' in html.unescape(form)
        assert 'hx-get="/services/form?month=2026-02" hx-target="#service-form"' in values  # its ✎
        moves = client.get("/services", params={"service": "Rent"}, headers=HTMX).text
        assert "<html" not in moves and "<h2>Movements <small>4, all time</small></h2>" in moves
        assert 'id="movement-S-Rent-2026-01-5"' in moves and 'data-sort="80.0">$80.00</td>' in moves  # owed after it
        index = client.get("/ledger", params={"month": ""}).text
        assert 'href="/services#movement-S-Rent-2026-01-2" title="Generated from the monthly value of the service' in index

    def test_form_and_api(self, settings, client):
        r = client.get("/services/form", params={"month": "2026-01"})
        assert "<h2>Edit 2026-01</h2>" in r.text and "Save 2026-01" in r.text and "Fill in from" not in r.text
        # Cancel gets a new month form back
        assert '<button type="button" class="secondary" hx-get="/services/form" hx-target="#service-form" hx-swap="outerHTML">Cancel</button>' in r.text
        assert "<h2>New month</h2>" in client.get("/services/form").text
        assert "Cancel</button>" not in client.get("/services/form").text
        assert 'name="service:Rent" inputmode="decimal" value="100.00"' in r.text
        assert 'name="service:Expenses" inputmode="decimal" value=""' not in r.text  # 30.00
        r = client.post("/services/months", data={"month": "2026-03", "service:Rent": "120", "service:Gas": ""})
        assert "Saved 2026-03" in r.text and r.headers["HX-Trigger"] == "services-changed"
        assert "<h2>Edit 2026-03</h2>" in r.text  # now there
        assert settings.services_path.read_text().endswith("2026-03;120.00;;\n")
        r = client.post("/services/months", data={"month": "2026-03", "service:Rent": "x"})
        assert 'class="msg error"' in r.text and "Invalid value of Rent" in r.text and 'value="x"' in r.text  # kept
        assert client.put("/api/services", json={"month": "2026-03", "service": "Gas", "amount": 4}).status_code == 200
        assert client.put("/api/services", json={"month": "2026-03", "service": "Nope"}).status_code == 422
        data = client.get("/api/services").json()
        assert data["columns"] == ["Rent", "Expenses", "Gas"]
        assert [(v["month"], v["cells"]) for v in data["values"]][:2] == [
            ("2026-03", [120.0, None, 4.0]), ("2026-02", [None, 30.0, None]),
        ]

    def test_payment_form(self, settings, client):
        assert "needs the base movement <em>Debt - Paid</em>" in client.get("/services/payment-form").text
        with_built_in(settings.base_movements_path, transfers=DEBT_YAML)
        r = client.get("/services")
        assert r.text.index('id="service-payment-form"') < r.text.index('id="service-form"')  # above New month
        form = r.text.split('id="service-payment-form"')[1].split("</form>")[0]
        assert "<h2>New service payment</h2>" in form and 'value="2026-02"' in form  # this month
        assert "(credit of Debt - Paid, to SeD)" in form and "<option >Ca</option>" in form
        assert "<option >Lo</option>" not in form  # no debt accounts
        # A known value fills in the amount, and can't be replaced
        r = client.get("/services/payment-form", params={"service": "Expenses", "month": "2026-02"})
        assert 'name="amount" inputmode="decimal" data-number value="30.00"' in r.text
        assert re.search(r'name="set_value" value="true" disabled', r.text)
        assert '<label class="check" aria-disabled="true"' in r.text and "(only for an estimated or empty value)" in r.text
        # Not known: no amount, and it can be made the value
        r = client.get("/services/payment-form", params={"service": "Rent", "month": "2026-02"})
        assert 'name="amount" inputmode="decimal" data-number value=""' in r.text and "has no value in 2026-02" in r.text
        assert 'name="set_value" value="true" >' in r.text and "aria-disabled" not in r.text

    def test_pay_a_known_value(self, settings, client):
        with_built_in(settings.base_movements_path, transfers=DEBT_YAML)
        before = settings.services_path.read_text()
        r = client.post("/services/payments", data={
            "service": "Expenses", "month": "2026-02", "move_date": "2026-02-10", "acc_credit": "Ca", "amount": "25",
        })
        assert "Added Debt - Paid (Expenses): $25.00 for 2026-02" in r.text and r.headers["HX-Trigger"] == "services-changed"
        assert settings.services_path.read_text() == before  # the value stays: 5.00 left to balance
        snapshot = LedgerStore(settings).load()
        row = snapshot.rows.iloc[-1]
        assert (row.base_movement, row.acc_debit, row.acc_credit, row.amount, row.comment) == (
            "Debt - Paid", "SeD", "Ca", "25.00", "Expenses: payment of 2026-02",
        )
        sed = {a.name: a for a in snapshot.debt_accounts()}["SeD"]
        assert sed.creditors["Expenses"].amount == 39 - 25
        # Listed with the values owed, and deleted from the Services tab
        moves = client.get("/services", params={"service": "Expenses"}, headers=HTMX).text
        index = len(snapshot.rows) - 1
        assert f'hx-post="/debt/movements/{index}/delete"' in moves and "Debt - Paid" in moves
        assert 'title="A movement of a service, added and deleted from the Services tab"' in client.get("/ledger", params={"month": ""}).text
        r = client.post(f"/debt/movements/{index}/delete", data={"fingerprint": row_fingerprint(snapshot.rows.iloc[index])})
        assert r.status_code == 200 and "services-changed" in r.headers["HX-Trigger"]
        assert len(LedgerStore(settings).load().rows) == index
        client.post("/services/payments", data={
            "service": "Expenses", "month": "2026-02", "move_date": "2026-02-10", "acc_credit": "Ca", "amount": "25",
        })
        r = client.post("/services/payments", data={
            "service": "Expenses", "month": "2026-02", "move_date": "2026-02-10", "acc_credit": "Ca", "amount": "25",
            "set_value": "true",
        })
        assert "is already known" in r.text

    def test_pay_an_unknown_value(self, settings, client):
        with_built_in(settings.base_movements_path, transfers=DEBT_YAML)
        settings.services_path.write_text(SERVICES_HEADER + "2025-12;100;;\n2026-01;100;30;50\n2026-02;estimated;30;\n")
        r = client.get("/services/payment-form", params={"service": "Rent", "month": "2026-02"})
        assert "estimated</span> at\n    <span class=\"money\">$103.00</span>" in r.text  # 100 with inflation
        assert 'name="amount" inputmode="decimal" data-number value=""' in r.text
        r = client.post("/services/payments", data={
            "service": "Rent", "month": "2026-02", "move_date": "2026-02-10", "acc_credit": "Ca", "amount": "110",
            "set_value": "true",
        })
        assert "now its value" in r.text
        assert "2026-02;110.00;30.00;" in settings.services_path.read_text()  # no longer estimated

    def test_no_services(self, settings, client):
        settings.creditors_path.write_text("people:\n  Dad: 0\n")
        settings.services_path.write_text("month\n")
        assert "No services yet" in client.get("/services").text


