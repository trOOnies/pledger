"""Tests for the reserved word `estimated` of the CSVs of values, and filling them in on startup."""

import datetime as dt
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from pledger.web.app import create_app
from pledger.web.store import (
    LedgerDataError,
    LedgerStore,
    service_cells,
    service_months,
)
from pledger.web.views import build_currencies, currency_weeks, missing_weeks


class Base:
    """Pesos and dollars, on 2026-03-11, with services of De."""

    today = dt.date(2026, 3, 11)

    @pytest.fixture
    def settings(self, settings, tmp_path, monkeypatch):
        monkeypatch.setattr("pledger.web.store.common.today", lambda: self.today)
        creditors = tmp_path / "creditors.yaml"
        creditors.write_text(
            "services:\n  Rent:\n    base_movement: Food\n  Gas:\n    base_movement: Food\n",
            encoding="utf-8",
        )
        services = tmp_path / "services.csv"
        services.write_text("month;Rent;Gas\n", encoding="utf-8")
        return replace(settings, creditors_path=creditors, services_path=services)

    @staticmethod
    def write(settings, inflation=None, values=None, services=None):
        folder = settings.currencies_path.parent
        if inflation is not None:
            (folder / "base_currency.csv").write_text(f"month;monthly_inflation\n{inflation}", encoding="utf-8")
        if values is not None:
            (folder / "currencies.csv").write_text(f"date;USD\n{values}", encoding="utf-8")
        if services is not None:
            settings.services_path.write_text(f"month;Rent;Gas\n{services}", encoding="utf-8")


class TestEstimates(Base):
    INFLATION = "2026-01;10.00%\n2026-02;estimated\n2026-03;estimated\n"

    def test_inflation_is_the_last_known_one(self, settings):
        self.write(settings, self.INFLATION)
        base = LedgerStore(settings).load().base_currency
        assert list(base.monthly_inflation) == pytest.approx([0.10, 0.10, 0.10])
        assert [str(m) for m in base.estimated] == ["2026-02", "2026-03"]

    def test_inflation_needs_a_known_one_before(self, settings):
        self.write(settings, "2026-01;estimated\n2026-02;1%\n")
        with pytest.raises(LedgerDataError, match="no known inflation before"):
            LedgerStore(settings).load()

    def test_services_grow_by_the_inflation_of_each_month(self, settings):
        self.write(settings, self.INFLATION, services="2026-01;100.00;50.00\n2026-02;estimated;\n2026-03;estimated;estimated\n")
        snapshot = LedgerStore(settings).load()
        assert dict(service_months(snapshot)) == {
            "2026-01": {"Rent": 100.0, "Gas": 50.0},
            "2026-02": {"Rent": 110.0},
            # Gas has no value in 2026-02: its last known one is two months of inflation old
            "2026-03": {"Rent": 121.0, "Gas": 60.5},
        }

    def test_a_month_after_the_inflation_takes_its_last_one(self, settings):
        self.write(settings, "2026-01;10.00%\n", services="2026-01;100.00;\n2026-02;estimated;\n")
        assert dict(service_months(LedgerStore(settings).load()))["2026-02"] == {"Rent": 110.0}

    def test_a_service_needs_a_known_value_before(self, settings):
        self.write(settings, self.INFLATION, services="2026-01;estimated;\n")
        with pytest.raises(LedgerDataError, match="Rent estimated in 2026-01, with no known value before it"):
            LedgerStore(settings).load()

    def test_estimated_services_are_owed(self, settings):
        self.write(settings, self.INFLATION, services="2026-01;100.00;\n2026-02;estimated;\n")
        rows = LedgerStore(settings).load().service_rows
        assert sum(float(a) for a in rows[rows.id.str.contains("2026-02")].amount) == pytest.approx(110.0)

    def test_currencies_take_the_last_known_value(self, revalued, settings):
        # Unchanged, not grown by the inflation: no Foreign currency movements until it is known
        self.write(settings, self.INFLATION, "2026-01-31;1000\n2026-02-28;estimated\n2026-03-31;estimated\n")
        usd = LedgerStore(settings).load().currencies["USD"]
        assert list(usd.base_currency_mapping) == pytest.approx([1000.0, 1000.0, 1000.0])
        assert [d.date().isoformat() for d in usd.estimated] == ["2026-02-28", "2026-03-31"]

    def test_a_currency_needs_a_known_value_before(self, settings):
        self.write(settings, self.INFLATION, "2026-02-02;estimated\n")
        with pytest.raises(LedgerDataError, match="USD estimated on 2026-02-02"):
            LedgerStore(settings).load()

    def test_an_estimate_revalues_nothing(self, revalued, settings):
        self.write(settings, self.INFLATION, "2026-01-05;1000\n2026-02-02;1100\n2026-03-02;estimated\n2026-03-09;estimated\n")
        days = set(LedgerStore(settings).load().result_rows.move_date)
        assert "2026-02-02" in days
        assert not days & {"2026-03-02", "2026-03-09"}
        # Once known, it does
        LedgerStore(settings).save_currency_week("2026-03-02", {"USD": "1200"})
        assert "2026-03-02" in set(LedgerStore(settings).load().result_rows.move_date)

    def test_editing_a_value_keeps_the_estimated_ones(self, settings):
        self.write(settings, self.INFLATION, services="2026-01;100.00;50.00\n2026-02;estimated;estimated\n")
        store = LedgerStore(settings)
        store.set_service_value("2026-02", "Gas", "70")
        assert settings.services_path.read_text().splitlines()[2] == "2026-02;estimated;70.00"
        assert service_cells(store.load())["2026-02"] == {"Rent": "estimated", "Gas": "70.00"}

    def test_the_form_saves_and_shows_estimated(self, settings):
        self.write(settings, self.INFLATION, services="2026-01;100.00;\n")
        client = TestClient(create_app(settings))
        response = client.post("/services/months", data={"month": "2026-02", "service:Rent": "estimated", "service:Gas": ""})
        assert response.status_code == 200
        assert settings.services_path.read_text().splitlines()[2] == "2026-02;estimated;"
        assert 'value="estimated"' in client.get("/services/form?month=2026-02").text


