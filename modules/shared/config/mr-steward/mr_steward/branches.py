"""Removing the steward's own branches and worktrees once their card is finished.

Hermes removes a finished card's worktree only when it is clean and fully pushed,
and deletes only its auto-named `wt/<task>` branches, so every `mr-steward/*`
branch outlives its card. This module decides, per local `mr-steward/*` branch,
whether anything still needs it, and removes the worktree and branch when not.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

PREFIX = "mr-steward/"
# mr-steward/<repo slug>-review-<iid>, or mr-steward/<repo slug>-<iid>-<round|sync|ci tag>
REVIEW_BRANCH = re.compile(r"^mr-steward/(?P<slug>.+)-review-(?P<iid>\d+)$")
WORK_BRANCH = re.compile(r"^mr-steward/(?P<slug>.+?)-(?P<iid>\d+)-.+$")
REVIEW_REF = re.compile(r"^refs/mr-steward/review-(?P<iid>\d+)$")


@dataclass(frozen=True)
class LocalBranch:
    name: str
    worktree: str | None  # path of the linked worktree it is checked out in, if any
    in_main_checkout: bool = False  # checked out in the repo's primary checkout


@dataclass(frozen=True)
class Owner:
    """What the branch name says it belongs to."""
    slug: str
    iid: int
    review: bool  # a throwaway checkout of someone else's MR; never holds Nick's work


def owner(branch: str) -> Owner | None:
    if m := REVIEW_BRANCH.match(branch):
        return Owner(m["slug"], int(m["iid"]), True)
    if m := WORK_BRANCH.match(branch):
        return Owner(m["slug"], int(m["iid"]), False)
    return None


class Repo(Protocol):
    root: str

    def branches(self) -> list[LocalBranch]: ...
    def review_refs(self) -> list[str]: ...
    def is_dirty(self, worktree: str) -> bool: ...
    def unpushed(self, branch: str) -> int: ...
    def unlanded(self, branch: str, upstream: str) -> int | None: ...
    def bundle(self, branch: str, dest: Path) -> bool: ...
    def remove_worktree(self, worktree: str) -> bool: ...
    def delete_branch(self, branch: str) -> bool: ...
    def delete_ref(self, ref: str) -> bool: ...


@dataclass(frozen=True)
class Verdict:
    remove: bool
    why: str
    bundle: bool = False  # save the unpushed commits before deleting


def decide(branch: LocalBranch, owner_: Owner | None, live: bool, dirty: bool, unpushed: int,
           unlanded: int | None, mr_state: str | None) -> Verdict:
    """Whether a steward branch can go. Every doubt keeps it.

    live: an open card names this branch or works in its worktree.
    unpushed: commits not reachable from any remote-tracking ref.
    unlanded: of those, commits whose change is not on origin/<MR source> (git cherry); None if unknown.
    mr_state: the MR's GitLab state, None if unknown.
    """
    if live:
        return Verdict(False, "an open card uses it")
    if branch.in_main_checkout:
        return Verdict(False, "checked out in the primary checkout")
    if dirty:
        return Verdict(False, "its worktree has uncommitted changes")
    if unpushed == 0:
        return Verdict(True, "card finished, every commit is on the remote")
    if owner_ is not None and owner_.review:
        return Verdict(True, "review checkout, card finished")
    if unlanded == 0:
        return Verdict(True, "card finished, its commits landed on the MR branch")
    if mr_state in ("merged", "closed"):
        return Verdict(True, f"MR {mr_state}; {unpushed} unpushed commit(s) saved to a bundle", bundle=True)
    return Verdict(False, f"{unpushed} unpushed commit(s) and the MR is still open")


# ── Git over the command line ───────────────────────────────────────────────


@dataclass
class GitRepo:
    root: str
    git: str = "git"

    def _run(self, *args: str, cwd: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([self.git, "-C", cwd or self.root, *args], capture_output=True, text=True)

    def _out(self, *args: str, cwd: str | None = None) -> str | None:
        r = self._run(*args, cwd=cwd)
        return r.stdout if r.returncode == 0 else None

    @staticmethod
    def containing(path: str, git: str = "git") -> "GitRepo | None":
        """The primary checkout of the repo that `path` (any worktree) belongs to."""
        if not Path(path).is_dir():
            return None
        r = subprocess.run([git, "-C", path, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                           capture_output=True, text=True)
        common = Path(r.stdout.strip()) if r.returncode == 0 else None
        if common is None or common.name != ".git":
            return None  # a bare or unusual layout: never guess
        return GitRepo(str(common.parent.resolve()), git)

    def branches(self) -> list[LocalBranch]:
        self._run("worktree", "prune")  # forget worktrees whose folder is gone
        checked_out: dict[str, str] = {}
        path = None
        for line in (self._out("worktree", "list", "--porcelain") or "").splitlines():
            if line.startswith("worktree "):
                path = line.split(" ", 1)[1]
            elif line.startswith("branch refs/heads/") and path:
                checked_out[line.removeprefix("branch refs/heads/")] = path
        names = (self._out("for-each-ref", "--format=%(refname:short)", f"refs/heads/{PREFIX}") or "").split()
        main = str(Path(self.root).resolve())
        out = []
        for name in names:
            wt = checked_out.get(name)
            is_main = wt is not None and str(Path(wt).resolve()) == main
            out.append(LocalBranch(name, None if is_main else wt, is_main))
        return out

    def review_refs(self) -> list[str]:
        return (self._out("for-each-ref", "--format=%(refname)", "refs/mr-steward/") or "").split()

    def is_dirty(self, worktree: str) -> bool:
        out = self._out("status", "--porcelain", cwd=worktree)
        return out is None or bool(out.strip())

    def unpushed(self, branch: str) -> int:
        out = self._out("rev-list", "--count", f"refs/heads/{branch}", "--not", "--remotes")
        return int(out) if out and out.strip().isdigit() else 1 << 30  # unknown counts as unpushed

    def unlanded(self, branch: str, upstream: str) -> int | None:
        ref = f"refs/remotes/origin/{upstream}"
        if self._out("rev-parse", "--verify", "--quiet", ref) is None:
            return None
        out = self._out("cherry", ref, f"refs/heads/{branch}")
        return None if out is None else sum(1 for line in out.splitlines() if line.startswith("+"))

    def bundle(self, branch: str, dest: Path) -> bool:
        dest.parent.mkdir(parents=True, exist_ok=True)
        return self._run("bundle", "create", str(dest), f"refs/heads/{branch}", "--not", "--remotes").returncode == 0

    def remove_worktree(self, worktree: str) -> bool:
        # No --force: git refuses a worktree that became dirty since we looked.
        return self._run("worktree", "remove", worktree).returncode == 0

    def delete_branch(self, branch: str) -> bool:
        # -D: the decision above already proved the commits are pushed, landed or bundled.
        return self._run("branch", "-D", branch).returncode == 0

    def delete_ref(self, ref: str) -> bool:
        return self._run("update-ref", "-d", ref).returncode == 0
