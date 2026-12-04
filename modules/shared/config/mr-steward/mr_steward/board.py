"""The Hermes Kanban board as the check sees it, over the `hermes kanban` CLI."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from typing import Protocol

# Archived cards are listed too, so a finished review stays finished after archiving.
OPEN_STATUSES = frozenset({"todo", "ready", "running", "review", "blocked", "scheduled", "triage"})


@dataclass(frozen=True)
class Card:
    id: str
    title: str
    body: str
    status: str
    branch: str | None = None  # the branch Hermes created the card's worktree on
    workspace: str | None = None  # the folder the card's worker runs in

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES


@dataclass(frozen=True)
class NewCard:
    title: str
    body: str
    assignee: str | None  # None: nobody works it (a question for Nick)
    idempotency_key: str
    skills: tuple[str, ...] = ("mr-steward",)
    parents: tuple[str, ...] = ()
    project: str | None = None  # Hermes project slug; None means a scratch workspace
    branch: str | None = None
    blocked: bool = False  # create straight into Blocked: a question for Nick, no worker run


def _card(task: dict) -> Card:
    return Card(task["id"], task["title"], task.get("body") or "", task["status"],
                task.get("branch_name"), task.get("workspace_path"))


class Board(Protocol):
    def cards(self, board: str) -> list[Card]: ...
    def card(self, board: str, card_id: str) -> Card | None: ...
    def parked_at(self, board: str, card_id: str) -> float | None: ...
    def create(self, board: str, card: NewCard) -> str: ...
    def unblock(self, board: str, card_id: str, reason: str) -> None: ...
    def schedule(self, board: str, card_id: str, reason: str) -> None: ...
    def complete(self, board: str, card_id: str, summary: str) -> bool: ...
    def last_block(self, board: str, card_id: str) -> tuple[float, str] | None: ...
    def last_schedule(self, board: str, card_id: str) -> tuple[float, str] | None: ...
    def last_comment_at(self, board: str, card_id: str, prefix: str) -> float | None: ...
    def comment_bodies(self, board: str, card_id: str) -> list[str]: ...
    def comment(self, board: str, card_id: str, text: str) -> None: ...
    def refresh(self) -> None: ...


@dataclass
class HermesBoard:
    hermes: str = "hermes"
    _cache: dict[str, list[Card]] = field(default_factory=dict)

    def _run(self, board: str, *args: str, stdin: str | None = None) -> str:
        return subprocess.run(
            [self.hermes, "kanban", "--board", board, *args],
            input=stdin, check=True, capture_output=True, text=True,
        ).stdout

    def cards(self, board: str) -> list[Card]:
        if board not in self._cache:
            raw = json.loads(self._run(board, "list", "--archived", "--json"))
            self._cache[board] = [_card(t) for t in raw]
        return self._cache[board]

    def card(self, board: str, card_id: str) -> Card | None:
        """One card by id. Uses `show`, which only reads: a Kanban worker's shell may not write
        the board, and `list` writes before it lists (it moves cards whose parents finished to Ready)."""
        try:
            t = self._show(board, card_id)["task"]
        except subprocess.CalledProcessError:
            return None
        return _card(t)

    def _show(self, board: str, card_id: str) -> dict:
        return json.loads(self._run(board, "show", card_id, "--json"))

    def parked_at(self, board: str, card_id: str) -> float | None:
        stamps = [e["created_at"] for e in self._show(board, card_id).get("events", []) if e.get("kind") == "scheduled"]
        return float(max(stamps)) if stamps else None

    def last_block(self, board: str, card_id: str) -> tuple[float, str] | None:
        return self._last_event(board, card_id, "blocked")

    def last_schedule(self, board: str, card_id: str) -> tuple[float, str] | None:
        return self._last_event(board, card_id, "scheduled")

    def _last_event(self, board: str, card_id: str, kind: str) -> tuple[float, str] | None:
        """Time and reason of the card's latest event of this kind."""
        events = [e for e in self._show(board, card_id).get("events", []) if e.get("kind") == kind]
        if not events:
            return None
        latest = max(events, key=lambda e: e["created_at"])
        return float(latest["created_at"]), (latest.get("payload") or {}).get("reason") or ""

    def last_comment_at(self, board: str, card_id: str, prefix: str) -> float | None:
        stamps = [c["created_at"] for c in self._show(board, card_id).get("comments", [])
                  if (c.get("body") or "").startswith(prefix)]
        return float(max(stamps)) if stamps else None

    def comment_bodies(self, board: str, card_id: str) -> list[str]:
        """Card comments, oldest first."""
        comments = sorted(self._show(board, card_id).get("comments", []), key=lambda c: c["created_at"])
        return [c.get("body") or "" for c in comments]

    def comment(self, board: str, card_id: str, text: str) -> None:
        self._run(board, "comment", card_id, text)

    def schedule(self, board: str, card_id: str, reason: str) -> None:
        self._run(board, "schedule", card_id, reason)

    def refresh(self) -> None:
        self._cache.clear()

    def create(self, board: str, card: NewCard) -> str:
        args = ["create", card.title, "--body-file", "-", "--idempotency-key", card.idempotency_key, "--json"]
        if card.assignee:
            args += ["--assignee", card.assignee]
        for skill in card.skills:
            args += ["--skill", skill]
        for parent in card.parents:
            args += ["--parent", parent]
        if card.project:
            args += ["--workspace", "worktree", "--project", card.project]
            if card.branch:
                args += ["--branch", card.branch]
        else:
            args += ["--workspace", "scratch"]
        if card.blocked:
            args += ["--initial-status", "blocked"]
        created = json.loads(self._run(board, *args, stdin=card.body))
        self._cache.pop(board, None)
        return created["id"]

    def unblock(self, board: str, card_id: str, reason: str) -> None:
        self._run(board, "unblock", card_id, "--reason", reason)
        self._cache.pop(board, None)

    def complete(self, board: str, card_id: str, summary: str) -> bool:
        try:
            self._run(board, "complete", card_id, "--summary", summary)
        except subprocess.CalledProcessError:
            return False
        finally:
            self._cache.pop(board, None)
        return True
