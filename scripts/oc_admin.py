#!/usr/bin/env python3
"""Operator CLI for actions intentionally not exposed as model-facing MCP tools.

Service management is rare and destructive enough that it lives here rather than in
the model's tool list. It still uses the same runtime.call_tool guard rails, including
the refusal to stop the shared service while a task or TUI viewer is alive.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    service = commands.add_parser("service", help="inspect or control the shared OpenCode background service")
    service.add_argument("action", choices=["status", "start", "stop"])
    args = parser.parse_args(argv)
    if args.command == "service":
        result = runtime.call_tool("oc_service", {"action": args.action})
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