class TestWarnings(Base):
    def test_services_warn_about_past_months_only(self, settings):
        self.write(settings, "2026-01;1%\n2026-02;estimated\n2026-03;estimated\n", services=(
            "2026-01;100.00;50.00\n2026-02;estimated;50.00\n2026-03;estimated;estimated\n"
        ))
        page = TestClient(create_app(settings)).get("/services").text
        assert "1 past month still estimated" in page
        assert "<li>2026-02: Rent</li>" in page
        assert "2026-03: " not in page

    def test_no_warning_while_nothing_past_is_estimated(self, settings):
        self.write(settings, "2026-01;1%\n2026-02;2%\n2026-03;estimated\n", "2026-03-09;estimated\n2026-03-02;1000\n",
                   "2026-02;100.00;\n2026-03;estimated;\n")
        client = TestClient(create_app(settings))
        assert "still estimated" not in client.get("/services").text
        assert "still estimated" not in client.get("/currencies").text
        assert "Missing values" not in client.get("/currencies").text

    def test_currencies_warn_about_past_months_and_weeks(self, revalued, settings):
        self.write(settings, "2026-01;1%\n2026-02;estimated\n2026-03;estimated\n",
                   "2026-02-23;1000\n2026-03-02;estimated\n2026-03-09;estimated\n")
        page = TestClient(create_app(settings)).get("/currencies").text
        assert "1 past month still estimated" in page
        assert "<li>2026-02</li>" in page
        assert "USD has\n    no value for 1 past week" in page
        assert "<li><strong>USD</strong>: 2026-03-02</li>" in page  # not the current week, 2026-03-09

    def test_estimated_months_are_projected(self, settings):
        self.write(settings, "2026-01;1%\n2026-02;estimated\n2026-03;estimated\n")
        store = LedgerStore(settings)
        data = build_currencies(store.load(), self.today)
        assert [(m["month"], m["projected"], m["estimated"]) for m in data["inflation_months"]] == [
            ("2026-01", False, False), ("2026-02", True, True), ("2026-03", True, True),
        ]
        assert data["last_month"]["month"] == "2026-01"  # the last one known


