"""Tests for broker fees, investing in other currencies, cards in other currencies and the weeks without interest."""

import datetime as dt
import html
import json
import re
from dataclasses import replace

import pytest
from conftest import other_currency_yaml
from fastapi.testclient import TestClient
from helpers import (
    CARD_PAYMENT_YAML,
    INVEST_TRANSFERS_YAML,
    INVEST_YAML,
    with_built_in,
    with_conversion_bases,
    with_interest_frequency,
)

from pledger.enums import LedgerSide
from pledger.web.app import create_app
from pledger.web.store import LedgerDataError, LedgerStore, row_fingerprint
from pledger.web.views import build_accounts, build_credit_cards, build_investments

BOUGHT, SOLD, PAY, SURPLUS = "Investment - Bought", "Investment - Sold", "Credit card - Payment", "Credit card - Surplus"
DIVIDENDS = "Dividends & Interest"


@pytest.fixture
def settings(revalued, tmp_path, monkeypatch):
    """With a broker, a USD and a EUR account, and a USD card. 1 USD is 1,000 and 1 EUR 1,200."""
    monkeypatch.setattr("pledger.web.store.common.today", lambda: dt.date(2026, 3, 11))
    settings = with_conversion_bases(revalued)
    with_built_in(
        settings.base_movements_path, INVEST_YAML.replace("Dividends: d", f"{DIVIDENDS}: d").replace("after: Gifts", "after: Expo"),
        INVEST_TRANSFERS_YAML + CARD_PAYMENT_YAML,
    )
    path = settings.accounts_path
    path.write_text(path.read_text(encoding="utf-8").replace("liability:\n  Cc:", (
        "  Br:\n    description: Broker\n"
        "  Ud:\n    description: Dollars\n    currency: USD\n    initial_amount: 500\n    initial_date: 2026-01-01\n"
        "  Eu:\n    description: Euros\n    currency: EUR\n    initial_amount: 500\n    initial_date: 2026-01-01\n"
        "liability:\n  Cc:"
    )), encoding="utf-8")
    folder = settings.currencies_path.parent
    (folder / "currencies.csv").write_text("date;USD;EUR\n2026-01-01;1000;1200\n", encoding="utf-8")
    yaml = settings.currencies_path
    yaml.write_text(yaml.read_text(encoding="utf-8") + other_currency_yaml("EUR", "Euro"), encoding="utf-8")
    investments = tmp_path / "investment.yaml"
    investments.write_text("Br:\n  investments:\n    T: stock\n", encoding="utf-8")
    cards = tmp_path / "credit_cards.yaml"
    cards.write_text(
        "Vd:\n  description: Visa\n  currency: USD\n  initial_amount: 100\n  initial_date: 2026-01-01\n", encoding="utf-8"
    )
    return replace(
        settings, investments_path=investments, credit_cards_path=cards,
        investment_movements_path=tmp_path / "investment.csv", conversions_path=tmp_path / "conversion.csv",
        interest_path=tmp_path / "interest.csv",
    )


@pytest.fixture
def store(settings):
    return LedgerStore(settings)


def table(rows, *columns):
    return [tuple(r[c] for c in columns) for r in rows.to_dict("records")]


SIDES = ("base_movement", "acc_debit", "amount", "acc_credit")
CONVERSION = ("base_movement", "acc_debit", "amount_base_currency", "acc_credit", "amount_other_currency")


class TestBrokerFees:
    def test_they_add_a_movement_out_of_the_same_account(self, store):
        store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ca", "1000", investment="T", quantity="10", fees="5")
        store.add_investment_movement("2026-02-03", SOLD, "Ca", "Br", "100", investment="T", quantity="1", fees="2")
        store.add_investment_movement("2026-02-04", DIVIDENDS, "Ca", "Eq", "50", investment="T", fees="1")
        assert table(store.load().investments, *SIDES, "investment") == [
            (BOUGHT, "Br", "1,000.00", "Ca", "T"), ("Broker fees", "Eq", "5.00", "Ca", "T"),
            (SOLD, "Ca", "100.00", "Br", "T"), ("Broker fees", "Eq", "2.00", "Ca", "T"),
            (DIVIDENDS, "Ca", "50.00", "Eq", "T"), ("Broker fees", "Eq", "1.00", "Ca", "T"),
        ]
        assert build_investments(store.load())["held"]["results"]["Broker fees"] == 8

    def test_only_those_base_movements_have_them(self, store):
        with pytest.raises(ValueError, match="can't add broker fees"):
            store.add_investment_movement("2026-02-02", "Broker fees", "Eq", "Ca", "1", investment="T", fees="5")

    def test_the_form_shows_them_and_adds_them(self, settings):
        client = TestClient(create_app(settings))
        assert 'name="fees"' in client.get("/form/invest-fields", params={"base_movement": BOUGHT}).text
        assert 'name="fees"' not in client.get("/form/invest-fields", params={"base_movement": "Broker fees"}).text
        r = client.post("/investments/movements", data={
            "move_date": "2026-02-02", "base_movement": BOUGHT, "acc_debit": "Br", "acc_credit": "Ca", "amount": "100",
            "investment": "T", "quantity": "1", "fees": "5", "currency": "ARS",
        })
        assert f"Added {BOUGHT} of T: $100.00" in r.text
        assert len(LedgerStore(settings).load().investments) == 2


