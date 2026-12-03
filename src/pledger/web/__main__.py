"""Run the pledger web app: `pledger-web` or `python -m pledger.web`."""

import argparse
import os

import uvicorn

from pledger.web.store import LOCAL_HOSTS, Settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the pledger web app.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="Reload on code changes")
    args = parser.parse_args()
    created = Settings.from_env().create_missing_files()
    if created:
        files = "\n".join(f"  - {path}" for path in created)
        raise SystemExit(
            f"pledger did not start: these data files were missing, so they were created empty:\n{files}\n"
            "Fill them in (accounts.yaml, result_types.yaml and currencies.yaml can't be left empty; "
            "see 'Your data files' in the README) and start pledger again."
        )
    if args.host.strip("[]") not in LOCAL_HOSTS and not os.environ.get("PLEDGER_ALLOWED_HOSTS", "").strip():
        # pledger has no login: beyond loopback, whoever reaches it can read and change the data,
        # and any host name would also let other sites in (DNS rebinding). Only on purpose.
        raise SystemExit(
            f"pledger did not start: --host {args.host} lets other machines reach it, and it has no login.\n"
            "Set PLEDGER_ALLOWED_HOSTS to the names it is reached by (e.g. PLEDGER_ALLOWED_HOSTS=pledger.lan,192.168.1.10),\n"
            "or to * to answer to any of them, and start pledger again (see the warning of 'Quick start' in the README)."
        )
    uvicorn.run("pledger.web.app:app", host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
