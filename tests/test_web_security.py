"""Tests for keeping other sites out of pledger.web."""

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from helpers import MOVEMENT

from pledger.web.app import create_app
from pledger.web.routers import server
from pledger.web.store import (
    LOCAL_HOSTS,
    LedgerStore,
    allowed_hosts,
)


class TestSameSiteOnly:
    def test_refuses_other_hosts(self, client):
        r = client.get("/", headers={"Host": "evil.example"})
        assert r.status_code == 403
        assert client.get("/api/summary", headers={"Host": "evil.example:8000"}).json() == {
            "detail": "Host not allowed: evil.example:8000"
        }
        assert client.get("/", headers={"Host": "127.0.0.1:8000"}).status_code == 200
        assert client.get("/", headers={"Host": "[::1]:8000"}).status_code == 200

    def test_any_host_when_allowed(self, settings):
        client = TestClient(create_app(replace(settings, allowed_hosts=None)))
        assert client.get("/", headers={"Host": "pledger.lan"}).status_code == 200

    def test_refuses_changes_from_other_origins(self, client, settings, monkeypatch):
        monkeypatch.setattr(server, "stop_server", lambda: None)  # never stop the tests
        before = len(LedgerStore(settings).load().rows)
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"},
                        {"Referer": "https://evil.example/page"}):
            r = client.post("/api/movements", json=MOVEMENT, headers=headers)
            assert r.status_code == 403
            assert r.json() == {"detail": "Cross-origin request refused"}
        assert client.post("/quit", headers={"Origin": "http://127.0.0.1:8000"}).status_code == 403
        assert len(LedgerStore(settings).load().rows) == before
        # Reading from another origin is left to the browser (CORS), and the Host check
        assert client.get("/", headers={"Origin": "https://evil.example"}).status_code == 200

    def test_lets_same_origin_and_scripts_through(self, client, settings):
        before = len(LedgerStore(settings).load().rows)
        same = {"Origin": "http://testserver", "Referer": "http://testserver/"}
        assert client.post("/api/movements", json=MOVEMENT, headers=same).status_code == 201
        assert client.post("/api/movements", json=MOVEMENT).status_code == 201  # like curl
        assert len(LedgerStore(settings).load().rows) == before + 2

    @pytest.mark.parametrize(("text", "hosts"), [
        ("", LOCAL_HOSTS), (" , ", LOCAL_HOSTS), ("*", None),
        ("pledger.lan, [::1] ,LOCALHOST", ("pledger.lan", "::1", "localhost")),
    ])
    def test_allowed_hosts_env(self, text, hosts):
        assert allowed_hosts(text) == hosts


class TestOneChangeAtATime:
    def test_changes_dont_overlap(self, settings, monkeypatch):
        """Requests that change data run one at a time, so none writes over the change of another."""
        running, overlaps, guard = [0], [], threading.Lock()
        add = LedgerStore.add_ledger_movement

        def slow_add(self, *args, **kwargs):
            with guard:
                running[0] += 1
                overlaps.append(running[0])
            time.sleep(0.05)
            try:
                return add(self, *args, **kwargs)
            finally:
                with guard:
                    running[0] -= 1

        monkeypatch.setattr(LedgerStore, "add_ledger_movement", slow_add)
        before = len(LedgerStore(settings).load().rows)
        with TestClient(create_app(settings)) as client, ThreadPoolExecutor(4) as pool:
            codes = list(pool.map(lambda _: client.post("/api/movements", json=MOVEMENT).status_code, range(4)))
        assert codes == [201] * 4
        assert max(overlaps) == 1
        assert len(LedgerStore(settings).load().rows) == before + 4


class TestSecurityHeaders:
    def test_pages_run_only_their_own_scripts(self, client):
        r = client.get("/ledger")
        csp = r.headers["Content-Security-Policy"]
        nonce = re.search(r"'nonce-([^']+)'", csp).group(1)
        assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp and "base-uri 'none'" in csp
        scripts = re.findall(r"<script\b[^>]*>", r.text)
        assert scripts and all(f'nonce="{nonce}"' in s for s in scripts)
        assert client.get("/ledger").headers["Content-Security-Policy"] != csp  # a new nonce each time
        assert r.headers["Cache-Control"] == "no-store" and r.headers["Vary"] == "HX-Request"

    @pytest.mark.parametrize("path", ["/", "/accounts", "/cart", "/split", "/results", "/help", "/data", "/debt"])
    def test_every_script_has_the_nonce(self, client, path):
        r = client.get(path)
        nonce = re.search(r"'nonce-([^']+)'", r.headers["Content-Security-Policy"]).group(1)
        assert all(f'nonce="{nonce}"' in s for s in re.findall(r"<script\b[^>]*>", r.text))
        assert " hx-on" not in r.text  # no inline handlers: the policy refuses them

    def test_every_response_refuses_frames(self, client):
        for r in (client.get("/"), client.get("/api/summary"), client.get("/static/style.css"),
                  client.get("/", headers={"Host": "evil.example"})):
            assert r.headers["X-Frame-Options"] == "DENY"
            assert r.headers["X-Content-Type-Options"] == "nosniff"
            assert r.headers["Referrer-Policy"] == "same-origin"
        assert "Content-Security-Policy" not in client.get("/api/summary").headers

    def test_the_api_docs_keep_their_scripts(self, client):
        r = client.get("/docs")
        assert r.status_code == 200 and "Content-Security-Policy" not in r.headers
        assert r.headers["X-Frame-Options"] == "DENY"


class TestSameSiteChecks:
    def test_refuses_changes_from_another_site(self, client, settings):
        before = len(LedgerStore(settings).load().rows)
        r = client.post("/api/movements", json=MOVEMENT, headers={"Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403
        for site in ("same-origin", "none"):
            assert client.post("/api/movements", json=MOVEMENT, headers={"Sec-Fetch-Site": site}).status_code == 201
        assert len(LedgerStore(settings).load().rows) == before + 2

    def test_an_invalid_host_is_a_bad_request(self, client):
        assert client.get("/", headers={"Host": "["}).status_code == 400

    def test_an_invalid_origin_is_refused(self, client):
        assert client.post("/api/movements", json=MOVEMENT, headers={"Origin": "http://["}).status_code == 403


class TestStartBeyondLoopback:
    def test_needs_the_allowed_hosts(self, settings, monkeypatch):
        from pledger.web import __main__

        monkeypatch.setattr(__main__.Settings, "from_env", lambda: settings)
        monkeypatch.delenv("PLEDGER_ALLOWED_HOSTS", raising=False)
        started = []
        monkeypatch.setattr(__main__, "port_owner", lambda host, port: None)  # whatever runs on this computer
        monkeypatch.setattr(__main__, "serve", lambda host, port: started.append(host))
        monkeypatch.setattr("sys.argv", ["pledger-web", "--host", "0.0.0.0"])
        with pytest.raises(SystemExit, match="PLEDGER_ALLOWED_HOSTS"):
            __main__.main()
        assert not started
        monkeypatch.setenv("PLEDGER_ALLOWED_HOSTS", "pledger.lan")
        __main__.main()
        monkeypatch.setattr("sys.argv", ["pledger-web"])  # loopback needs nothing
        monkeypatch.delenv("PLEDGER_ALLOWED_HOSTS")
        __main__.main()
        assert started == ["0.0.0.0", "127.0.0.1"]