class TestFill(Base):
    def test_missing_months_and_weeks_are_added_up_to_the_current_ones(self, revalued, settings):
        self.write(settings, "2026-01;1%\n", "2026-02-16;1000\n", "2026-01;100.00;\n")
        LedgerStore(settings).fill_estimated()
        folder = settings.currencies_path.parent
        assert (folder / "base_currency.csv").read_text() == (
            "month;monthly_inflation\n2026-01;1%\n2026-02;estimated\n2026-03;estimated\n"
        )
        assert (folder / "currencies.csv").read_text() == (
            "date;USD\n2026-02-16;1000\n2026-02-23;estimated\n2026-03-02;estimated\n2026-03-09;estimated\n"
        )
        # Gas has no value in the month before: none
        assert settings.services_path.read_text() == (
            "month;Rent;Gas\n2026-01;100.00;\n2026-02;estimated;\n2026-03;estimated;\n"
        )
        LedgerStore(settings).load()

    def test_gaps_are_filled_in_their_place_keeping_the_bytes(self, settings):
        folder = settings.currencies_path.parent
        path = folder / "base_currency.csv"
        path.write_bytes(b"\xef\xbb\xbfmonth;monthly_inflation\r\n2026-01;1,5\r\n2026-03;2%")
        (folder / "currencies.csv").write_text("date;USD\n", encoding="utf-8")
        LedgerStore(settings).fill_estimated()
        assert path.read_bytes() == (
            b"\xef\xbb\xbfmonth;monthly_inflation\r\n2026-01;1,5\r\n2026-02;estimated\r\n2026-03;2%"
        )

    def test_nothing_missing_writes_nothing(self, settings):
        self.write(settings, "2026-01;1%\n2026-02;1%\n2026-03;1%\n2026-04;estimated\n", "2026-03-11;1000\n",
                   "2026-03;1.00;\n2026-05;2.00;\n")
        folder = settings.currencies_path.parent
        files = [folder / "base_currency.csv", folder / "currencies.csv", settings.services_path]
        before = [f.stat().st_mtime_ns for f in files]
        LedgerStore(settings).fill_estimated()
        assert before == [f.stat().st_mtime_ns for f in files]

    def test_files_without_rows_are_left_alone(self, settings):
        self.write(settings, "", "", "")
        LedgerStore(settings).fill_estimated()
        assert settings.services_path.read_text() == "month;Rent;Gas\n"

    def test_it_runs_on_startup_and_warns(self, settings):
        self.write(settings, "2026-01;1%\n2026-02;1%\n2026-03;1%\n", "2026-03-09;1000\n", "2026-01;100.00;\n")
        with TestClient(create_app(settings)) as client:
            assert "2 past" not in client.get("/services").text
            assert "1 past month still estimated" in client.get("/services").text
        assert "2026-03;estimated;" in settings.services_path.read_text()

    def test_a_bad_file_doesnt_stop_startup(self, settings, caplog):
        self.write(settings, "not a month;1%\n")
        with TestClient(create_app(settings)):
            pass
        assert "Could not fill in the estimates" in caplog.text

    def test_a_repeated_date_doesnt_stop_startup(self, settings):
        """Two values on one date are an error of the file the pages show, not a crash on startup."""
        self.write(settings, "2026-01;1%\n2026-02;1%\n2026-03;1%\n", "2026-02-16;1000\n2026-02-16;1100\n")
        with TestClient(create_app(settings)) as client:
            assert client.get("/currencies").status_code in (200, 500)
        assert "2026-02-23;estimated" in (settings.currencies_path.parent / "currencies.csv").read_text()