class TestInOtherCurrencies:
    def test_buying_goes_through_fi_with_a_conversion(self, store):
        store.add_investment_movement(
            "2026-02-02", BOUGHT, "Br", "Ud", "100", investment="T", quantity="10", currency="USD", fees="1",
        )
        snapshot = store.load()
        assert table(snapshot.investments, *SIDES) == [
            (BOUGHT, "Br", "100,000.00", "Fi"), ("Broker fees", "Eq", "1,000.00", "Fi"),
        ]
        assert table(snapshot.conversions, *CONVERSION, "linked") == [
            ("Foreign currency - Sold", "Fi", "101,000.00", "Ud", "101.0000", "I-1 I-2"),
        ]
        assert snapshot.other_balances["Ud"] == pytest.approx(399)
        assert snapshot.ledger().balances()["Fi"] == 0

    def test_money_coming_in_is_converted_after_the_fees(self, store):
        store.add_investment_movement("2026-02-02", DIVIDENDS, "Ud", "Eq", "50", investment="T", currency="USD", fees="1")
        snapshot = store.load()
        assert table(snapshot.investments, *SIDES) == [
            (DIVIDENDS, "Fi", "50,000.00", "Eq"), ("Broker fees", "Eq", "1,000.00", "Fi"),
        ]
        assert table(snapshot.conversions, *CONVERSION) == [
            ("Foreign currency - Bought", "Ud", "49,000.00", "Fi", "49.0000"),
        ]
        assert snapshot.other_balances["Ud"] == pytest.approx(549)

    def test_an_amount_in_a_third_currency_is_valued_in_the_account_one(self, store):
        store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ud", "100", investment="T", quantity="10", currency="EUR")
        assert table(store.load().conversions, *CONVERSION) == [
            ("Foreign currency - Sold", "Fi", "120,000.00", "Ud", "120.0000"),
        ]

    def test_an_account_in_the_base_currency_needs_no_conversion(self, store):
        store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ca", "100", investment="T", quantity="10", currency="USD")
        snapshot = store.load()
        assert table(snapshot.investments, *SIDES) == [(BOUGHT, "Br", "100,000.00", "Ca")]
        assert len(snapshot.conversions) == 0

    def test_unknown_currency(self, store):
        with pytest.raises(ValueError, match="Unknown currency"):
            store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ud", "1", investment="T", quantity="1", currency="XXX")

    def test_fees_cant_take_it_all(self, store):
        with pytest.raises(ValueError, match="can't take up"):
            store.add_investment_movement("2026-02-02", DIVIDENDS, "Ud", "Eq", "5", investment="T", currency="USD", fees="5")
        assert len(store.load().investments) == 0

    def test_they_are_deleted_together_from_any_of_them(self, store):
        for delete in (
            lambda s: s.delete_investment(0),
            lambda s: s.delete_investment(1),
            lambda s: s.delete_conversion(0),
        ):
            store.add_investment_movement(
                "2026-02-02", BOUGHT, "Br", "Ud", "100", investment="T", quantity="10", currency="USD", fees="1",
            )
            delete(store)
            assert len(store.load().investments) == len(store.load().conversions) == 0

    def test_a_linked_amount_cant_be_edited(self, store):
        store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ud", "100", investment="T", quantity="10", currency="USD")
        with pytest.raises(ValueError, match="delete the movement"):
            store.edit_investment("investments", 0, None, "2026-02-02", BOUGHT, "Br", "Fi", "5", "", "T", "10")
        store.edit_investment("investments", 0, None, "2026-02-02", BOUGHT, "Br", "Fi", "100,000.00", "note", "T", "10")
        assert store.load().investments.iloc[0]["comment"] == "note"

    def test_the_form_offers_the_currencies(self, settings):
        client = TestClient(create_app(settings))
        page = client.get("/investments").text
        assert '<select name="currency">' in page and "data-account-currencies" in page
        r = client.post("/investments/movements", data={
            "move_date": "2026-02-02", "base_movement": BOUGHT, "acc_debit": "Br", "acc_credit": "Ud", "amount": "100",
            "investment": "T", "quantity": "1", "currency": "USD",
        })
        assert f"Added {BOUGHT} of T: 100.00 USD" in r.text and client.get("/investments").status_code == 200


