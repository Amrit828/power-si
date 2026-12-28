"""Poll an approved local analytics export without touching billing credentials."""

import argparse
import json
from pathlib import Path
import re
import sqlite3
import time

from intellim import collection
from intellim.config import settings
from intellim.state_manager import StateManager


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Path to a curated SQLite export")
    parser.add_argument("--workspace", required=True, help="Existing workspace ID or guest")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--interval-minutes", type=int)
    args = parser.parse_args()
    if args.interval_minutes is not None and (args.interval_minutes < 5 or args.preview):
        parser.error("Use at least 5 minutes between syncs. Preview runs only once.")
    target = settings.DB_PATH
    if args.workspace != "guest":
        if not re.fullmatch("[0-9a-f]{24}", args.workspace):
            parser.error("Invalid workspace ID")
        target = settings.DATA_DIR / "workspaces" / f"{args.workspace}.db"
    if not target.is_file() or target.resolve() == args.source.resolve():
        parser.error("Choose an existing workspace and a separate analytics export.")
    state = StateManager(target)
    while True:
        try:
            result = collection.collect(state, args.source, preview=args.preview)
            meta = result["collection"]
            print(json.dumps({"status": "preview" if args.preview else "saved",
                              "through": result["history"][-1]["day"], "collected": meta["collected"],
                              "periods": len(meta["periods"]), "duplicate_events": meta["duplicate_events"],
                              "reviews": len(result["reviews"])}), flush=True)
        except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            print(json.dumps({"status": "failed", "reason": reason}), flush=True)
            if not args.interval_minutes:
                return 1
        if not args.interval_minutes:
            return 0
        time.sleep(args.interval_minutes * 60)


if __name__ == "__main__":
    raise SystemExit(main())