class TestWeeklyValues(Base):
    """The weekly values of the other currencies, set from the Currencies tab."""

    @pytest.fixture(autouse=True)
    def _revalued(self, revalued):
        """The base movements of the Foreign currency movements, that the values make."""

    @staticmethod
    def values_csv(settings):
        return (settings.currencies_path.parent / "currencies.csv").read_text()

    def test_a_week_replaces_its_estimated_row(self, settings):
        self.write(settings, "2026-01;1%\n", "2026-02-23;1000\n2026-03-02;estimated\n2026-03-09;estimated\n")
        assert LedgerStore(settings).save_currency_week("2026-03-04", {"USD": "1,050.5"}) == "2026-03-04"
        assert self.values_csv(settings) == "date;USD\n2026-02-23;1000\n2026-03-04;1050.50\n2026-03-09;estimated\n"

    def test_a_date_replaces_its_row_else_goes_in_date_order(self, settings):
        self.write(settings, "2026-01;1%\n", "2026-02-16;1000\n2026-03-02;1100\n")
        store = LedgerStore(settings)
        store.save_currency_week("2026-02-23", {"USD": "1050.123456"})
        store.save_currency_week("2026-03-02", {"USD": "estimated"})
        assert self.values_csv(settings) == "date;USD\n2026-02-16;1000\n2026-02-23;1050.123456\n2026-03-02;estimated\n"

    @pytest.mark.parametrize(("date", "value", "error"), [
        ("2026-02-09", "estimated", "no known value before it"),
        ("2026-03-02", "-5", "cannot be negative"),
        ("2026-03-02", "0", "must be positive"),
        ("03/02/2026", "1", "YYYY-MM-DD"),
    ])
    def test_wrong_values_change_nothing(self, settings, date, value, error):
        self.write(settings, "2026-01;1%\n", "2026-02-16;1000\n")
        with pytest.raises(ValueError, match=error):
            LedgerStore(settings).save_currency_week(date, {"USD": value})
        assert self.values_csv(settings) == "date;USD\n2026-02-16;1000\n"

    def test_unknown_currencies_are_refused(self, settings):
        self.write(settings, "2026-01;1%\n", "2026-02-16;1000\n")
        with pytest.raises(ValueError, match="'EUR' is not another currency"):
            LedgerStore(settings).save_currency_week("2026-03-02", {"EUR": "1"})

    def test_missing_weeks_are_the_past_ones_without_a_known_value(self, settings):
        # 2026-02-23 has no row, 2026-03-02 is estimated, 2026-03-09 is the current week
        self.write(settings, "2026-01;1%\n", "2026-02-16;1000\n2026-03-02;estimated\n")
        snapshot = LedgerStore(settings).load()
        assert missing_weeks(snapshot) == [{"currency": "USD", "weeks": ["2026-02-23", "2026-03-02"]}]
        weeks = currency_weeks(snapshot)["weeks"]
        assert [(w["date"], w["cells"]) for w in weeks] == [
            ("2026-03-02", [{"value": 1000.0, "estimated": True}]),
            ("2026-02-16", [{"value": 1000.0, "estimated": False}]),
        ]

    def test_the_form_goes_through_the_missing_weeks(self, settings):
        self.write(settings, "2026-01;1%\n", "2026-02-16;1000\n2026-03-02;estimated\n")
        client = TestClient(create_app(settings))
        page = client.get("/currencies").text
        assert "<li><strong>USD</strong>: 2026-02-23, 2026-03-02</li>" in page
        assert 'name="date" value="2026-02-23"' in page and "New week" in page
        assert "Fill in the last known values" in page and "1000.00" in page
        response = client.post("/currencies/weeks", data={"date": "2026-02-23", "currency:USD": "1010"})
        assert "Saved 2026-02-23" in response.text and response.headers["HX-Trigger"] == "currencies-changed"
        assert 'value="2026-03-02"' in response.text and "Edit 2026-03-02" in response.text  # the next one
        client.post("/currencies/weeks", data={"date": "2026-03-02", "currency:USD": "1020"})
        assert "Missing values" not in client.get("/currencies").text
        assert self.values_csv(settings) == "date;USD\n2026-02-16;1000\n2026-02-23;1010.00\n2026-03-02;1020.00\n"
        # Nothing missing: the current week
        assert 'value="2026-03-09"' in client.get("/currencies/week-form").text

    def test_the_forms_take_the_word_estimated(self, settings):
        """The fields that may be estimated say so, for the browser not to refuse the word (see initNumberInputs)."""
        self.write(settings, "2026-01;1%\n", "2026-02-16;1000\n2026-03-09;estimated\n", "2026-01;100.00;\n")
        client = TestClient(create_app(settings))
        week = client.get("/currencies/week-form?date=2026-03-09").text
        assert 'value="estimated"' in week and 'data-money="6" data-estimated>' in week
        assert client.get("/services/form").text.count("data-money data-estimated>") == 2  # Rent and Gas

    def test_the_form_shows_its_errors(self, settings):
        self.write(settings, "2026-01;1%\n", "2026-02-16;1000\n")
        response = TestClient(create_app(settings)).post("/currencies/weeks", data={"date": "2026-02-23", "currency:USD": "-1"})
        assert "cannot be negative" in response.text and 'value="-1"' in response.text

    def test_the_api(self, settings):
        self.write(settings, "2026-01;1%\n", "2026-02-16;1000\n")
        client = TestClient(create_app(settings))
        assert client.put("/api/currencies", json={"date": "2026-02-23", "values": {"USD": 1005}}).json() == {
            "ok": True, "date": "2026-02-23",
        }
        data = client.get("/api/currencies").json()
        assert data["week_currencies"] == ["USD"]
        assert data["missing_weeks"] == [{"currency": "USD", "weeks": ["2026-03-02"]}]
        assert client.put("/api/currencies", json={"date": "2026-02-23", "values": {"USD": "x"}}).status_code == 422