class TestCardsInOtherCurrencies:
    def test_paying_from_its_currency_needs_one_amount(self, store):
        store.add_card_payment("2026-02-02", PAY, "Vd", "Ud", "40")
        snapshot = store.load()
        assert table(snapshot.rows[-1:], *SIDES, "amount_other_currency") == [(PAY, "Vd", "40,000.00", "Fi", "40.0000")]
        assert table(snapshot.conversions, *CONVERSION) == [("Foreign currency - Sold", "Fi", "40,000.00", "Ud", "40.0000")]
        assert snapshot.other_balances["Vd"] == pytest.approx(60)
        assert snapshot.other_balances["Ud"] == pytest.approx(460)

    def test_paying_in_the_base_currency_says_what_was_paid_in_the_card_one(self, store):
        with pytest.raises(ValueError, match="tell how much debt was paid in USD"):
            store.add_card_payment("2026-02-02", PAY, "Vd", "Ca", "45000")
        store.add_card_payment("2026-02-02", PAY, "Vd", "Ca", "45000", amount_card="40")
        snapshot = store.load()
        assert table(snapshot.rows[-1:], *SIDES, "amount_other_currency") == [(PAY, "Vd", "45,000.00", "Ca", "40.0000")]
        assert len(snapshot.conversions) == 0
        assert snapshot.other_balances["Vd"] == pytest.approx(60)  # exactly, whatever the value of the dollar

    def test_paying_in_a_third_currency_goes_through_fi(self, store):
        with pytest.raises(ValueError, match="tell how much"):
            store.add_card_payment("2026-02-02", PAY, "Vd", "Eu", "30")
        store.add_card_payment("2026-02-02", PAY, "Vd", "Eu", "30", amount_card="35")
        snapshot = store.load()
        assert table(snapshot.conversions, *CONVERSION) == [("Foreign currency - Sold", "Fi", "36,000.00", "Eu", "30.0000")]
        assert snapshot.other_balances["Vd"] == pytest.approx(65)
        assert snapshot.other_balances["Eu"] == pytest.approx(470)

    def test_a_surplus_comes_back(self, store):
        store.add_card_payment("2026-02-02", SURPLUS, "Ud", "Vd", "10")
        snapshot = store.load()
        assert table(snapshot.conversions, *CONVERSION) == [("Foreign currency - Bought", "Ud", "10,000.00", "Fi", "10.0000")]
        assert snapshot.other_balances["Vd"] == pytest.approx(110)

    def test_amounts_of_the_same_currency_must_match(self, store):
        with pytest.raises(ValueError, match="must match"):
            store.add_card_payment("2026-02-02", PAY, "Vd", "Ud", "40", amount_card="41")

    def test_add_alone_cant_skip_the_amount(self, store):
        with pytest.raises(ValueError, match="needs what was paid"):
            store.add("2026-02-02", PAY, "Vd", "Ca", "10", card_payment=True)

    def test_a_ledger_row_cant_have_the_amount_elsewhere(self, settings, store):
        path = settings.ledger_path
        lines = path.read_text(encoding="utf-8").splitlines()
        lines[0] += ";amount_other_currency"
        lines[1] += ";5"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(Exception, match="debt account in another currency and the card payments of a credit card in another currency"):
            store.load()

    def test_deleting_takes_its_conversion(self, store):
        n = len(store.load().rows)
        store.add_card_payment("2026-02-02", PAY, "Vd", "Ud", "40")
        store.delete(n, card_payment=True)
        assert len(store.load().rows) == n and len(store.load().conversions) == 0

    def test_editing(self, store):
        store.add_card_payment("2026-02-02", PAY, "Vd", "Ca", "45000", amount_card="40")
        n = len(store.load().rows) - 1
        with pytest.raises(ValueError, match="tell how much"):
            store.edit_card_payment(n, None, "2026-02-02", PAY, "Vd", "Ca", "45000")
        store.edit_card_payment(n, None, "2026-02-02", PAY, "Vd", "Ca", "46000", amount_card="41")
        assert table(store.load().rows[-1:], "amount", "amount_other_currency") == [("46,000.00", "41.0000")]

    def test_a_linked_amount_cant_be_edited(self, store):
        store.add_card_payment("2026-02-02", PAY, "Vd", "Ud", "40")
        n = len(store.load().rows) - 1
        with pytest.raises(ValueError, match="delete the payment"):
            store.edit_card_payment(n, None, "2026-02-02", PAY, "Vd", "Fi", "1", amount_card="40")
        store.edit_card_payment(n, None, "2026-02-02", PAY, "Vd", "Fi", "40,000.00", amount_card="39")
        assert store.load().other_balances["Vd"] == pytest.approx(61)

    def test_the_tab_shows_the_debt_in_its_currency(self, settings, store):
        store.add_card_payment("2026-02-02", PAY, "Vd", "Ca", "45000", amount_card="40")
        data = build_credit_cards(store.load())
        assert data["has_own"] and data["accounts"][0]["own"] == pytest.approx(60)
        assert build_credit_cards(store.load(), "2026-01")["accounts"][0]["own"] == pytest.approx(100)
        client = TestClient(create_app(settings))
        page = client.get("/credit-cards", params={"month": ""}).text
        assert "60.00 USD" in page and 'name="amount_card"' in page
        # Only shown (by base.html) when the debit and credit accounts are in different currencies
        form = page.split('id="card-payment-form"')[1].split("</form>")[0]
        assert '"editing": false' in form and '"Vd": "USD"' in form and "<div data-card-own hidden>" in form

    def test_the_form_pays_and_edits(self, settings, store):
        client = TestClient(create_app(settings))
        data = {"move_date": "2026-02-02", "base_movement": PAY, "acc_debit": "Vd", "acc_credit": "Ca", "amount": "45,000"}
        assert "tell how much debt" in client.post("/credit-cards/payments", data=data).text
        r = client.post("/credit-cards/payments", data={**data, "amount_card": "40"})
        assert "Paid Vd: 45,000.00 ARS" in r.text
        snapshot = store.load()
        n, row = len(snapshot.rows) - 1, snapshot.rows.iloc[-1]
        form = client.get(f"/credit-cards/payments/{n}/edit", params={"fingerprint": row_fingerprint(row)}).text
        assert 'value="40.0000"' in form and '"editing": true' in form
        r = client.post(f"/credit-cards/payments/{n}/edit", data={**data, "fingerprint": row_fingerprint(row), "amount_card": "41"})
        assert store.load().rows.iloc[-1]["amount_other_currency"] == "41.0000"

    def test_the_api_needs_the_amount(self, settings):
        client = TestClient(create_app(settings))
        body = {"move_date": "2026-02-02", "base_movement": PAY, "acc_debit": "Vd", "acc_credit": "Ca", "amount": 45000}
        assert client.post("/api/credit-cards/payments", json=body).status_code == 422
        assert client.post("/api/credit-cards/payments", json={**body, "amount_card": 40}).status_code == 201

    def test_other_cards_arent_asked(self, settings, store):
        path = settings.credit_cards_path
        path.write_text("Vi:\n  description: Visa\n  initial_amount: 100\n", encoding="utf-8")
        with pytest.raises(ValueError, match="Only a card in another currency"):
            store.add_card_payment("2026-02-02", PAY, "Vi", "Ca", "10", amount_card="1")
        store.add_card_payment("2026-02-02", PAY, "Vi", "Ca", "10")
        assert 'name="amount_card"' not in TestClient(create_app(settings)).get("/credit-cards").text


class TestMissingInterest:
    @pytest.fixture
    def settings(self, settings):
        # In the Invest result type, as the interest on money of the Investments tab
        path = settings.base_movements_path
        path.write_text(path.read_text().replace(
            f"          {DIVIDENDS}: d\n        loss:\n",
            f"          {DIVIDENDS}: d\n          Interest on Money (G): d\n        loss:\n          Interest on Money (L): d\n", 1,
        ))
        with_interest_frequency(settings, Ca="weekly", Ud="weekly")
        return settings

    @staticmethod
    def write(settings, text):
        settings.interest_path.write_text(f"move_date;acc_debit;amount;comment\n{text}", encoding="utf-8")

    def test_past_weeks_without_interest_warn(self, settings):
        # Today is Wednesday 2026-03-11: the week of 03-02 has passed, that of 03-09 hasn't
        self.write(settings, "2026-02-16;Ca;1;\n2026-02-25;Ca;1;\n2026-03-01;Ud;1;\n")
        data = build_investments(LedgerStore(settings).load())
        assert data["missing_interest"] == [
            {"name": "Ca", "frequency": "weekly", "periods": ["2026-03-02"], "currency": "ARS", "dates": ["2026-03-02"]},
            {"name": "Ud", "frequency": "weekly", "periods": ["2026-03-02"], "currency": "USD", "dates": ["2026-03-02"]},
        ]
        page = TestClient(create_app(settings)).get("/investments").text
        assert "2 accounts have past periods without interest" in page
        assert "<strong>Ca</strong> (1 week):" in page
        # Each period fills in the form with its interest, the focus on the amount
        fill = {"move_date": "2026-03-02", "move_type": "gain", "base_movement": "Interest on Money (G)", "acc_debit": "Ud", "currency": "USD"}
        assert f"hx-vals='{json.dumps(fill, sort_keys=True)}'" in page
        assert 'data-scroll-to="invest-form" data-focus-field="amount"' in page and ">2026-03-02</a>" in page

    def test_the_form_comes_filled_in(self, settings):
        form = TestClient(create_app(settings)).get("/form/invest-movement", params={
            "move_date": "2026-03-02", "move_type": "gain", "base_movement": "Interest on Money (G)",
            "acc_debit": "Ud", "currency": "USD",
        }).text
        assert 'name="move_date" value="2026-03-02"' in form
        assert re.search(r'name="move_type" value="gain"[^>]*checked', form)
        assert "<option selected>Interest on Money (G)</option>" in form
        debit = form.split('name="acc_debit"')[1].split("</select>")[0]
        assert "<option selected>Ud</option>" in debit
        currency = form.split('name="currency"')[1].split("</select>")[0]
        assert "<option selected>USD</option>" in currency

    def test_a_monthly_account_warns_about_past_months(self, settings):
        # Today is 2026-03-11: February has ended, March hasn't
        path = settings.accounts_path
        path.write_text(
            path.read_text(encoding="utf-8").replace("interest_frequency: weekly", "interest_frequency: monthly", 1),
            encoding="utf-8",
        )
        self.write(settings, "2025-12-29;Ca;1;\n2026-01-05;Ca;1;\n")
        data = build_investments(LedgerStore(settings).load())
        assert data["missing_interest"] == [
            {"name": "Ca", "frequency": "monthly", "periods": ["2026-02"], "currency": "ARS", "dates": ["2026-02-28"]},
        ]
        page = TestClient(create_app(settings)).get("/investments").text
        assert "<strong>Ca</strong> (1 month):" in page and ">2026-02</a>" in page and '"move_date": "2026-02-28"' in page
        self.write(settings, "2026-01-05;Ca;1;\n2026-02-23;Ca;1;\n")  # once a month is enough
        assert build_investments(LedgerStore(settings).load())["missing_interest"] == []

    def test_an_unknown_interest_frequency_is_rejected(self, settings):
        path = settings.accounts_path
        path.write_text(
            path.read_text(encoding="utf-8").replace("interest_frequency: weekly", "interest_frequency: daily", 1),
            encoding="utf-8",
        )
        with pytest.raises(LedgerDataError, match="unknown interest_frequency"):
            LedgerStore(settings).load()

    def test_only_accounts_with_an_interest_frequency_are_listed(self, settings):
        self.write(settings, "2026-03-02;Ca;1;\n")
        accounts = build_investments(LedgerStore(settings).load())["interest_accounts"]
        assert [(a["name"], a["frequency"], a["count"]) for a in accounts] == [("Ca", "weekly", 1), ("Ud", "weekly", 0)]

    def test_the_weeks_before_the_first_one_and_the_current_one_dont(self, settings):
        self.write(settings, "2026-03-02;Ca;1;\n")
        assert build_investments(LedgerStore(settings).load())["missing_interest"] == []
        assert "without interest" not in TestClient(create_app(settings)).get("/investments").text


