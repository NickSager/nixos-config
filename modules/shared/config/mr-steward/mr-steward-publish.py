#!/usr/bin/env python3
"""Publish a feedback round card's reply plan to GitLab (run by the round's reviewer).

Posts each planned reply, resolves each thread the plan resolves, and creates a
blocked follow-up card for deferred nits. Safe to rerun. Exits non-zero, naming
each failed thread, when anything did not land.
"""

import argparse
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from mr_steward.board import HermesBoard  # noqa: E402
from mr_steward.forge import GitLab  # noqa: E402
from mr_steward.publish import publish  # noqa: E402
from mr_steward.steward import Settings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--board", default=os.environ.get("HERMES_KANBAN_BOARD"))
    parser.add_argument("--card", default=os.environ.get("HERMES_KANBAN_TASK"))
    parser.add_argument("--settings", default=str(HERE / "mr_steward" / "settings.json"))
    args = parser.parse_args()
    if not args.board or not args.card:
        parser.error("pass --board and --card, or run inside the card's Kanban task")

    settings = Settings.load(Path(args.settings))
    hermes = shutil.which("hermes") or os.path.expanduser("~/.hermes/hermes-agent/.hermes/bin/hermes")
    out = publish(GitLab.with_glab(settings.user, settings.glab), HermesBoard(hermes), args.board, args.card,
                  settings.user)
    print(f"replies posted: {', '.join(out.posted) or 'none new'}")
    print(f"threads resolved: {', '.join(out.resolved) or 'none new'}")
    if out.followup:
        print(f"deferred nits filed on blocked card {out.followup}")
    for error in out.errors:
        print(f"FAILED {error}", file=sys.stderr)
    return 1 if out.errors else 0


if __name__ == "__main__":
    sys.exit(main())