class TestMonthlyInflation(Base):
    """The monthly inflation of the base currency, set from the Currencies tab."""

    @staticmethod
    def inflation_csv(settings):
        return settings.base_currency_path.read_text().removeprefix("month;monthly_inflation\n")

    def test_a_known_value_replaces_the_estimate_and_what_follows(self, settings):
        self.write(settings, "2026-01;10%\n2026-02;estimated\n2026-03;estimated\n", services="2026-01;100;\n2026-03;estimated;\n")
        store = LedgerStore(settings)
        assert dict(service_months(store.load()))["2026-03"]["Rent"] == pytest.approx(121)
        assert store.save_inflation("2026-02", "20") == "2026-02"
        assert self.inflation_csv(settings) == "2026-01;10%\n2026-02;20.00%\n2026-03;estimated\n"
        snapshot = store.load()
        assert list(snapshot.base_currency.monthly_inflation) == pytest.approx([0.1, 0.2, 0.2])
        assert dict(service_months(snapshot))["2026-03"]["Rent"] == pytest.approx(144)

    @pytest.mark.parametrize(("value", "cell"), [
        ("2.9", "2.90%"), (" 2.9 % ", "2.90%"), (2.125, "2.125%"), ("-0.5", "-0.50%"), ("0", "0.00%"),
        ("1,234.5", "1234.50%"), ("", "estimated"), ("Estimated", "estimated"),
    ])
    def test_values(self, settings, value, cell):
        self.write(settings, "2026-01;1%\n2026-02;2%\n")
        LedgerStore(settings).save_inflation("2026-02", value)
        assert self.inflation_csv(settings) == f"2026-01;1%\n2026-02;{cell}\n"

    def test_new_months_go_at_either_end(self, settings):
        self.write(settings, "")
        store = LedgerStore(settings)
        for month, value in (("2026-01", "1"), ("2026-02", ""), ("2025-12", "3")):
            store.save_inflation(month, value)
        assert self.inflation_csv(settings) == "2025-12;3.00%\n2026-01;1.00%\n2026-02;estimated\n"

    def test_every_other_byte_is_kept(self, settings):
        path = settings.base_currency_path
        path.write_bytes(b"\xef\xbb\xbfmonth;monthly_inflation;note\r\n2026-01;1.5;a\r\n\r\n2026-02;estimated;b")
        store = LedgerStore(settings)
        store.save_inflation("2026-02", "2")
        store.save_inflation("2026-03", "3")
        assert path.read_bytes() == (
            b"\xef\xbb\xbfmonth;monthly_inflation;note\r\n2026-01;1.5;a\r\n\r\n2026-02;2.00%;b\r\n2026-03;3.00%;"
        )

    @pytest.mark.parametrize(("month", "value", "error"), [
        ("2026-04", "1", "next one to add is 2026-03, or 2025-12 before"),
        ("2026-1", "1", "Invalid month"),
        ("2026-02", "x", "Invalid inflation of 2026-02"),
        ("2026-02", "2,5", "Invalid inflation of 2026-02"),
        ("2026-02", "-100", "above -100%"),
        ("2026-01", "", "no known inflation before it"),
        ("2025-12", "estimated", "no known inflation before it"),
    ])
    def test_wrong_values_change_nothing(self, settings, month, value, error):
        self.write(settings, "2026-01;1%\n2026-02;2%\n")
        with pytest.raises(ValueError, match=error):
            LedgerStore(settings).save_inflation(month, value)
        assert self.inflation_csv(settings) == "2026-01;1%\n2026-02;2%\n"

    def test_the_form_goes_through_the_estimated_months(self, settings):
        self.write(settings, "2026-01;1%\n2026-02;estimated\n2026-03;estimated\n")
        client = TestClient(create_app(settings))
        page = client.get("/currencies").text
        assert "1 past month still estimated" in page and "with the inflation form" in page
        assert "Edit inflation of 2026-02" in page and "Fill in the one of 2026-01" in page
        r = client.post("/currencies/inflation", data={"month": "2026-02", "value": "2.5"})
        assert "Saved 2026-02<" in r.text and r.headers["HX-Trigger"] == "currencies-changed"
        assert "Edit inflation of 2026-03" in r.text and "(2.50%)" in r.text  # the next one, and its estimate
        assert "still estimated" not in client.get("/currencies").text
        r = client.post("/currencies/inflation", data={"month": "2026-03", "value": ""})
        assert "Saved 2026-03 as estimated" in r.text
        r = client.post("/currencies/inflation", data={"month": "2026-03", "value": "3"})
        assert "New month of inflation" in r.text and 'value="2026-04"' in r.text
        assert 'name="value" inputmode="decimal" value="2.50"' in client.get("/currencies/inflation-form?month=2026-02").text
        r = client.post("/currencies/inflation", data={"month": "2026-03", "value": "x"})
        assert 'class="msg error"' in r.text and 'value="x"' in r.text and "HX-Trigger" not in r.headers

    def test_it_can_be_undone(self, settings):
        self.write(settings, "2026-01;1%\n2026-02;1%\n2026-03;estimated\n")
        with TestClient(create_app(settings)) as client:
            before = self.inflation_csv(settings)
            client.post("/currencies/inflation", data={"month": "2026-03", "value": "9"})
            assert "2026-03;9.00%" in self.inflation_csv(settings)
            assert client.post("/api/data/undo").status_code == 200
            assert self.inflation_csv(settings) == before

    def test_the_api(self, settings):
        self.write(settings, "2026-01;1%\n2026-02;estimated\n")
        client = TestClient(create_app(settings))
        assert client.get("/api/currencies/inflation").json()["overdue"] == ["2026-02"]
        url = "/api/currencies/inflation"
        assert client.put(url, json={"month": "2026-02", "value": 2.9}).json() == {"ok": True, "month": "2026-02"}
        data = client.get(url).json()
        assert data["overdue"] == [] and data["months"][1]["value"] == pytest.approx(0.029)
        assert client.put(url, json={"month": "2026-02"}).status_code == 200
        assert "2026-02;estimated" in self.inflation_csv(settings)
        assert client.put(url, json={"month": "2027-02", "value": 1}).status_code == 422