class TestAccountsByType:
    @staticmethod
    def groups(text, side):
        select = text.split(f'name="{side}"')[1].split("</select>")[0]
        return [g.split('"')[0] for g in select.split('<optgroup label="')[1:]]

    @staticmethod
    def options(text, side, group):
        select = text.split(f'name="{side}"')[1].split("</select>")[0]
        found = select.split(f'<optgroup label="{html.escape(group)}">')[1].split("</optgroup>")[0]
        return re.findall(r"<option [^>]*>([^<]+)</option>", found)

    def test_debit_and_credit_are_grouped_by_type_then_sorted(self, settings):
        client = TestClient(create_app(settings))
        text = client.get("/form/accounts", params={"base_movement": "Move"}).text
        for side in ("acc_debit", "acc_credit"):
            groups = self.groups(text, side)
            # By currency (the base one first), then in the order of ACCOUNT_GROUPS: assets, then liabilities
            assert groups == sorted(groups, key=lambda g: [
                "🏦 General assets", "📈 Investment accounts", "🧾 General liabilities", "🤝 Debts &amp; loans", "💳 Credit cards",
                "💱 Foreign currency assets (USD)", "🤝 Debts &amp; loans (USD)", "💳 Credit cards (USD)",
                "💱 Foreign currency assets (EUR)", "🤝 Debts &amp; loans (EUR)",
            ].index(g))
            assert "💱 Foreign currency assets (USD)" in groups and "💳 Credit cards (USD)" in groups
            for group in groups:
                names = self.options(text, side, html.unescape(group))
                assert names and names == sorted(names, key=str.casefold)
        assert "Ud" in self.options(text, "acc_debit", "💱 Foreign currency assets (USD)")

    def test_a_single_group_is_named_too(self, settings):
        text = TestClient(create_app(settings)).get(f"/form/accounts?base_movement={SURPLUS}").text
        assert self.groups(text, "acc_credit") == ["💳 Credit cards (USD)"]  # only Vd

    def test_the_selected_one_stays(self, settings):
        client = TestClient(create_app(settings))
        data = {"move_date": "2026-02-02", "base_movement": "Move", "acc_debit": "Ud", "acc_credit": "Ca", "amount": "-1"}
        select = client.post("/movements", data=data).text.split('name="acc_debit"')[1].split("</select>")[0]
        assert "<option selected>Ud</option>" in select


class TestFeesField:
    def test_it_comes_after_the_amount_and_the_currency(self, settings):
        form = TestClient(create_app(settings)).post("/investments/movements", data={
            "move_date": "2026-02-02", "base_movement": BOUGHT, "move_type": "transfer", "amount": "-1", "fees": "5",
        }).text
        assert form.index('name="amount"') < form.index('name="currency"') < form.index('name="fees"')
        assert 'name="fees" inputmode="decimal" value="5"' in form

    def test_the_base_movement_updates_it_out_of_band(self, settings):
        client = TestClient(create_app(settings))
        for url in (f"/form/invest-fields?base_movement={BOUGHT}", "/form/invest-bases?move_type=transfer"):
            assert 'id="invest-fees" class="stack" hx-swap-oob="true"' in client.get(url).text
        text = client.get("/form/invest-fields", params={"base_movement": "Broker fees"}).text
        assert 'hx-swap-oob="true"></div>' in text and 'name="fees"' not in text


