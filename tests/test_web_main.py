"""Tests for starting pledger (pledger.web.__main__): the starter data, Save & Quit, the browser, the port."""

from __future__ import annotations

import json
import os
import socket
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from pledger.web import __main__
from pledger.web.app import create_app
from pledger.web.routers import server
from pledger.web.store import (
    LedgerStore,
    Settings,
    currency_code,
)

PAGES = ["/", "/accounts", "/currencies", "/results", "/ledger", "/investments", "/debt", "/services",
         "/credit-cards", "/work", "/cart", "/split", "/audit", "/budget", "/trip", "/data", "/help"]


@pytest.fixture
def new_folder(tmp_path, monkeypatch):
    """An empty folder to start pledger in, with no other pledger or program on its port."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PLEDGER_BACKUPS_KEPT", "0")
    monkeypatch.setattr(__main__, "port_owner", lambda host, port: None)
    return tmp_path


class FakeTerminal:
    """A standard input that is a terminal, so pledger asks for the currency."""

    def isatty(self) -> bool:
        return True


class TestStarterData:
    def test_a_new_folder_gets_the_starter_data_and_starts(self, new_folder, monkeypatch):
        started = []
        monkeypatch.setattr(__main__, "serve", lambda host, port: started.append(port))
        __main__.main([])  # pytest's standard input isn't a terminal: the default currency
        assert started == [8000]
        settings = Settings.from_env()
        assert all(path.is_file() for path in settings.expected_files())
        assert 'name: "USD"' in settings.currencies_path.read_text()
        snapshot = LedgerStore(settings).load()
        assert {"Ca", "Bk", "Eq", "De", "Lo"} <= set(snapshot.accounts)
        assert {"Food", "Salary", "Initial (G)", "Debt - Incurred", "Credit card - Payment"} <= set(snapshot.base_movements)
        assert snapshot.base_currency.name == "USD"

    def test_every_page_works_with_it(self, new_folder):
        settings = replace(Settings.from_env(), allowed_hosts=None)
        settings.create_starter_files("ars")
        with TestClient(create_app(settings)) as client:
            for page in PAGES:
                assert client.get(page).status_code == 200, page
            movement = {"move_date": "2026-01-05", "base_movement": "Salary", "acc_debit": "Bk",
                        "amount": "1000", "acc_credit": "Eq", "comment": ""}
            assert client.post("/api/movements", json=movement).status_code == 201
            account = {"name": "Cc", "type": "liability", "description": "Credit card", "initial_amount": 0}
            assert client.post("/api/accounts", json=account).status_code == 201
        assert 'name: "ARS"' in settings.currencies_path.read_text()
        assert "Cc" in LedgerStore(settings).load().accounts

    def test_never_over_a_data_file(self, new_folder):
        settings = Settings.from_env()
        settings.ledger_path.parent.mkdir(parents=True)
        settings.ledger_path.write_text("move_date;base_movement;acc_debit;amount;acc_credit;comment\n")
        assert not settings.needs_starter()
        with pytest.raises(ValueError, match="only for a new data folder"):
            settings.create_starter_files("USD")
        assert not settings.accounts_path.exists()

    def test_at_the_paths_of_the_settings(self, new_folder, monkeypatch):
        monkeypatch.setenv("PLEDGER_BASE_MOVEMENTS", "elsewhere/kinds.yaml")
        settings = Settings.from_env()
        settings.create_starter_files("EUR")
        assert "result_types:" in (new_folder / "elsewhere" / "kinds.yaml").read_text()
        assert LedgerStore(settings).load().base_currency.name == "EUR"

    @pytest.mark.parametrize(("typed", "code"), [("usd", "USD"), (" Ars ", "ARS")])
    def test_currency_codes(self, typed, code):
        assert currency_code(typed) == code

    @pytest.mark.parametrize("typed", ["", "euros", "US", "U$S", "no"])
    def test_invalid_currency_codes(self, typed):
        with pytest.raises(ValueError, match="3 letters"):
            currency_code(typed)


class TestAskCurrency:
    def ask(self, monkeypatch, *answers):
        monkeypatch.setattr("sys.stdin", FakeTerminal())
        replies = iter(answers)

        def reply(prompt: str) -> str:
            answer = next(replies)
            if isinstance(answer, BaseException):
                raise answer
            return answer

        return __main__.ask_currency(reply)

    def test_asks_again_until_a_code(self, monkeypatch, capsys):
        assert self.ask(monkeypatch, "euros", " ars") == "ARS"
        assert "3 letters" in capsys.readouterr().out

    def test_the_default_when_left_empty_or_closed(self, monkeypatch):
        assert self.ask(monkeypatch, "") == __main__.DEFAULT_CURRENCY
        assert self.ask(monkeypatch, EOFError()) == __main__.DEFAULT_CURRENCY

    def test_ctrl_c_stops(self, monkeypatch):
        with pytest.raises(SystemExit, match="did not start"):
            self.ask(monkeypatch, KeyboardInterrupt())

    def test_without_a_terminal_nobody_is_asked(self):
        assert __main__.ask_currency(lambda prompt: pytest.fail("asked")) == __main__.DEFAULT_CURRENCY

    def test_the_answer_goes_in_the_starter_data(self, new_folder, monkeypatch):
        monkeypatch.setattr(__main__, "serve", lambda host, port: None)
        monkeypatch.setattr(__main__, "ask_currency", lambda: "ARS")
        __main__.main([])
        assert 'name: "ARS"' in Settings.from_env().currencies_path.read_text()


class FakeServer:
    """uvicorn.Server, but run() only records it ran (and may fail like the real one)."""

    def __init__(self, config, fail: BaseException | None = None, starts: bool = True):
        self.config, self.fail, self.starts = config, fail, starts
        self.should_exit = self.started = False

    def run(self):
        if self.fail:
            raise self.fail
        self.started = self.starts


class TestSaveAndQuit:
    def run_serve(self, monkeypatch, **kwargs) -> FakeServer:
        servers = []

        def make(config):
            servers.append(FakeServer(config, **kwargs))
            return servers[0]

        monkeypatch.setattr(__main__.uvicorn, "Server", make)
        __main__.serve("127.0.0.1", 8123)
        return servers[0]

    def test_asks_the_server_to_exit(self, monkeypatch):
        from pledger.web.app import app

        fake = self.run_serve(monkeypatch)
        assert fake.config.app is app and fake.config.port == 8123
        app.state.shutdown()  # what Save & Quit runs: no signal, which would end it on the spot on Windows
        assert fake.should_exit

    def test_ctrl_c_and_a_failed_start(self, monkeypatch):
        self.run_serve(monkeypatch, fail=KeyboardInterrupt())  # returns, as uvicorn already closed everything
        with pytest.raises(SystemExit) as e:
            self.run_serve(monkeypatch, starts=False)  # e.g. the port was taken meanwhile
        assert e.value.code == 3

    def test_the_quit_route_runs_the_shutdown_of_the_app(self, settings, monkeypatch):
        monkeypatch.setattr(server, "stop_server", lambda: pytest.fail("signalled"))
        app = create_app(settings)
        stopped = []
        app.state.shutdown = lambda: stopped.append(True)
        assert TestClient(app).post("/quit").status_code == 200
        assert stopped == [True]

    def test_quits_even_if_the_ids_cant_be_saved(self, settings, monkeypatch, caplog):
        def broken(self):
            raise OSError("disk full")

        monkeypatch.setattr(LedgerStore, "freeze_ids", broken)
        app = create_app(settings)
        stopped = []
        app.state.shutdown = lambda: stopped.append(True)
        assert TestClient(app).post("/quit").json() == {"ok": True}
        assert stopped == [True] and "Could not freeze the ids of the movements: disk full" in caplog.text

    def test_without_one_it_signals_the_reloader(self, monkeypatch):
        killed = []
        monkeypatch.setattr(server.os, "kill", lambda pid, sig: killed.append(pid))
        monkeypatch.setenv(server.SUPERVISOR_PID_ENV, "4321")
        server.stop_server()
        monkeypatch.delenv(server.SUPERVISOR_PID_ENV)
        server.stop_server()
        assert killed == [4321, os.getpid()]

    def test_reload_runs_under_the_reloader(self, new_folder, monkeypatch):
        Settings.from_env().create_starter_files("USD")
        runs = []
        monkeypatch.setattr(__main__.uvicorn, "run", lambda target, **k: runs.append((target, k["reload"])))
        monkeypatch.setattr(__main__, "serve", lambda host, port: pytest.fail("served without the reloader"))
        monkeypatch.delenv(server.SUPERVISOR_PID_ENV, raising=False)
        __main__.main(["--reload"])
        assert runs == [("pledger.web.app:app", True)]
        assert os.environ.pop(server.SUPERVISOR_PID_ENV) == str(os.getpid())


class Answer(BaseHTTPRequestHandler):
    """A web server answering with an API titled `title`, or with a page (None) or an error (a status)."""

    title: str | int | None = "pledger"

    def do_GET(self):
        if isinstance(self.title, int):
            self.send_error(self.title)
            return
        body = b"<!DOCTYPE html><p>Not an API" if self.title is None else json.dumps({"info": {"title": self.title}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html" if self.title is None else "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def running():
    """Start a web server answering like `title`: its port."""
    servers = []

    def start(title: str | int | None) -> int:
        handler = type("Handler", (Answer,), {"title": title})
        httpd = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append(httpd)
        return httpd.server_address[1]

    yield start
    for httpd in servers:
        httpd.shutdown()
        httpd.server_close()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestPort:
    def test_who_answers(self, running):
        assert __main__.port_owner("127.0.0.1", free_port()) is None
        assert __main__.port_owner("127.0.0.1", running("pledger")) == "pledger"
        assert __main__.port_owner("127.0.0.1", running("another app")) == "other"
        assert __main__.port_owner("127.0.0.1", running(None)) == "other"  # a page, not JSON
        assert __main__.port_owner("127.0.0.1", running(404)) == "other"  # no such API

    def test_already_running_without_opening_it(self, new_folder, monkeypatch, capsys):
        monkeypatch.setattr(__main__, "port_owner", lambda host, port: "pledger")
        monkeypatch.setattr(__main__.webbrowser, "open", lambda url: pytest.fail("opened"))
        __main__.main([])
        assert "pledger is already running at http://127.0.0.1:8000" in capsys.readouterr().out

    def test_opens_it_once_started(self, new_folder, monkeypatch):
        order = []
        monkeypatch.setattr(__main__, "open_when_up", lambda url, is_up: order.append(("open", url, is_up())))
        monkeypatch.setattr(__main__, "answers", lambda host, port: (host, port) == ("127.0.0.1", 8002))
        monkeypatch.setattr(__main__, "serve", lambda host, port: order.append(("serve", port)))
        __main__.main(["--open", "--port", "8002"])
        assert order == [("open", "http://127.0.0.1:8002", True), ("serve", 8002)]  # it waits, from a thread

    def test_answers(self, running):
        assert __main__.answers("127.0.0.1", running("pledger"))
        assert not __main__.answers("0.0.0.0", free_port())  # this computer, at a port nobody listens to

    def test_already_running_opens_it(self, new_folder, monkeypatch):
        monkeypatch.setattr(__main__, "port_owner", lambda host, port: "pledger")
        monkeypatch.setattr(__main__, "serve", lambda host, port: pytest.fail("started twice"))
        opened = []
        monkeypatch.setattr(__main__.webbrowser, "open", opened.append)
        __main__.main(["--open", "--port", "8001"])
        assert opened == ["http://127.0.0.1:8001"]
        assert not (new_folder / "info").exists()  # nothing created by a second start

    def test_another_program_on_the_port(self, new_folder, monkeypatch):
        monkeypatch.setattr(__main__, "port_owner", lambda host, port: "other")
        with pytest.raises(SystemExit, match="--port 8001"):
            __main__.main([])

    @pytest.mark.parametrize(("host", "url"), [
        ("127.0.0.1", "http://127.0.0.1:80"), ("0.0.0.0", "http://127.0.0.1:80"),
        ("::", "http://127.0.0.1:80"), ("[::1]", "http://[::1]:80"), ("localhost", "http://localhost:80"),
    ])
    def test_browser_url(self, host, url):
        assert __main__.browser_url(host, 80) == url

    def test_opens_the_browser_once_up(self, monkeypatch):
        opened, answers = [], iter([False, False, True])
        monkeypatch.setattr(__main__.webbrowser, "open", opened.append)
        __main__.open_when_up("http://127.0.0.1:8000", lambda: next(answers)).join(timeout=5)
        assert opened == ["http://127.0.0.1:8000"]

    def test_gives_up_if_it_never_starts(self, monkeypatch):
        monkeypatch.setattr(__main__.webbrowser, "open", lambda url: pytest.fail("opened"))
        __main__.open_when_up("http://127.0.0.1:8000", lambda: False, timeout=0.3).join(timeout=5)
