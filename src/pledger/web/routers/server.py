"""server.py: stopping pledger from the browser."""

from __future__ import annotations

import logging
import os
import signal

from fastapi import APIRouter, BackgroundTasks, Request

from pledger.web.dependencies import StoreDep
from pledger.web.store import LedgerDataError

router = APIRouter(tags=["server"])

# The PID of the uvicorn reloader pledger runs under, if any (as with `make serve`): see __main__.py
SUPERVISOR_PID_ENV = "PLEDGER_SUPERVISOR_PID"


def stop_server() -> None:
    """
    Stop pledger like Ctrl+C would: its uvicorn reloader if it runs under one, which stops
    this process too, else this process itself. Only when pledger wasn't started by
    __main__.main, which instead sets app.state.shutdown to ask its server to exit: on
    Windows, a signal ends the process on the spot.
    """
    os.kill(int(os.environ.get(SUPERVISOR_PID_ENV) or os.getpid()), signal.SIGINT)


@router.post("/quit")
def save_and_quit(request: Request, store: StoreDep, background: BackgroundTasks):
    """
    Save what is left to save, the ids of the rows added to the CSVs of movements by
    hand (see LedgerStore.freeze_ids), then stop pledger once the response is sent.
    """
    try:
        store.freeze_ids()
    except (OSError, ValueError, KeyError, TypeError, LedgerDataError) as e:  # quit anyway, like on startup
        logging.getLogger(__name__).warning("Could not freeze the ids of the movements: %s", e)
    background.add_task(getattr(request.app.state, "shutdown", None) or stop_server)
    return {"ok": True}