class TestLedgerInOtherCurrencies:
    def test_a_loss_is_in_the_currency_of_its_account(self, store):
        n = len(store.load().rows)
        store.add_ledger_movement("2026-02-02", "Food", "Eq", "Ud", "10", "Lunch")
        snapshot = store.load()
        assert table(snapshot.rows[n:], *SIDES, "comment") == [("Food", "Eq", "10,000.00", "Fi", "Lunch")]
        assert table(snapshot.conversions, *CONVERSION, "comment") == [
            ("Foreign currency - Sold", "Fi", "10,000.00", "Ud", "10.0000", "Lunch"),
        ]
        assert snapshot.other_balances["Ud"] == pytest.approx(490)
        assert snapshot.ledger().balances()["Fi"] == 0

    def test_a_gain_is_too(self, store):
        n = len(store.load().rows)
        store.add_ledger_movement("2026-02-02", "Gift", "Eu", "Eq", "10")
        snapshot = store.load()
        assert table(snapshot.rows[n:], *SIDES) == [("Gift", "Fi", "12,000.00", "Eq")]
        assert table(snapshot.conversions, *CONVERSION) == [("Foreign currency - Bought", "Eu", "12,000.00", "Fi", "10.0000")]
        assert snapshot.other_balances["Eu"] == pytest.approx(510)

    def test_a_charge_to_a_card_in_another_currency(self, store):
        store.add_ledger_movement("2026-02-02", "Food", "Eq", "Vd", "12.34")
        snapshot = store.load()
        assert table(snapshot.conversions, *CONVERSION) == [("Foreign currency - Sold", "Fi", "12,340.00", "Vd", "12.3400")]
        assert snapshot.other_balances["Vd"] == pytest.approx(112.34)

    def test_the_base_currency_and_transfers_stay_as_they_are(self, store):
        n = len(store.load().rows)
        store.add_ledger_movement("2026-02-02", "Food", "Eq", "Ca", "10")
        store.add_ledger_movement("2026-02-02", "Move", "Ud", "Ca", "1000")
        assert table(store.load().rows[n:], *SIDES) == [("Food", "Eq", "10.00", "Ca"), ("Move", "Ud", "1,000.00", "Ca")]
        assert len(store.load().conversions) == 0

    def test_a_fixed_account_cant_go_through_fi(self, store):
        n = len(store.load().rows)
        store.add_ledger_movement("2026-02-02", "Salary", "Bk", "Eq", "2")
        snapshot = store.load()
        assert table(snapshot.rows[n:], *SIDES) == [("Salary", "Bk", "2,000.00", "Eq")]
        assert len(snapshot.conversions) == 0

    def test_a_movement_that_doesnt_hold_adds_nothing(self, store):
        n = len(store.load().rows)
        with pytest.raises(ValueError, match="cannot be negative"):
            store.add_ledger_movement("2026-02-02", "Food", "Eq", "Ud", "-1")
        with pytest.raises(ValueError, match="Unknown base movement"):
            store.add_ledger_movement("2026-02-02", "Nope", "Eq", "Ud", "1")
        assert len(store.load().rows) == n and len(store.load().conversions) == 0

    def test_they_are_deleted_together(self, store):
        n = len(store.load().rows)
        store.add_ledger_movement("2026-02-02", "Food", "Eq", "Ud", "10")
        store.delete(n)
        assert len(store.load().rows) == n and len(store.load().conversions) == 0
        store.add_ledger_movement("2026-02-02", "Food", "Eq", "Ud", "10")
        store.delete_conversion(0)
        assert len(store.load().rows) == n and len(store.load().conversions) == 0

    def test_editing_keeps_its_date_and_amount(self, store):
        n = len(store.load().rows)
        store.add_ledger_movement("2026-02-02", "Food", "Eq", "Ud", "10")
        for date, amount in (("2026-02-03", "10,000.00"), ("2026-02-02", "5")):
            with pytest.raises(ValueError, match="delete the movement"):
                store.edit(n, None, date, "Food", "Eq", "Fi", amount)
        store.edit(n, None, "2026-02-02", "Food", "Eq", "Fi", "10,000.00", "Dinner")
        assert store.load().rows.iloc[n]["comment"] == "Dinner"

    def test_the_form_and_the_api(self, settings, store):
        client = TestClient(create_app(settings))
        data = {"move_date": "2026-02-02", "move_type": "loss", "base_movement": "Food", "acc_debit": "Eq", "acc_credit": "Ud", "amount": "10"}
        assert "</a> Food: 10.00 USD" in client.post("/movements", data=data).text
        assert client.post("/api/movements", json={k: v for k, v in data.items() if k != "move_type"}).status_code == 201
        assert len(store.load().conversions) == 2
        page = client.get("/ledger").text
        assert "data-foreign-accounts" in page and "data-amount-prefix" in page
        # The label, note and decimals of the amount follow its currency (see base.html)
        assert "data-amount-in hidden" in page and "data-amount-currency" in page and "data-foreign-note hidden" in page
        assert "The Ledger gets it in ARS" in page

    def test_copying_gives_the_account_and_the_amount_back(self, settings, store):
        n = len(store.load().rows)
        store.freeze_ids()
        store.add_ledger_movement("2026-02-02", "Food", "Eq", "Ud", "10.50")
        row = store.load().rows.iloc[n]
        form = TestClient(create_app(settings)).get(f"/movements/{n}/copy", params={"fingerprint": row_fingerprint(row)}).text
        assert 'value="10.5000"' in form and "<option selected>Ud</option>" in form.split('name="acc_credit"')[1]

    def test_copying_a_direct_row_gives_its_currency(self, settings, store):
        with settings.ledger_path.open("a", encoding="utf-8") as f:
            f.write("2026-02-02;Food;Eq;5000;Ud;\n")
        n = len(store.load().rows) - 1
        row = store.load().rows.iloc[n]
        form = TestClient(create_app(settings)).get(f"/movements/{n}/copy", params={"fingerprint": row_fingerprint(row)}).text
        assert 'name="amount" inputmode="decimal" data-number value="5.00"' in form


class TestBalanceInItsCurrency:
    def test_accounts_in_other_currencies_have_it(self, settings, store):
        store.add_ledger_movement("2026-02-02", "Food", "Eq", "Ud", "10")
        data = build_accounts(store.load())
        assets = {a["name"]: a["own"] for a in data["accounts_by_type"]["asset"]}
        assert assets["Ud"] == pytest.approx(490) and assets["Eu"] == pytest.approx(500)
        assert assets["Ca"] is None and assets["Br"] is None  # the investment ones follow the base currency
        assert data["has_own"]["asset"] and data["has_own"]["liability"] and not data["has_own"]["equity"]
        assert {a["name"]: a["own"] for a in data["accounts_by_type"]["liability"]}["Vd"] == pytest.approx(100)

    def test_as_of_the_month_picked(self, store):
        store.add_ledger_movement("2026-02-02", "Food", "Eq", "Ud", "10")
        assets = {a["name"]: a["own"] for a in build_accounts(store.load(), "2026-01")["accounts_by_type"]["asset"]}
        assert assets["Ud"] == pytest.approx(500)

    def test_the_tab_shows_it(self, settings):
        table_html = TestClient(create_app(settings)).get("/accounts", params={"month": ""}).text
        table = lambda key: table_html.split(f'data-sortable="balances-{key}"')[1].split("</table>")[0]
        assert "Balance in its currency" in table("foreign_assets") and ">500.00</td>" in table("foreign_assets")
        # Only the tables with an account in another currency have the column
        assert "Balance in its currency" not in table("assets") and "Balance in its currency" not in table("equity")


