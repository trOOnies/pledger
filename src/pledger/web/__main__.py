"""Run the pledger web app: `pledger-web` or `python -m pledger.web`."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable

import uvicorn

from pledger.web.routers.server import SUPERVISOR_PID_ENV
from pledger.web.store import LOCAL_HOSTS, Settings, currency_code

DEFAULT_CURRENCY = "USD"  # the base currency of the starter data when nobody can be asked
WAIT_FOR_SERVER = 60  # seconds to wait for the server to answer before giving up opening the browser


def local_host(host: str) -> str:
    """The host to reach pledger at from this computer: itself when bound to all of its addresses."""
    host = host.strip("[]")
    return "127.0.0.1" if host in ("", "0.0.0.0", "::") else host


def browser_url(host: str, port: int) -> str:
    """The address pledger is opened at in a browser."""
    host = local_host(host)
    return f"http://{f'[{host}]' if ':' in host else host}:{port}"


def answers(host: str, port: int) -> bool:
    """Whether a program answers at this host and port."""
    try:
        with socket.create_connection((local_host(host), port), timeout=1):
            return True
    except OSError:
        return False


def port_owner(host: str, port: int) -> str | None:
    """
    Who answers at this host and port: None if nobody (the port is free), "pledger" if a
    pledger (its API is titled so), else "other" (another program).
    """
    if not answers(host, port):
        return None
    try:
        with urllib.request.urlopen(f"{browser_url(host, port)}/openapi.json", timeout=5) as response:
            title = json.load(response).get("info", {}).get("title")
    except (OSError, ValueError, AttributeError):  # urllib's errors are OSErrors
        return "other"
    return "pledger" if title == "pledger" else "other"


def open_when_up(url: str, is_up: Callable[[], bool], timeout: float = WAIT_FOR_SERVER) -> threading.Thread:
    """Open this URL in the default browser once the server is up, from a thread: the server runs meanwhile."""

    def wait_and_open() -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if is_up():
                webbrowser.open(url)
                return
            time.sleep(0.2)

    thread = threading.Thread(target=wait_and_open, name="open-browser", daemon=True)
    thread.start()
    return thread


def ask_currency(ask: Callable[[str], str] = input) -> str:
    """
    The base currency of the starter data, asked in the console: its code, or DEFAULT_CURRENCY
    if left empty, or if nobody can answer (no console, as when run by a script).
    """
    if sys.stdin is None or not sys.stdin.isatty():
        return DEFAULT_CURRENCY
    print(
        "\nWelcome to pledger! This is its first start, so it will make your data folder with a few\n"
        "example accounts (Cash, Bank account) and kinds of movements, to change in the app.\n"
    )
    while True:
        try:
            text = ask(f"Which currency do you use? Type its code (e.g. ARS, USD, EUR) and press Enter [{DEFAULT_CURRENCY}]: ")
        except EOFError:
            return DEFAULT_CURRENCY
        except KeyboardInterrupt:
            raise SystemExit("\npledger did not start.") from None
        if not text.strip():
            return DEFAULT_CURRENCY
        try:
            return currency_code(text)
        except ValueError as e:
            print(e)


def prepare_data(settings: Settings, ask: Callable[[], str]) -> None:
    """
    Make sure the data files are there before starting: the starter data in a new data folder,
    with its base currency from `ask`, else the missing files, created empty, which stop pledger if
    there were any (to fill them in).
    """
    if settings.needs_starter():
        settings.create_starter_files(ask())
        print(f"\nYour data folder is {settings.accounts_path.parent.resolve()}. Keep it safe: it is all your data.\n", flush=True)
        return
    created = settings.create_missing_files()
    if created:
        files = "\n".join(f"  - {path}" for path in created)
        raise SystemExit(
            f"pledger did not start: these data files were missing, so they were created empty:\n{files}\n"
            "Fill them in (accounts.yaml, result_types.yaml and currencies.yaml can't be left empty; "
            "see 'Your data files' in the README) and start pledger again."
        )


def serve(host: str, port: int) -> None:
    """
    Run pledger until Save & Quit or Ctrl+C. Save & Quit asks the server to exit (see
    server.save_and_quit): on Windows a signal would end the process on the spot.
    """
    # Only now: it reads the data files, created by prepare_data
    from pledger.web.app import app

    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))

    def shutdown() -> None:
        server.should_exit = True

    app.state.shutdown = shutdown
    try:
        server.run()
    except KeyboardInterrupt:  # Ctrl+C, after uvicorn has closed everything
        return
    if not server.started:
        sys.exit(3)  # as uvicorn.run does, e.g. when the port is taken


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="pledger-web", description="Run the pledger web app.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="Reload on code changes")
    parser.add_argument("--open", action="store_true", help="Open pledger in the browser once it starts")
    args = parser.parse_args(argv)
    if args.host.strip("[]") not in LOCAL_HOSTS and not os.environ.get("PLEDGER_ALLOWED_HOSTS", "").strip():
        # pledger has no login: beyond loopback, whoever reaches it can read and change the data,
        # and any host name would also let other sites in (DNS rebinding). Only on purpose.
        raise SystemExit(
            f"pledger did not start: --host {args.host} lets other machines reach it, and it has no login.\n"
            "Set PLEDGER_ALLOWED_HOSTS to the names it is reached by (e.g. PLEDGER_ALLOWED_HOSTS=pledger.lan,192.168.1.10),\n"
            "or to * to answer to any of them, and start pledger again (see the warning of 'Quick start' in the README)."
        )
    url = browser_url(args.host, args.port)
    owner = port_owner(args.host, args.port)
    if owner == "pledger":
        print(f"pledger is already running at {url}")
        if args.open:
            webbrowser.open(url)
        return
    if owner == "other":
        raise SystemExit(
            f"pledger did not start: another program is using port {args.port}.\n"
            f"Start pledger on another one, e.g. with --port {args.port + 1}, and open that port instead."
        )
    prepare_data(Settings.from_env(), ask_currency)
    if args.open:
        open_when_up(url, lambda: answers(args.host, args.port))
    print(f"pledger runs at {url} while this window is open. Save & Quit, at the top right of the app, stops it.", flush=True)
    if args.reload:
        # Save & Quit must stop the reloader, not just the worker it would wait on (see server.stop_server)
        os.environ[SUPERVISOR_PID_ENV] = str(os.getpid())
        uvicorn.run("pledger.web.app:app", host=args.host, port=args.port, reload=True)
        return
    os.environ.pop(SUPERVISOR_PID_ENV, None)
    serve(args.host, args.port)


if __name__ == "__main__":
    main()
