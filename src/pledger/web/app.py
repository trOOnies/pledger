"""app.py"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import secrets
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from pledger.web.routers import (
    accounts,
    base_movements,
    cart,
    conversions,
    credit_cards,
    currencies,
    dashboard,
    data,
    debt,
    forms,
    investments,
    movements,
    pages,
    plans,
    result_types,
    server,
    services,
    split,
    summary,
    work,
)
from pledger.web.store import LedgerDataError, LedgerStore, Settings
from pledger.web.store.common import locked_message
from pledger.web.store.history import History, describe, read_files
from pledger.web.templating import HERE, templates


async def content_language(request: Request, call_next):
    """Every response is in English, whatever the language of the names and comments in the data."""
    response = await call_next(request)
    response.headers.setdefault("Content-Language", "en")
    return response


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _forbidden(request: Request, detail: str, status_code: int = 403):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": detail}, status_code=status_code)
    return PlainTextResponse(detail, status_code=status_code)


def _hostname(host: str) -> str | None:
    """The name of a Host header, without its port: None if it isn't one (e.g. '[')."""
    try:
        return urlsplit(f"//{host}").hostname or ""
    except ValueError:
        return None


async def same_site_only(request: Request, call_next):
    """
    Keep other sites out, since the app has no authentication: refuse a Host header that isn't
    one of the allowed hosts (DNS rebinding), and a change sent by a page of another origin (a
    form of a malicious site posting to 127.0.0.1). Requests without an Origin or Referer, like
    those of curl or scripts, are let through. The browsers also say where a request comes from
    (Sec-Fetch-Site): a change from another site is refused, whatever its Origin.
    """
    host = request.headers.get("host", "")
    hostname = _hostname(host)
    if hostname is None:
        return _forbidden(request, f"Invalid Host header: {host}", status_code=400)
    allowed = request.app.state.store.settings.allowed_hosts
    if allowed is not None and hostname not in allowed:
        return _forbidden(request, f"Host not allowed: {host}")
    if request.method not in SAFE_METHODS:
        source = request.headers.get("origin") or request.headers.get("referer")
        try:
            other = bool(source) and urlsplit(source).netloc.lower() != host.lower()
        except ValueError:
            other = True
        if other or request.headers.get("sec-fetch-site") == "cross-site":
            return _forbidden(request, "Cross-origin request refused")
    return await call_next(request)


# The pages of the API docs (FastAPI's) load their scripts from a CDN: they keep the default policy
DOCS_PATHS = ("/docs", "/redoc")


async def security_headers(request: Request, call_next):
    """
    Headers that keep pledger's pages to themselves:
    - never in a frame of another page (clickjacking: a click on a hidden Save & Quit or delete);
    - only their own scripts, those of the nonce of the response (see templating.csp_nonce);
    - content of the type it says, and no Referer to other sites;
    - pages never kept by the browser's cache, as the data changes (and HTMX gets only a part of one).
    """
    request.state.csp_nonce = nonce = secrets.token_urlsafe(16)
    response = await call_next(request)
    headers = response.headers
    headers.setdefault("X-Frame-Options", "DENY")
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("Referrer-Policy", "same-origin")
    if headers.get("content-type", "").startswith("text/html"):
        if not request.url.path.startswith(DOCS_PATHS):
            headers.setdefault("Content-Security-Policy", (
                f"script-src 'nonce-{nonce}' 'strict-dynamic'; object-src 'none'; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'self'"
            ))
        headers.setdefault("Cache-Control", "no-store")
        headers.setdefault("Vary", "HX-Request")
    return response


# The requests that change data that aren't recorded to undo: stopping, and undoing itself
NOT_RECORDED = {"/quit", "/undo", "/api/data/undo"}


async def one_change_at_a_time(request: Request, call_next):
    """
    Run the requests that change data one at a time. Each reads a data file, changes it and writes
    it back, from a thread of the pool: two at once (two tabs, or a script of the API) could each
    write over the change of the other. Around each, as nothing else changes the files meanwhile:
    - the first change of a day is preceded by an automatic backup (see DataStore.auto_backup);
    - what it changed is recorded, to undo it (see History), its id in the X-Pledger-Change header.
    """
    if request.method in SAFE_METHODS:
        return await call_next(request)
    state, path = request.app.state, request.url.path
    async with state.write_lock:
        if path in NOT_RECORDED:
            return await call_next(request)
        store = state.store
        if state.backup_day != dt.date.today():
            state.backup_day = dt.date.today()
            await run_in_threadpool(_auto_backup, store)
        paths = store.data_paths()
        before = await run_in_threadpool(read_files, paths)
        response = await call_next(request)
        if response.status_code < 400:
            change = await run_in_threadpool(state.history.record, describe(request.method, path), paths, before)
            if change is not None:
                response.headers["X-Pledger-Change"] = str(change.id)
                response.headers["X-Pledger-Change-What"] = change.what
        return response


def _auto_backup(store: LedgerStore) -> None:
    """An automatic backup, if the data changed since the last one; a failure only warns (see lifespan)."""
    try:
        store.auto_backup()
    except OSError as e:
        logging.getLogger(__name__).warning("Could not back up the data files: %s", e)


async def ledger_data_error(request: Request, exc: LedgerDataError):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": str(exc)}, status_code=500)
    return templates.TemplateResponse(
        request, "error.html", {"error": str(exc), "settings": request.app.state.store.settings},
        status_code=500,
    )


async def permission_error(request: Request, exc: PermissionError):
    """
    A data file that couldn't be written, or read: on Windows, mostly one open in another program
    (Excel). Said plainly (the flash of the page shows the detail), not as a server error.
    """
    message = locked_message(exc.filename) if exc.filename else f"Could not use a data file: {exc}"
    logging.getLogger(__name__).warning("%s", message)
    return JSONResponse({"detail": message}, status_code=423)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Freeze the ids of the rows added to the CSVs of movements while pledger was off, and
    # add the weeks and months that went by without a value as estimated.
    store = app.state.store
    # A backup of the data as found, before pledger changes anything
    _auto_backup(store)
    app.state.backup_day = dt.date.today()
    for run, what in ((store.freeze_ids, "freeze the ids of the movements"), (store.fill_estimated, "fill in the estimates")):
        try:
            run()
        except (OSError, ValueError, KeyError, TypeError, LedgerDataError) as e:  # the pages show what is wrong
            logging.getLogger(__name__).warning("Could not %s: %s", what, e)
    yield


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="pledger", lifespan=lifespan)
    app.state.store = LedgerStore(settings or Settings.from_env())
    app.state.write_lock = asyncio.Lock()
    app.state.history = History()
    app.state.backup_day = None  # see one_change_at_a_time
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.add_exception_handler(LedgerDataError, ledger_data_error)
    app.add_exception_handler(PermissionError, permission_error)
    app.middleware("http")(one_change_at_a_time)  # the innermost: after the checks of same_site_only
    app.middleware("http")(content_language)
    app.middleware("http")(same_site_only)
    app.middleware("http")(security_headers)  # the outermost: on every response, refusals too

    # HTML
    app.include_router(pages.router)
    app.include_router(forms.router)
    app.include_router(plans.router)
    app.include_router(cart.router)
    app.include_router(split.router)
    app.include_router(dashboard.router)
    app.include_router(data.router)
    # API
    app.include_router(accounts.router)
    app.include_router(result_types.router)
    app.include_router(base_movements.router)
    app.include_router(movements.router)
    app.include_router(investments.router)
    app.include_router(conversions.router)
    app.include_router(currencies.router)
    app.include_router(debt.router)
    app.include_router(services.router)
    app.include_router(credit_cards.router)
    app.include_router(summary.router)
    app.include_router(work.router)
    app.include_router(data.api)
    app.include_router(server.router)
    return app


app = create_app()
