#!/usr/bin/env python3
"""Hourly MR steward check (Hermes cron script, no agent).

Prints one line per action; prints nothing when there is nothing to do, so
the cron job stays silent. `--dry-run` reports the actions without taking them.
"""

import argparse
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from mr_steward.board import HermesBoard  # noqa: E402
from mr_steward.branches import GitRepo  # noqa: E402
from mr_steward.forge import GitLab  # noqa: E402
from mr_steward.notify import MacNotifier  # noqa: E402
from mr_steward.steward import Settings, Steward  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--settings", default=str(HERE / "mr_steward" / "settings.json"))
    args = parser.parse_args()

    settings = Settings.load(Path(args.settings))
    hermes = shutil.which("hermes") or os.path.expanduser("~/.hermes/hermes-agent/.hermes/bin/hermes")

    steward = Steward(settings, GitLab.with_glab(settings.user, settings.glab), HermesBoard(hermes),
                      notifier=MacNotifier(settings.terminal_notifier), dry_run=args.dry_run,
                      repo_at=lambda path: GitRepo.containing(path, settings.git),
                      bundle_dir=Path.home() / ".hermes" / "mr-steward" / "bundles")
    for line in steward.run():
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
