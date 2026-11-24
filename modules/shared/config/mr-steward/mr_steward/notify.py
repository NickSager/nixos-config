"""macOS notifications for the check, so a clean review reaches Nick."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Protocol


class Notifier(Protocol):
    def notify(self, title: str, subtitle: str, message: str, url: str) -> bool: ...


def _applescript_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


@dataclass(frozen=True)
class MacNotifier:
    """Prefer terminal-notifier, whose notification opens the MR on click.

    macOS only lets it post once it is allowed under System Settings >
    Notifications, so fall back to AppleScript's notification, which works
    without setup but cannot open a link.
    """

    terminal_notifier: str | None = None
    osascript: str = "/usr/bin/osascript"

    def notify(self, title: str, subtitle: str, message: str, url: str) -> bool:
        if self.terminal_notifier and _ok([self.terminal_notifier, "-title", title, "-subtitle", subtitle,
                                           "-message", message, "-open", url, "-group", url]):
            return True
        script = (f"display notification {_applescript_string(message)} "
                  f"with title {_applescript_string(title)} subtitle {_applescript_string(subtitle)}")
        return _ok([self.osascript, "-e", script])


def _ok(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
