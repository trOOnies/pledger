"""Tests for undoing the last changes of the data, and the automatic backups."""

import datetime as dt
import zipfile
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from helpers import HTMX, MOVEMENT

from pledger.web.app import create_app
from pledger.web.store import LedgerStore, backups_kept
from pledger.web.store.history import History, describe


def ledger_text(settings) -> str:
    return settings.ledger_path.read_text(encoding="utf-8")


class TestUndo:
    def test_the_last_change_is_undone(self, client, settings):
        before = ledger_text(settings)
        r = client.post("/api/movements", json=MOVEMENT)
        assert r.status_code == 201 and r.headers["X-Pledger-Change"] == "1"
        assert r.headers["X-Pledger-Change-What"] == "Saved (movements)"
        assert ledger_text(settings) != before
        r = client.post("/api/data/undo")
        assert r.json() == {"undone": 1, "what": "Saved (movements)", "files": ["movements/ledger.csv"]}
        assert ledger_text(settings) == before
        assert client.post("/api/data/undo").status_code == 409  # nothing left to undo

    def test_changes_are_undone_newest_first(self, client, settings):
        texts = [ledger_text(settings)]
        for _ in range(2):
            client.post("/api/movements", json=MOVEMENT)
            texts.append(ledger_text(settings))
        r = client.post("/api/data/undo", params={"change": 1})
        assert r.status_code == 409 and "Only the last change" in r.json()["detail"]
        client.post("/api/data/undo", params={"change": 2})
        assert ledger_text(settings) == texts[1]
        client.post("/api/data/undo")
        assert ledger_text(settings) == texts[0]

    def test_not_after_the_file_changed_by_hand(self, client, settings):
        client.post("/api/movements", json=MOVEMENT)
        with settings.ledger_path.open("a", encoding="utf-8") as f:
            f.write("2026-01-09;Gift;Ca;5;Eq;by hand\n")
        edited = ledger_text(settings)
        r = client.post("/api/data/undo")
        assert r.status_code == 409 and "movements/ledger.csv changed since" in r.json()["detail"]
        assert ledger_text(settings) == edited

    def test_only_changes_are_recorded(self, client, settings):
        assert "X-Pledger-Change" not in client.get("/ledger").headers
        # Refused: nothing changed, nothing to undo
        r = client.post("/movements", data={**MOVEMENT, "amount": "12,50"}, headers=HTMX)
        assert "X-Pledger-Change" not in r.headers
        assert client.app.state.history.last is None

    def test_from_a_page_it_reloads(self, client, settings):
        before = ledger_text(settings)
        client.post("/api/movements", json=MOVEMENT)
        r = client.post("/undo", data={"change": "1"}, headers={**HTMX, "HX-Current-URL": "http://testserver/ledger"})
        assert r.status_code == 200 and r.headers["HX-Refresh"] == "true"
        assert ledger_text(settings) == before

    def test_the_data_tab_lists_them(self, client, settings):
        client.post("/api/movements", json=MOVEMENT)
        client.post("/api/movements", json=MOVEMENT)
        page = client.get("/data").text
        assert "Recent changes <small>2</small>" in page
        assert page.count('hx-post="/undo"') == 1 and '{"change": 2}' in page  # only the last one
        r = client.post("/undo", data={"change": "2"}, headers={**HTMX, "HX-Current-URL": "http://testserver/data"})
        assert "Undid: Saved (movements), movements/ledger.csv" in r.text and "Recent changes <small>1</small>" in r.text

    def test_a_new_file_is_removed(self, settings, tmp_path):
        history = History()
        path = tmp_path / "new.csv"
        before = {"new.csv": None}
        path.write_text("x")
        history.record("Saved", {"new.csv": path}, before)
        history.undo()
        assert not path.exists()

    def test_only_the_newest_are_kept(self, tmp_path):
        history, path = History(size=2), tmp_path / "f.csv"
        for n in range(3):
            before = {"f.csv": path.read_bytes() if path.exists() else None}
            path.write_text(str(n))
            history.record("Saved", {"f.csv": path}, before)
        assert [c.id for c in history.changes] == [2, 3]

    @pytest.mark.parametrize(("method", "path", "what"), [
        ("POST", "/movements/3/delete", "Deleted (movements)"),
        ("POST", "/movements/3/edit", "Edited (movements)"),
        ("PUT", "/api/movements/3", "Edited (movements)"),
        ("DELETE", "/api/debt/movements/2", "Deleted (debt movements)"),
        ("POST", "/budget/budgets/stop", "Stopped (budget budgets)"),
        ("POST", "/credit-cards/closing-dates", "Saved (credit cards closing dates)"),
    ])
    def test_describe(self, method, path, what):
        assert describe(method, path) == what


class TestAutoBackups:
    @pytest.fixture
    def backed_up(self, settings):
        return replace(settings, backups_kept=3)

    def autos(self, store):
        return sorted(b.name for b in store.backups() if b.name.startswith("auto-"))

    def test_on_startup_unless_unchanged(self, backed_up):
        store, found = LedgerStore(backed_up), ledger_text(backed_up)
        with TestClient(create_app(backed_up)):
            pass
        [first] = self.autos(store)
        with zipfile.ZipFile(store.backup_path(first)) as zf:  # the data as found, before startup gave it ids
            assert zf.read("movements/ledger.csv").decode() == found != ledger_text(backed_up)
        with TestClient(create_app(backed_up)):
            pass
        [*_, last] = self.autos(store)
        with TestClient(create_app(backed_up)):
            pass
        assert self.autos(store)[-1] == last  # the same data: no new one

    def test_the_newest_are_kept(self, backed_up, monkeypatch):
        store = LedgerStore(backed_up)
        times = iter(dt.datetime(2026, 1, 1, 10, 0, s) for s in range(10))
        monkeypatch.setattr("pledger.web.store.data_store.dt.datetime", type("T", (dt.datetime,), {"now": staticmethod(lambda: next(times))}))
        for n in range(5):
            with backed_up.ledger_path.open("a", encoding="utf-8") as f:
                f.write(f"2026-01-0{n + 1};Gift;Ca;{n + 1};Eq;\n")
            assert store.auto_backup() is not None
        assert self.autos(store) == [f"auto-2026-01-01-10000{s}.zip" for s in (2, 3, 4)]

    def test_with_the_first_change_of_a_day(self, backed_up, monkeypatch):
        store = LedgerStore(backed_up)
        with TestClient(create_app(backed_up)) as client:
            [startup] = self.autos(store)
            client.post("/api/movements", json=MOVEMENT)
            assert self.autos(store) == [startup]  # the same day: none more
            client.app.state.backup_day = dt.date(2000, 1, 1)  # as if a day went by
            client.post("/api/movements", json=MOVEMENT)
            assert len(self.autos(store)) == 2

    def test_none_with_zero(self, settings):
        assert LedgerStore(settings).auto_backup() is None
        assert LedgerStore(settings).backups() == []

    @pytest.mark.parametrize(("text", "kept"), [("", 20), (" 5 ", 5), ("0", 0)])
    def test_backups_kept_env(self, text, kept):
        assert backups_kept(text) == kept

    def test_backups_kept_env_must_be_a_number(self):
        with pytest.raises(ValueError, match="PLEDGER_BACKUPS_KEPT"):
            backups_kept("lots")
