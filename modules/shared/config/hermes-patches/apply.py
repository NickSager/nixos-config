"""Apply local patches to the git-installed Hermes checkout during build-switch.

`hermes update` can drop a local patch, so Home Manager activation runs this on
every switch. For each patch in patches.json it works out one state, applies the
patch when it is missing and still applies without conflicts, and prints a
WARNING in the switch output when a patch needs a human:

  applied          the checkout already carries the patch
  applied_now      the patch was missing and is now applied
  upstream_has_it  upstream HEAD already contains the change: delete the patch
  upstream_changed the code the patch fixes changed upstream: check it is still needed
  conflict         the patch no longer applies: rebase it or drop it

It holds ``hermes update``'s own checkout lock while it works, so a switch that
overlaps an update never runs between the updater's stash and restore.
"""

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PATCH_DIR = Path(__file__).resolve().parent
CHECKOUT = Path(os.environ.get("HERMES_CHECKOUT", Path.home() / ".hermes/hermes-agent"))
LOCK_WAIT_SECONDS = 15 * 60
NEEDS_ATTENTION = {"upstream_has_it", "upstream_changed", "conflict"}
MESSAGES = {
    "upstream_has_it": "Upstream Hermes now includes this change. Remove the patch from nixos-config.",
    "upstream_changed": "Upstream changed the code this patch fixes. Check whether it is still needed.",
    "conflict": "The patch no longer applies to Hermes. Rebase it or remove it from nixos-config.",
}


def git(*args, env=None):
    return subprocess.run(["git", "-C", str(CHECKOUT), *args], capture_output=True, text=True,
                          env={**os.environ, **(env or {})})


def take_update_lock():
    """Block until no `hermes update` holds the checkout lock; return the held fd."""
    common = git("rev-parse", "--git-common-dir").stdout.strip()
    path = (CHECKOUT / common / "hermes-update.lock").resolve()
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if time.monotonic() > deadline:
                raise SystemExit(f"hermes-patches: gave up waiting for {path}")
            time.sleep(2)


def head_contains(patch: Path) -> bool:
    """True when the patch reverse-applies to HEAD itself, i.e. upstream already has it."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        git("read-tree", "HEAD", env=env)
        return git("apply", "--cached", "--reverse", "--check", str(patch), env=env).returncode == 0


def patch_state(entry: dict) -> tuple[str, str]:
    patch = PATCH_DIR / entry["file"]
    marker = entry["needed_while"]
    upstream = git("show", f"HEAD:{marker['path']}").stdout
    changed = marker["text"] not in upstream

    if head_contains(patch):
        return "upstream_has_it", ""
    if git("apply", "--reverse", "--check", str(patch)).returncode == 0:
        return ("upstream_changed" if changed else "applied"), ""
    attempt = git("apply", str(patch))
    if attempt.returncode == 0:
        return ("upstream_changed" if changed else "applied_now"), ""
    return "conflict", "; ".join(attempt.stderr.split("\n")).strip("; ")


def main() -> int:
    if not (CHECKOUT / ".git").exists():
        print(f"hermes-patches: no git checkout at {CHECKOUT}; skipping")
        return 0
    entries = json.loads((PATCH_DIR / "patches.json").read_text())

    lock = take_update_lock()
    try:
        for entry in entries:
            state, detail = patch_state(entry)
            print(f"hermes-patches: {entry['name']}: {state}" + (f" ({detail})" if detail else ""))
            if state in NEEDS_ATTENTION:
                print(f"WARNING: Hermes patch {entry['name']}: {MESSAGES[state]}", file=sys.stderr)
    finally:
        os.close(lock)
    return 0


if __name__ == "__main__":
    sys.exit(main())
