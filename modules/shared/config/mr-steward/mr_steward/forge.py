"""Forge adapters: the questions the check asks a code host.

The check depends only on `Forge`. GitLab answers through `glab api`; a
GitHub adapter would implement the same methods.
"""

from __future__ import annotations

import json
import re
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
    gid: int = 0  # instance-wide id, used by MR dependencies
    draft: bool = False
    landed_sha: str = ""  # the commit a merged MR put on its target (squash or merge commit)
    has_conflicts: bool = False  # GitLab can't merge the source into the target cleanly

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


@dataclass(frozen=True)
class Pipeline:
    id: int
    status: str  # success | failed | running | pending | canceled | skipped | ...
    sha: str
    ref: str
    web_url: str
    created_at: float = 0.0

    @property
    def merge_train(self) -> bool:
        return self.ref.endswith("/train")


@dataclass(frozen=True)
class Job:
    id: int
    name: str
    stage: str
    web_url: str


@dataclass(frozen=True)
class OwnerRule:
    """One code-owner section of an MR's approval state."""
    pattern: str
    approvers: tuple[tuple[int, str], ...]  # (user id, username)


class Forge(Protocol):
    def my_open_mrs(self) -> list[MergeRequest]: ...
    def mrs_awaiting_my_review(self) -> list[MergeRequest]: ...
    def get_mr(self, project: str, iid: int) -> MergeRequest: ...
    def threads(self, mr: MergeRequest) -> list[Thread]: ...
    def push_times(self, mr: MergeRequest) -> list[float]: ...
    def head_pushed_at(self, mr: MergeRequest) -> float: ...
    def branch_head(self, project: str, branch: str) -> str | None: ...
    def behind(self, project: str, branch: str, target: str) -> int: ...
    def merged_mr_for_branch(self, project: str, branch: str) -> MergeRequest | None: ...
    def open_mr_for_branch(self, project: str, branch: str) -> MergeRequest | None: ...
    def contains(self, project: str, branch: str, sha: str) -> bool: ...
    def removed_reviewers(self, mr: MergeRequest) -> set[str]: ...
    def head_pipeline(self, mr: MergeRequest) -> Pipeline | None: ...
    def latest_pipeline(self, mr: MergeRequest) -> Pipeline | None: ...
    def failed_jobs(self, project: str, pipeline: Pipeline) -> list[Job]: ...
    def blocker_gids(self, mr: MergeRequest) -> set[int]: ...
    def owner_rules(self, mr: MergeRequest) -> list[OwnerRule]: ...
    def reviewers(self, mr: MergeRequest) -> list[tuple[int, str]]: ...
    def add_blocker(self, mr: MergeRequest, blocking_gid: int) -> None: ...
    def set_reviewers(self, mr: MergeRequest, user_ids: list[int]) -> None: ...
    def retarget(self, mr: MergeRequest, target: str) -> None: ...
    def approved_by(self, mr: MergeRequest) -> list[str]: ...
    def resolve(self, mr: MergeRequest, thread_id: str) -> None: ...
    def reply(self, mr: MergeRequest, thread_id: str, body: str) -> None: ...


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
        gid=int(raw.get("id") or 0),
        draft=bool(raw.get("draft") or raw.get("work_in_progress")),
        landed_sha=raw.get("squash_commit_sha") or raw.get("merge_commit_sha") or "",
        has_conflicts=bool(raw.get("has_conflicts")),
    )


def _note(raw: dict) -> Note:
    return Note(
        id=int(raw["id"]),
        author=raw["author"]["username"],
        body=raw.get("body") or "",
        created_at=_epoch(raw["created_at"]),
        system=bool(raw.get("system")),
    )


def _pipeline(p: dict | None) -> Pipeline | None:
    if not p:
        return None
    return Pipeline(int(p["id"]), p["status"], p.get("sha") or "", p.get("ref") or "", p.get("web_url") or "",
                    _epoch(p["created_at"]) if p.get("created_at") else 0.0)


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


REMOVED = "removed review request for"  # GitLab system note, then one or more @names
MENTION = re.compile(r"@([\w.\-]+)")

Runner = Callable[..., Any]  # run(path, method="GET", fields=[(name, str | list)]) -> parsed JSON


