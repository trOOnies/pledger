"""Tests for the data files on Windows: open in another program (Excel), or saved in another encoding."""

from __future__ import annotations

import os

import pytest

from pledger.web.store import LedgerDataError, LedgerStore, common


class TestLockedFiles:
    """On Windows a file open in another program (Excel) can't be replaced."""

    @pytest.fixture(autouse=True)
    def no_waiting(self, monkeypatch):
        monkeypatch.setattr(common, "REPLACE_WAIT", 0)

    def lock(self, monkeypatch, times: int) -> list:
        """os.replace fails as on Windows on a file open elsewhere, these first times."""
        calls, replace_file = [], os.replace

        def locked_replace(src, dst):
            calls.append(dst)
            if len(calls) <= times:
                raise PermissionError(13, "Access is denied")
            replace_file(src, dst)

        monkeypatch.setattr(common.os, "replace", locked_replace)
        return calls

    def test_tries_again_for_a_moment(self, tmp_path, monkeypatch):
        path = tmp_path / "ledger.csv"
        path.write_text("before\n")
        calls = self.lock(monkeypatch, common.REPLACE_TRIES - 1)
        common._atomic_write(path, "after\n")
        assert path.read_text() == "after\n" and len(calls) == common.REPLACE_TRIES

    def test_says_which_file_and_why(self, tmp_path, monkeypatch):
        path = tmp_path / "ledger.csv"
        path.write_text("before\n")
        self.lock(monkeypatch, common.REPLACE_TRIES)
        with pytest.raises(PermissionError, match="Could not save ledger.csv: another program, probably Excel"):
            common._atomic_write(path, "after\n")
        assert path.read_text() == "before\n"
        assert [p.name for p in tmp_path.iterdir()] == ["ledger.csv"]  # no temporary file left

    def test_the_page_says_so(self, client, settings, monkeypatch):
        before = settings.ledger_path.read_text()
        self.lock(monkeypatch, 1000)
        movement = {"move_date": "2026-01-05", "base_movement": "Food", "acc_debit": "Eq", "amount": "5", "acc_credit": "Ca"}
        r = client.post("/api/movements", json=movement)
        assert r.status_code == 423
        assert r.json()["detail"].startswith("Could not save ledger.csv: another program, probably Excel")
        assert settings.ledger_path.read_text() == before


class TestNotUtf8:
    def test_names_the_file_saved_by_excel(self, settings, client):
        with settings.ledger_path.open("ab") as f:
            f.write("2026-01-05;Food;Eq;5;Ca;Café\n".encode("cp1252"))
        with pytest.raises(LedgerDataError, match=r"ledger\.csv is not saved as UTF-8 text.*Notepad"):
            LedgerStore(settings).load()
        r = client.get("/ledger")
        assert r.status_code == 500 and "ledger.csv is not saved as UTF-8 text" in r.text

    def test_other_errors_as_before(self):
        assert str(common.load_error(ValueError("bad"), [])) == "ValueError: bad"

    def test_names_every_such_file(self, tmp_path):
        good, bad, worse = tmp_path / "accounts.yaml", tmp_path / "work.csv", tmp_path / "ledger.csv"
        good.write_text("asset: {}\n", encoding="utf-8")
        bad.write_bytes("Café\n".encode("cp1252"))
        worse.write_bytes(b"\xff\xfe")
        error = UnicodeDecodeError("utf-8", b"\xe9", 0, 1, "invalid continuation byte")
        message = str(common.load_error(error, [good, None, bad, worse, tmp_path / "missing.csv"]))
        assert message.startswith("work.csv, ledger.csv are not saved as UTF-8 text")

    def test_a_decoding_error_of_no_data_file(self, tmp_path):
        """E.g. of a file changed back meanwhile: the error as it was, as no file can be named."""
        path = tmp_path / "ledger.csv"
        path.write_text("move_date\n", encoding="utf-8")
        error = UnicodeDecodeError("utf-8", b"\xe9", 0, 1, "invalid continuation byte")
        assert str(common.load_error(error, [path])).startswith("UnicodeDecodeError: 'utf-8' codec can't decode")

    def test_a_file_that_cant_be_read_isnt_blamed(self, tmp_path):
        assert common._is_utf8(tmp_path / "missing.csv")
        assert common._is_utf8(tmp_path)  # a folder: not readable as a file
