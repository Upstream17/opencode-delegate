#!/usr/bin/env python3
"""Operator commands for services and local files."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import service
import storage


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    service_parser = commands.add_parser("service", help="control the shared OpenCode service")
    service_parser.add_argument("action", choices=["status", "start", "stop"])
    commands.add_parser("storage", help="show file counts and bytes")
    commands.add_parser("reports", help="open the local reports directory")
    for name in ("cleanup", "purge"):
        command = commands.add_parser(name, help="remove verified scratch files" if name == "cleanup"
                                      else "remove inactive task records and diagnostics")
        command.add_argument("--dry-run", action="store_true")
        if name == "purge":
            command.add_argument("--include-reports", action="store_true")
            command.add_argument("--yes", action="store_true", help="confirm permanent deletion")
    args = parser.parse_args(argv)
    root = storage.STATE_ROOT.expanduser().resolve()
    if args.command == "service":
        result = service.control(args.action, root)
    elif args.command == "storage":
        result = storage.inventory(root)
    elif args.command == "reports":
        folder = root / "reports"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        print(folder)
        if os.name == "nt":
            os.startfile(str(folder))
        else:
            return subprocess.call(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])
        return 0
    else:
        purge = args.command == "purge"
        if purge and not args.dry_run and not args.yes:
            parser.error("Review purge --dry-run first. Add --yes to confirm permanent deletion.")
        result = storage.manage(root, purge=purge, dry_run=args.dry_run,
                        include_reports=getattr(args, "include_reports", False))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result.get("errors")))


if __name__ == "__main__":
    sys.exit(main())