class TestBalanceAccounts:
    """An investment account limited to Ud, among the regular accounts."""

    @pytest.fixture
    def settings(self, settings):
        settings.investments_path.write_text(
            "Br:\n  balance_accounts:\n  - Ud\n  investments:\n    T: stock\n", encoding="utf-8"
        )
        return settings

    def test_only_its_accounts_and_the_built_in_ones(self, store):
        store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ud", "10", investment="T", quantity="1")
        accounts = store.load().accounts
        assert accounts["Br"].interacts_with(accounts["Fi"]) and accounts["Br"].interacts_with(accounts["Eq"])
        with pytest.raises(ValueError, match=r"Br cannot move money with Ca, only with Ud \(2026-02-04\)"):
            store.add_investment_movement("2026-02-04", BOUGHT, "Br", "Ca", "10", investment="T", quantity="1")

    def test_a_movement_of_another_currency_counts_the_account_picked(self, store):
        with pytest.raises(ValueError, match="Br cannot move money with Eu"):
            store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Eu", "10", investment="T", quantity="1", currency="EUR")
        assert not store.load().conversions.shape[0]
        store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ud", "10", investment="T", quantity="1", currency="USD")
        assert store.load().investments["acc_credit"].tolist() == ["Fi"]

    def test_editing_is_limited_too(self, store):
        store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ud", "10", investment="T", quantity="1")
        row = store.load().investments.iloc[0]
        with pytest.raises(ValueError, match="Br cannot move money with Ca"):
            store.edit_investment(
                "investments", 0, row_fingerprint(row), "2026-02-02", BOUGHT, "Br", "Ca", "10", "", "T", "1",
            )

    def test_stored_movements_are_checked_when_loading(self, store, settings):
        settings.investment_movements_path.write_text(
            "move_date;base_movement;acc_debit;amount;acc_credit;quantity;investment;comment\n"
            f"2026-02-02;{BOUGHT};Br;10;Ca;1;T;\n",
            encoding="utf-8",
        )
        with pytest.raises(LedgerDataError, match="Br cannot move money with Ca"):
            store.load()

    def test_no_regular_account_at_all(self, store, settings):
        settings.investments_path.write_text("Br:\n  balance_accounts: []\n  investments:\n    T: stock\n", encoding="utf-8")
        with pytest.raises(ValueError, match="only with no regular accounts"):
            store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ud", "10", investment="T", quantity="1")

    def test_a_new_investment_keeps_the_balance_accounts(self, store, settings):
        store.add_investment("Br", "SPY", "etf")
        assert settings.investments_path.read_text(encoding="utf-8") == (
            "Br:\n  balance_accounts:\n  - Ud\n  investments:\n    T: stock\n    SPY: etf\n"
        )
        assert store.load().accounts["Br"].balance_accounts == ("Ud",)

    def edit(self, settings, **fields):
        data = {"name": "Br", "description": "Broker", **fields}
        return TestClient(create_app(settings)).post("/accounts/edit", data=data).text

    def test_the_account_form_shows_them(self, settings):
        client = TestClient(create_app(settings))
        form = client.get("/accounts/edit", params={"name": "Br"}).text
        assert 'name="limit_accounts" value="true" checked' in form
        ticks = dict(re.findall(r'name="balance_accounts" value="(\w+)" (checked)?', form))
        assert ticks["Ud"] == "checked" and ticks["Ca"] == "" and "Vd" in ticks
        assert not {"Br", "Fi", "Eq", "De"} & ticks.keys()  # never left out
        assert "limit_accounts" not in client.get("/accounts/edit", params={"name": "Ca"}).text

    def test_set_in_the_account_form(self, store, settings):
        path = settings.investments_path
        path.write_text(
            "# Mine\nBr:\n  # The broker\n  balance_accounts:\n  - Ud\n  investments:\n    T:\n      type: stock  # AT&T\n"
            "      quantity: 0.00\n", encoding="utf-8",
        )
        before = path.read_text(encoding="utf-8")
        assert "Updated account Br" in self.edit(settings, limit_accounts="true", balance_accounts=["Ca", "Ud"])
        # The rest of the file stays, and so does the order of the ones it had
        assert path.read_text(encoding="utf-8") == before.replace("  - Ud\n", "  - Ud\n  - Ca\n")
        self.edit(settings, limit_accounts="true")
        assert path.read_text(encoding="utf-8") == before.replace("balance_accounts:\n  - Ud\n", "balance_accounts: []\n")
        self.edit(settings, limit_accounts="false", balance_accounts=["Ca"])
        assert path.read_text(encoding="utf-8") == before.replace("  balance_accounts:\n  - Ud\n", "")
        assert store.load().accounts["Br"].balance_accounts is None
        self.edit(settings, limit_accounts="true", balance_accounts=["Ud"])
        assert store.load().accounts["Br"].balance_accounts == ("Ud",)
        self.edit(settings)  # without the fields, they stay
        assert store.load().accounts["Br"].balance_accounts == ("Ud",)

    @pytest.mark.parametrize("text", ["Br:\n", "Br: {}\n", "Br:\n  balance_accounts:\n    - Ca\n    - Eu\n", "Br:\n  balance_accounts: [Ca,\n    Eu]\n"])
    def test_set_in_other_layouts(self, store, settings, text):
        settings.investments_path.write_text(text, encoding="utf-8")
        answer = self.edit(settings, limit_accounts="true", balance_accounts=["Ud"])
        if "[" in text:  # over many lines: left as it is
            assert "edit the file by hand" in answer and settings.investments_path.read_text(encoding="utf-8") == text
        else:
            assert store.load().accounts["Br"].balance_accounts == ("Ud",)

    def test_an_account_with_movements_cannot_be_left_out(self, store, settings):
        store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ud", "10", investment="T", quantity="1")
        before = settings.accounts_path.read_bytes(), settings.investments_path.read_bytes()
        r = self.edit(settings, description="Other", limit_accounts="true", balance_accounts=["Ca"])
        assert "Br cannot move money with Ud, only with Ca (2026-02-02)" in r
        assert re.search(r'value="Ca" checked', r)  # what was picked is kept
        assert (settings.accounts_path.read_bytes(), settings.investments_path.read_bytes()) == before

    def test_only_regular_accounts_and_only_of_an_investment_account(self, store, settings):
        assert "unknown account: &#39;Nope&#39;" in self.edit(settings, limit_accounts="true", balance_accounts=["Nope"])
        with pytest.raises(ValueError, match="Only an investment account can have balance_accounts, not 'Ca'"):
            store.edit_account("Ca", "Cash", "0", limit_accounts=True)

    def test_the_forms_know_the_accounts_left_out(self, store, settings):
        blocked = store.load().blocked_accounts()
        assert "Ca" in blocked["Br"] and "Ud" not in blocked["Br"] and "Fi" not in blocked["Br"]
        assert blocked["Ca"] == ["Br"] and "Ud" not in blocked
        r = TestClient(create_app(settings)).get("/form/invest-fields", params={"base_movement": BOUGHT})
        assert "data-blocked-accounts=" in r.text

    def test_the_investment_goes_before_the_accounts(self, settings):
        for base in (BOUGHT, DIVIDENDS):
            r = TestClient(create_app(settings)).get("/form/invest-fields", params={"base_movement": base}).text
            assert r.index('name="investment_account"') < r.index('name="investment"') < r.index('name="acc_debit"')

    def test_the_investment_form_leaves_out_the_built_in_accounts(self, store, settings):
        client = TestClient(create_app(settings))

        def options(url, name, **params):
            select = client.get(url, params=params).text.split(f'<select name="{name}"')[1].split("</select>")[0]
            return {name: picked for picked, name in re.findall(r"<option (selected)?>(\w+)</option>", select)}

        for base, side in ((BOUGHT, "acc_credit"), (DIVIDENDS, "acc_debit")):
            found = options("/form/invest-fields", side, base_movement=base)
            assert "Ud" in found and not {"Fi", "De", "Lo", "DeD"} & found.keys()
        # A movement in another currency goes through Fi: editing it keeps it, also for another base movement
        store.add_investment_movement("2026-02-02", BOUGHT, "Br", "Ud", "10", investment="T", quantity="1", currency="USD")
        found = options("/investments/movements/0/edit", "acc_credit", fingerprint=row_fingerprint(store.load().investments.iloc[0]))
        assert found["Fi"] == "selected" and "De" not in found
        assert "Fi" in options("/form/invest-fields", "acc_debit", base_movement=DIVIDENDS, acc_credit="Fi")
        assert "Fi" in options("/form/invest-bases", "acc_credit", move_type="transfer", acc_debit="Fi")

    def test_the_accounts_of_a_side_fixed_to_it_are_left_out(self, store):
        snapshot = store.load()
        base = snapshot.base_movements[BOUGHT]
        fixed = replace(base, acc_debit=snapshot.accounts["Br"], debit_special=None)
        names = [a.name for a in snapshot.side_accounts(fixed, LedgerSide.CREDIT)]
        assert "Ud" in names and "Fi" in names and "Ca" not in names


