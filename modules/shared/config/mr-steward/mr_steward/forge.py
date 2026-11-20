"""Forge adapters: the questions the check asks a code host.

The check depends only on `Forge`. GitLab answers through `glab api`; a
GitHub adapter would implement the same methods.
"""

from __future__ import annotations

import json
import subprocess
import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable, Protocol


@dataclass(frozen=True)
class MergeRequest:
    project: str  # full path, e.g. "beacon-ecm/qxo-monorepo"
    iid: int
    title: str
    source_branch: str
    target_branch: str
    web_url: str
    author: str
    state: str  # opened | merged | closed | locked
    sha: str = ""  # head commit

    @property
    def ref(self) -> str:
        return f"{self.project}!{self.iid}"


@dataclass(frozen=True)
class Note:
    id: int
    author: str
    body: str
    created_at: float  # epoch seconds
    system: bool


@dataclass(frozen=True)
class Thread:
    id: str
    resolvable: bool
    resolved: bool
    notes: tuple[Note, ...]

    def last_human_note(self) -> Note | None:
        human = [n for n in self.notes if not n.system]
        return human[-1] if human else None


class Forge(Protocol):
    def my_open_mrs(self) -> list[MergeRequest]: ...
    def mrs_awaiting_my_review(self) -> list[MergeRequest]: ...
    def get_mr(self, project: str, iid: int) -> MergeRequest: ...
    def threads(self, mr: MergeRequest) -> list[Thread]: ...
    def push_times(self, mr: MergeRequest) -> list[float]: ...


def _epoch(stamp: str) -> float:
    from datetime import datetime

    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def _mr(raw: dict) -> MergeRequest:
    full = raw["references"]["full"]
    return MergeRequest(
        project=full.rsplit("!", 1)[0],
        iid=int(raw["iid"]),
        title=raw["title"],
        source_branch=raw["source_branch"],
        target_branch=raw["target_branch"],
        web_url=raw["web_url"],
        author=raw["author"]["username"],
        state=raw["state"],
        sha=raw.get("sha") or "",
    )


def _note(raw: dict) -> Note:
    return Note(
        id=int(raw["id"]),
        author=raw["author"]["username"],
        body=raw.get("body") or "",
        created_at=_epoch(raw["created_at"]),
        system=bool(raw.get("system")),
    )


def _concat_json(out: str) -> object:
    """`glab api --paginate` prints one JSON document per page; join list pages."""
    decoder = json.JSONDecoder()
    docs, i, text = [], 0, out.strip()
    while i < len(text):
        doc, i = decoder.raw_decode(text, i)
        docs.append(doc)
        while i < len(text) and text[i].isspace():
            i += 1
    if len(docs) == 1:
        return docs[0]
    return [item for doc in docs for item in doc]


Runner = Callable[[str], Any]


class GitLab:
    """`Forge` over `glab api`. `run` takes an API path and returns parsed JSON."""

    def __init__(self, user: str, run: Runner):
        self.user = user
        self._run = run

    @classmethod
    def with_glab(cls, user: str, glab: str) -> "GitLab":
        def run(path: str) -> object:
            out = subprocess.run(
                [glab, "api", "--paginate", path],
                check=True, capture_output=True, text=True,
            ).stdout
            return _concat_json(out)

        return cls(user, run)

    @staticmethod
    def _proj(project: str) -> str:
        return urllib.parse.quote(project, safe="")

    def my_open_mrs(self) -> list[MergeRequest]:
        raw = self._run(f"merge_requests?author_username={self.user}&state=opened&scope=all&per_page=100")
        return [_mr(m) for m in raw]

    def mrs_awaiting_my_review(self) -> list[MergeRequest]:
        raw = self._run(f"merge_requests?reviewer_username={self.user}&state=opened&scope=all&per_page=100")
        return [_mr(m) for m in raw if m["author"]["username"] != self.user]

    def get_mr(self, project: str, iid: int) -> MergeRequest:
        return _mr(self._run(f"projects/{self._proj(project)}/merge_requests/{iid}"))

    def threads(self, mr: MergeRequest) -> list[Thread]:
        raw = self._run(f"projects/{self._proj(mr.project)}/merge_requests/{mr.iid}/discussions?per_page=100")
        out = []
        for d in raw:
            notes = tuple(_note(n) for n in d.get("notes", []))
            resolvable = any(n.get("resolvable") for n in d.get("notes", []))
            resolved = resolvable and all(n.get("resolved") for n in d["notes"] if n.get("resolvable"))
            out.append(Thread(id=d["id"], resolvable=resolvable, resolved=resolved, notes=notes))
        return out

    def push_times(self, mr: MergeRequest) -> list[float]:
        raw = self._run(f"projects/{self._proj(mr.project)}/merge_requests/{mr.iid}/versions?per_page=100")
        return [_epoch(v["created_at"]) for v in raw]