class GitLab:
    """`Forge` over `glab api`. `run` takes an API path and returns parsed JSON."""

    def __init__(self, user: str, run: Runner):
        self.user = user
        self._run = run

    @classmethod
    def with_glab(cls, user: str, glab: str) -> "GitLab":
        def run(path: str, method: str = "GET", fields: list[tuple[str, str]] | None = None,
                paginate: bool = True) -> object:
            if method == "GET":
                cmd = [glab, "api", *(["--paginate"] if paginate else []), path]
            else:
                cmd = [glab, "api", "--method", method, path]
                for k, v in fields or []:
                    # A list goes as a JSON array (`-F`); glab sends `-f` values as plain strings.
                    cmd += ["-F", f"{k}={json.dumps(v)}"] if isinstance(v, list) else ["-f", f"{k}={v}"]
            out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
            return _concat_json(out) if out.strip() else None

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

    # Stacks, pipelines and reviewers

    def _mrp(self, mr: MergeRequest) -> str:
        return f"projects/{self._proj(mr.project)}/merge_requests/{mr.iid}"

    def head_pushed_at(self, mr: MergeRequest) -> float:
        """When the current head first appeared. A retarget adds a version with the same head, so skip those."""
        raw = self._run(f"{self._mrp(mr)}/versions?per_page=100")
        if not raw:
            return 0.0
        head = max(raw, key=lambda v: int(v.get("id") or 0)).get("head_commit_sha")
        same = [_epoch(v["created_at"]) for v in raw if v.get("head_commit_sha") == head]
        return min(same)

    def branch_head(self, project: str, branch: str) -> str | None:
        try:
            raw = self._run(f"projects/{self._proj(project)}/repository/branches/{urllib.parse.quote(branch, safe='')}")
        except subprocess.CalledProcessError:
            return None  # 404: the branch is gone
        return raw["commit"]["id"]

    def behind(self, project: str, branch: str, target: str) -> int:
        """Commits on `target` that `branch` doesn't have."""
        q = urllib.parse.urlencode({"from": branch, "to": target})
        return len(self._run(f"projects/{self._proj(project)}/repository/compare?{q}")["commits"])

    def merged_mr_for_branch(self, project: str, branch: str) -> MergeRequest | None:
        q = urllib.parse.urlencode({"source_branch": branch, "state": "merged", "per_page": 1})
        raw = self._run(f"projects/{self._proj(project)}/merge_requests?{q}", paginate=False)
        return _mr(raw[0]) if raw else None

    def open_mr_for_branch(self, project: str, branch: str) -> MergeRequest | None:
        """The open MR (any author) whose source is `branch`: the owner of a stacked MR's target."""
        q = urllib.parse.urlencode({"source_branch": branch, "state": "opened", "per_page": 1})
        raw = self._run(f"projects/{self._proj(project)}/merge_requests?{q}", paginate=False)
        return _mr(raw[0]) if raw else None

    def contains(self, project: str, branch: str, sha: str) -> bool:
        return self.behind(project, branch, sha) == 0

    def removed_reviewers(self, mr: MergeRequest) -> set[str]:
        """Usernames someone took off the MR's reviewers; the check never asks them again."""
        notes = [n.body for t in self.threads(mr) for n in t.notes if n.system]
        return {u for body in notes if body.startswith(REMOVED) for u in MENTION.findall(body)}

    def head_pipeline(self, mr: MergeRequest) -> Pipeline | None:
        """GitLab's pipeline for the MR's current head. Merged-results pipelines carry the merge
        commit's SHA, not the head's, so this is the only reliable 'is the head green' answer."""
        return _pipeline(self._run(self._mrp(mr)).get("head_pipeline"))

    def latest_pipeline(self, mr: MergeRequest) -> Pipeline | None:
        """Newest pipeline of any kind for the MR, merge-train pipelines included."""
        raw = self._run(f"{self._mrp(mr)}/pipelines?per_page=1", paginate=False)
        return _pipeline(raw[0]) if raw else None

    def failed_jobs(self, project: str, pipeline: Pipeline) -> list[Job]:
        raw = self._run(f"projects/{self._proj(project)}/pipelines/{pipeline.id}/jobs?scope%5B%5D=failed&per_page=100")
        return [Job(int(j["id"]), j["name"], j.get("stage") or "", j.get("web_url") or "") for j in raw]

    def blocker_gids(self, mr: MergeRequest) -> set[int]:
        raw = self._run(f"{self._mrp(mr)}/blocks")
        return {int(b["blocking_merge_request"]["id"]) for b in raw or []}

    def owner_rules(self, mr: MergeRequest) -> list[OwnerRule]:
        raw = self._run(f"{self._mrp(mr)}/approval_state")
        return [
            OwnerRule(r["name"], tuple((int(u["id"]), u["username"]) for u in r.get("eligible_approvers") or []))
            for r in raw.get("rules", []) if r.get("rule_type") == "code_owner"
        ]

    def reviewers(self, mr: MergeRequest) -> list[tuple[int, str]]:
        raw = self._run(self._mrp(mr))
        return [(int(u["id"]), u["username"]) for u in raw.get("reviewers") or []]

    def add_blocker(self, mr: MergeRequest, blocking_gid: int) -> None:
        self._run(f"{self._mrp(mr)}/blocks?blocking_merge_request_id={blocking_gid}", method="POST")

    def set_reviewers(self, mr: MergeRequest, user_ids: list[int]) -> None:
        self._run(self._mrp(mr), method="PUT", fields=[("reviewer_ids", list(user_ids))])

    def retarget(self, mr: MergeRequest, target: str) -> None:
        self._run(self._mrp(mr), method="PUT", fields=[("target_branch", target)])

    def approved_by(self, mr: MergeRequest) -> list[str]:
        """Who has approved the MR's current head. A push resets these."""
        raw = self._run(f"{self._mrp(mr)}/approvals", paginate=False) or {}
        return [a["user"]["username"] for a in raw.get("approved_by") or []]

    def resolve(self, mr: MergeRequest, thread_id: str) -> None:
        self._run(f"{self._mrp(mr)}/discussions/{thread_id}", method="PUT", fields=[("resolved", "true")])

    def reply(self, mr: MergeRequest, thread_id: str, body: str) -> None:
        self._run(f"{self._mrp(mr)}/discussions/{thread_id}/notes", method="POST", fields=[("body", body)])