REPAYMENT = "Capital repayments"


class TestCapitalRepayments:
    """10 units of the bond B of Br, bought for 1,000."""

    @pytest.fixture
    def settings(self, settings):
        settings.investments_path.write_text("Br:\n  investments:\n    T: stock\n    B: private_bond  # Mine\n", encoding="utf-8")
        LedgerStore(settings).add_investment_movement("2026-02-02", BOUGHT, "Br", "Ca", "1000", investment="B", quantity="10")
        return settings

    @pytest.fixture
    def client(self, settings):
        return TestClient(create_app(settings))

    def repay(self, store, repaid, amount="100", date="2026-02-09", debit="Ca", **fields):
        return store.add_investment_movement(date, REPAYMENT, debit, "Br", amount, investment="B", repaid=repaid, **fields)

    def held(self, store):
        return next(a for a in store.load().investment_accounts() if a.name == "Br").investments["B"]

    def test_a_partial_one_lowers_the_amount_not_the_quantity(self, store):
        assert self.repay(store, "25") is False
        held = self.held(store)
        assert (held["total_amount"], held["total_quantity"], held["repaid"]) == (900, 10, 25)
        assert store.load().investments["repaid"].tolist() == ["", "25.00"]
        assert not len(store.load().capital_rows)  # no result: the price is just lower
        assert next(h for h in build_investments(store.load())["holdings"] if h["name"] == "B")["capital_left"] == 75

    @pytest.mark.parametrize("repaid, error", [
        ("", "must have the percentage"), ("0", "over 0 and up to 100"), ("101", "over 0 and up to 100"), ("80", "Only 75%"),
    ])
    def test_refused_and_nothing_written(self, store, settings, repaid, error):
        self.repay(store, "25")
        before = settings.investment_movements_path.read_bytes()
        with pytest.raises(ValueError, match=error):
            self.repay(store, repaid)
        assert settings.investment_movements_path.read_bytes() == before

    def test_neither_a_quantity_nor_a_percentage_of_others(self, store):
        with pytest.raises(ValueError, match="cannot have a quantity"):
            self.repay(store, "25", quantity="1")
        with pytest.raises(ValueError, match="don't repay a percentage"):
            store.add_investment_movement("2026-02-09", SOLD, "Ca", "Br", "10", investment="B", quantity="1", repaid="5")
        with pytest.raises(ValueError, match="No T is held in Br"):
            store.add_investment_movement("2026-02-09", REPAYMENT, "Ca", "Br", "10", investment="T", repaid="5")

    @pytest.mark.parametrize("amount, base, result", [("700", "Capital losses", 200), ("950", "Capital gains", 50)])
    def test_all_the_capital_left_closes_it(self, store, settings, amount, base, result):
        self.repay(store, "33.333333")
        assert self.repay(store, "66.666667", amount, "2026-02-16") is True
        held = self.held(store)
        assert held["total_quantity"] == 0 and abs(held["total_amount"]) < 0.005
        snapshot = store.load()
        repayment, sale = snapshot.investments.iloc[-2], snapshot.investments.iloc[-1]
        assert (sale["base_movement"], sale["amount"], sale["quantity"], sale["acc_debit"]) == (SOLD, "0.00", "10.00", "Ca")
        assert sale["linked"] == repayment["id"] and not repayment["linked"]
        assert [(r["base_movement"], float(r["amount"]), r["move_date"]) for _, r in snapshot.capital_rows.iterrows()] == [
            (base, result, "2026-02-16"),
        ]
        assert [c["name"] for c in build_investments(snapshot)["closed"]] == ["B", "T"]
        # Either one deletes both
        store.delete_investment(len(snapshot.investments) - 1)
        assert len(store.load().investments) == 2 and not len(store.load().capital_rows)
        assert self.held(store)["total_quantity"] == 10

    def test_in_another_currency_its_conversion_goes_with_them(self, store):
        assert self.repay(store, "100", "1", debit="Ud", currency="USD") is True
        snapshot = store.load()
        assert snapshot.investments["acc_debit"].tolist()[1:] == ["Fi", "Fi"]
        assert snapshot.conversions["linked"].tolist() == [" ".join(snapshot.investments["id"].tolist()[1:])]
        assert abs(snapshot.ledger().balances()["Fi"]) < 0.005
        store.delete_investment(1)
        assert len(store.load().investments) == 1 and not len(store.load().conversions)

    def test_it_is_the_last_movement(self, store, settings):
        store.add_investment_movement("2026-02-16", SOLD, "Ca", "Br", "10", investment="B", quantity="1")
        before = settings.investment_movements_path.read_bytes()
        with pytest.raises(ValueError, match=r"B has movements after 2026-02-09 \(on 2026-02-16\)"):
            self.repay(store, "100")
        assert settings.investment_movements_path.read_bytes() == before

    def edit(self, store, index, base, debit, amount, repaid="", quantity="", comment=""):
        row = store.load().investments.iloc[index]
        store.edit_investment(
            "investments", index, row_fingerprint(row), row["move_date"], base, debit, "Br", amount, comment, "B", quantity, repaid,
        )

    def test_editing(self, store, settings):
        store.add_investment_movement("2026-02-09", SOLD, "Ca", "Br", "100", investment="B", quantity="1")
        before = settings.investment_movements_path.read_bytes()
        with pytest.raises(ValueError, match="repays all the capital left of B: delete the movement and add it again"):
            self.edit(store, 1, REPAYMENT, "Ca", "100", "100")
        assert settings.investment_movements_path.read_bytes() == before
        self.edit(store, 1, REPAYMENT, "Ca", "100", "40")  # e.g. one that was added as something else
        assert (self.held(store)["repaid"], self.held(store)["total_quantity"]) == (40, 10)
        self.edit(store, 1, SOLD, "Ca", "100", quantity="1")
        assert "repaid" not in self.held(store)
        self.repay(store, "100", date="2026-02-16")
        with pytest.raises(ValueError, match="only their comments can be edited"):
            self.edit(store, 2, REPAYMENT, "Ca", "100", "50")
        with pytest.raises(ValueError, match="only their comments can be edited"):
            self.edit(store, 2, REPAYMENT, "Ca", "90", "100")
        self.edit(store, 2, REPAYMENT, "Ca", "100", "100", comment="The end")
        assert store.load().investments.iloc[2]["comment"] == "The end"

    def test_stored_ones_are_checked(self, store, settings):
        self.repay(store, "60")
        path = settings.investment_movements_path
        line = path.read_text(encoding="utf-8").splitlines()[-1]
        path.write_text(path.read_text(encoding="utf-8") + line.replace("I-2", "I-3") + "\n", encoding="utf-8")
        with pytest.raises(LedgerDataError, match="repayments of B of Br add up to 120% of its original capital"):
            store.load()

    def test_the_capital_repaid_before(self, store, settings, client):
        path = settings.investments_path
        page = client.get("/investments").text
        assert "Capital already repaid" in page and 'in Br already repaid"' in page
        data = {"account": ["Br"], "investment": ["B"], "repaid": ["37.5"]}
        r = client.post("/investments/repaid", data=data)
        assert "Saved the capital already repaid of 1 investment" in r.text and r.headers["HX-Trigger"] == "repaid-changed"
        assert path.read_text(encoding="utf-8") == (
            "Br:\n  investments:\n    T: stock\n    B:  # Mine\n      type: private_bond\n      repaid: 37.5\n"
        )
        with pytest.raises(ValueError, match="Only 62.5%"):
            self.repay(store, "70")
        self.repay(store, "50")
        before = path.read_bytes()
        assert "That leaves no capital of B" in client.post("/investments/repaid", data={**data, "repaid": ["50"]}).text
        assert "add up to 110%" in client.post("/investments/repaid", data={**data, "repaid": ["60"]}).text
        assert "must be under 100" in client.post("/investments/repaid", data={**data, "repaid": ["100"]}).text
        assert "nothing to save" in client.post("/investments/repaid", data=data).text
        assert path.read_bytes() == before
        client.post("/investments/repaid", data={**data, "repaid": [""]})
        assert path.read_text(encoding="utf-8").endswith("    B:  # Mine\n      type: private_bond\n")

    def test_the_form(self, store, client):
        sold = client.get("/form/invest-fields", params={"base_movement": SOLD}).text
        assert 'data-all="quantity"' in sold and 'name="repaid"' not in sold
        assert "data-all" not in client.get("/form/invest-fields", params={"base_movement": BOUGHT}).text
        form = client.get("/form/invest-fields", params={"base_movement": REPAYMENT}).text
        assert 'data-all="repaid"' in form and "data-repays-all hidden" in form and 'name="quantity"' not in form
        self.repay(store, "40")
        holdings = html.unescape(re.search(r"data-holdings='([^']*)'", client.get("/investments/movements").text)[1])
        assert json.loads(holdings)["Br"]["B"] == {"quantity": 10, "left": 60}
        edit = client.get("/investments/movements/1/edit", params={"fingerprint": row_fingerprint(store.load().investments.iloc[1])}).text
        assert 'name="repaid" inputmode="decimal" value="40.00"' in edit
        assert json.loads(re.search(r"data-own-holding='([^']*)'", edit)[1]) == {"account": "Br", "investment": "B", "quantity": 0, "left": 40}
        r = client.post("/investments/movements", data={
            "move_date": "2026-02-16", "base_movement": REPAYMENT, "acc_debit": "Ca", "acc_credit": "Br", "amount": "500",
            "investment": "B", "repaid": "60",
        })
        assert "All its capital is repaid: its price is now $0.00, and its whole quantity was sold at it" in r.text

    def test_the_api(self, store, client):
        body = {"move_date": "2026-02-09", "base_movement": REPAYMENT, "acc_debit": "Ca", "acc_credit": "Br", "amount": 5, "investment": "B"}
        assert client.post("/api/investments/movements", json=body).status_code == 422
        assert client.post("/api/investments/movements", json={**body, "repaid": 5}).status_code == 201
        assert client.get("/api/investments/movements").json()[0]["repaid"] == "5.00"
