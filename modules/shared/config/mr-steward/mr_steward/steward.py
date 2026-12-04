"""One pass of the MR steward check.

Reads the forge and the board, then creates, releases or completes cards.
It keeps no state of its own: every decision comes from what GitLab and the
board say right now, and cards are found again by the marker in their body.
"""

from __future__ import annotations

import fnmatch
import json
import re
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from .board import Board, Card, NewCard
from .branches import REVIEW_REF, LocalBranch, Repo, decide, owner
from .forge import Forge, MergeRequest, OwnerRule, Pipeline, Thread
from .notify import Notifier
from .publish import DEFERRED, deferred_followup, followup_key, latest_plan

JIRA_KEY = re.compile(r"\b([A-Z][A-Z0-9]+)-(\d+)\b")


# ── Settings ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Route:
    board: str
    implementer: str
    reviewer: str
    project: str | None  # Hermes project slug for worktrees in this repo
    team: tuple[str, ...] = ()  # GitLab usernames asked to review first


@dataclass(frozen=True)
class Settings:
    user: str
    default: dict
    glab: str = "glab"
    git: str = "git"
    jira_projects: dict = field(default_factory=dict)
    repos: dict = field(default_factory=dict)  # repo path -> {board: hermes project slug}
    ignore: frozenset = frozenset()  # MR refs ("group/repo!123") the check leaves alone
    terminal_notifier: str | None = None
    # Code-owner path pattern -> usernames to ask, for sections the project team doesn't own.
    path_reviewers: dict = field(default_factory=dict)
    # repo path -> [{"glob": ..., "command": ...}]: generated files a sync may regenerate on conflict.
    generated: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "Settings":
        raw = json.loads(path.read_text())
        return cls(
            user=raw["gitlab_user"],
            glab=raw.get("glab", "glab"),
            git=raw.get("git", "git"),
            default=raw["default"],
            jira_projects=raw.get("jira_projects", {}),
            repos=raw.get("repos", {}),
            ignore=frozenset(raw.get("ignore", [])),
            terminal_notifier=raw.get("terminal_notifier"),
            path_reviewers=raw.get("path_reviewers", {}),
            generated=raw.get("generated", {}),
        )

    def route(self, mr: MergeRequest) -> Route:
        key = jira_key(mr)
        cfg = {**self.default, **(self.jira_projects.get(key.split("-")[0], {}) if key else {})}
        board = cfg["board"]
        return Route(board, cfg["implementer"], cfg["reviewer"], self.repos.get(mr.project, {}).get(board),
                     tuple(cfg.get("team", ())))

    def boards(self) -> list[str]:
        names = [self.default["board"]] + [p.get("board", self.default["board"]) for p in self.jira_projects.values()]
        return list(dict.fromkeys(names))


def repo_slug(project: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", project.split("/")[-1].lower()).strip("-")


def slug(mr: MergeRequest) -> str:
    return repo_slug(mr.project)


def jira_key(mr: MergeRequest) -> str | None:
    for text in (mr.source_branch, mr.title):
        m = JIRA_KEY.search(text)
        if m:
            return f"{m.group(1)}-{m.group(2)}"
    return None


# ── Card markers ────────────────────────────────────────────────────────────

REVIEW_MARK = "<!-- mr-steward:review {ref} -->"
REVIEW_URL = re.compile(r"merge request for Nick: (\S+)")
READY_REASON = "Ready for Nick's review"  # the reviewer blocks a clean review card with this reason
FINDINGS_REASON = "Waiting on author"  # the reviewer parks a card it posted findings on with this reason
APPROVED_REASON = "Approved by Nick; watching for new pushes"  # an approved review card waits here until merge
DECISION = "decision needed"  # a findings verdict that also asks Nick to decide something starts with this
NOTIFIED = "mr-steward notified Nick"  # card comment that records the notification
ROUND_MARK = "<!-- mr-steward:round {ref} n={n} -->"
SYNC_MARK = "<!-- mr-steward:sync {ref} -->"
CI_MARK = "<!-- mr-steward:ci {ref} -->"
REVIEWERS_MARK = "<!-- mr-steward:reviewers {ref} -->"
MARK = re.compile(r"<!-- mr-steward:(review|round|sync|ci|reviewers) (\S+!\d+)(?: n=(\d+))? -->")
# Kinds whose worker pushes to Nick's MR branch: at most one open at a time per MR.
WRITERS = frozenset({"round", "sync", "ci"})
# A round waits until the reviewer has been quiet this long, so one review becomes one round.
QUIET_SECONDS = 30 * 60
# System notes that mean a reviewer submitted their review: no more comments are coming in it.
SUBMITTED = ("requested changes", "approved this merge request")
# "deleted the `old` branch. This merge request now targets the `main` branch" (seen on !11341), or a hand change.
RETARGET = re.compile(r"deleted the `([^`]+)` branch\. This merge request now targets the `([^`]+)` branch"
                      r"|changed target branch from `([^`]+)` to `([^`]+)`")


def is_trunk(branch: str) -> bool:
    return branch == "main" or branch.startswith("release/")


def _marks(card: Card) -> tuple[str, str, int] | None:
    m = MARK.search(card.body)
    return (m.group(1), m.group(2), int(m.group(3) or 0)) if m else None


def review_cards(cards: list[Card], ref: str | None = None) -> list[Card]:
    return [c for c in cards if (mk := _marks(c)) and mk[0] == "review" and (ref is None or mk[1] == ref)]


def verdict_line(reason: str, prefix: str) -> str:
    """The reason's first line after its fixed prefix, without the MR link the notification opens anyway."""
    line = reason.splitlines()[0][len(prefix):] if reason else ""
    line = re.sub(r"https?://\S+", "", line).strip(" :.-")
    return line[:200]


def card_title(card: Card) -> str:
    """The MR title from a review card title like `Review group/repo!5: feat: x`."""
    return card.title.split(": ", 1)[1] if ": " in card.title else card.title


def key_mark(key: str) -> str:
    return f"\n<!-- {key} -->\n"


def has_key(cards: list[Card], key: str) -> bool:
    return any(key_mark(key).strip() in c.body for c in cards)


def writer_busy(cards: list[Card], ref: str) -> Card | None:
    """The open card already pushing to this MR's branch, if any."""
    return next((c for c in cards if c.is_open and (mk := _marks(c)) and mk[0] in WRITERS and mk[1] == ref), None)


def round_cards(cards: list[Card], ref: str) -> list[Card]:
    found = [(mk[2], c) for c in cards if (mk := _marks(c)) and mk[0] == "round" and mk[1] == ref]
    return [c for _, c in sorted(found, key=lambda pair: pair[0])]


# ── Thread rules ────────────────────────────────────────────────────────────


def unanswered(threads: list[Thread], me: str) -> list[Thread]:
    """Threads that need Nick: unresolved diff threads whose last human note
    isn't his, and general (unresolvable) comments posted after his last note."""
    mine = [n.created_at for t in threads for n in t.notes if n.author == me and not n.system]
    my_last = max(mine, default=0.0)
    out = []
    for t in threads:
        last = t.last_human_note()
        if last is None or last.author == me:
            continue
        if t.resolvable and not t.resolved:
            out.append(t)
        elif not t.resolvable and last.created_at > my_last:
            out.append(t)
    return out


def author_active_since(forge: Forge, mr: MergeRequest, me: str, since: float) -> bool:
    if any(stamp > since for stamp in forge.push_times(mr)):
        return True
    return any(
        n.created_at > since and not n.system and n.author == mr.author
        for t in forge.threads(mr) for n in t.notes
    )


# ── Card bodies ─────────────────────────────────────────────────────────────


def review_body(mr: MergeRequest, route: Route) -> str:
    fetch = (
        f"`git fetch origin {mr.target_branch} +refs/merge-requests/{mr.iid}/head:refs/mr-steward/review-{mr.iid}` "
        f"(works for forks too), then `git switch --detach refs/mr-steward/review-{mr.iid}`. This checkout is local only; never push it."
    )
    checkout = (
        f"Your worktree is on the throwaway branch `mr-steward/{slug(mr)}-review-{mr.iid}`. At the start of every run: {fetch}"
        if route.project else
        f"You have a scratch workspace. Clone the repo there once (`glab repo clone {mr.project} repo`), "
        f"then at the start of every run inside it: {fetch}"
    )
    return f"""{REVIEW_MARK.format(ref=mr.ref)}
Review of someone else's merge request for Nick: {mr.web_url}

MR: `{mr.ref}` "{mr.title}" by @{mr.author}, `{mr.source_branch}` into `{mr.target_branch}`.

Follow the **Review card** procedure in the `mr-steward` skill, using `code-review` against `origin/{mr.target_branch}` and `poteto-mode`.

{checkout}

Never push to this branch, never approve, never merge. Nick does the final human review.
"""


def _strip_steps(body: str) -> str:
    """Drop the original card's branch, review and publish paragraphs; the round replaces them."""
    drop = re.compile(r"^\*\*(Branch|Jira|Review|Reviewer[^*]*|Next branch[^*]*|Publish[^*]*)\b[^*]*:?\*\*", re.I)
    out, skipping = [], False
    for line in body.splitlines():
        if re.match(r"^\*\*[^*]+\*\*", line) or line.startswith("#"):
            skipping = bool(drop.match(line))
        if not skipping:
            out.append(line)
    return "\n".join(out)


def round_body(mr: MergeRequest, n: int, threads: list[Thread], route: Route, original: Card | None,
               newest: int = 0) -> str:
    key = jira_key(mr)
    listed = "\n".join(
        f"- Thread `{t.id}` by @{t.notes[0].author}: {t.notes[0].body.strip()[:300]!r}"
        for t in threads
    )
    where = (f"Your worktree is on the round branch `mr-steward/{slug(mr)}-{mr.iid}-n{newest}`."
             if route.project else
             f"You have a scratch workspace. Clone the repo there once: `glab repo clone {mr.project} repo`.")
    checkout = f"""{where}
Round base: the MR head was `{mr.sha}` and the newest unanswered note was `{newest}` when this card was made.
Note IDs only grow, so a note by Nick's account with an ID above `{newest}` was posted after this round began.

At the start of every run, `git fetch origin {mr.source_branch}`. If `git rev-list origin/{mr.source_branch}..HEAD`
is empty (first run, or a retry before any commit), run `git switch -C mr-steward/{slug(mr)}-{mr.iid}-n{newest} origin/{mr.source_branch}`
(never `git reset --hard`: Nick's approval rules block it). Otherwise you
already have round commits: keep them, never reset. Before publishing, bring in the target: {_merge_target(mr)}
Publish with `git push origin "$(git branch --show-current)":{mr.source_branch}`; never force-push."""
    context = ticket_context(mr, original)
    record = (f"comment once on `{key}` in Jira with the threads, commit SHA and verdict"
              if key else "add one top-level MR note with the commit SHA and verdict")
    return f"""{ROUND_MARK.format(ref=mr.ref, n=n)}
Feedback round {n} on Nick's merge request {mr.web_url}

Follow the **Feedback round** procedure in the `mr-steward` skill. These round steps override anything in
the context section at the end.

{checkout}

Threads to address:
{listed}

**Round review:** when ready, post the reply plan as a card comment, then call `kanban_request_review`
with `reviewer="{route.reviewer}"`. The reviewer reviews `origin/{mr.source_branch}..HEAD` only, and re-runs the checks.

**Reviewer, on approval** (idempotently, in this order, then complete the card): push as above; then
`python3 ~/.hermes/scripts/mr-steward-publish.py`, which posts every reply in the latest reply plan, resolves the
threads it marks resolve=yes (it reads this card from
`HERMES_KANBAN_BOARD` and `HERMES_KANBAN_TASK`; pass `--board {route.board} --card <this card's id>` otherwise);
then {record}. If the script exits non-zero, fix what it names and run it again; it skips what is already done.
Never post or resolve threads by hand.

{context}
"""


def ticket_context(mr: MergeRequest, original: Card | None) -> str:
    key = jira_key(mr)
    if original is not None:
        return (
            f"## Context from the original ticket card {original.id}\n\nContext only. Its source of truth, "
            "acceptance criteria, repo rules, checks and conventions apply. Its branch, Jira-status, review, "
            "publish, draft-MR and next-branch steps were removed; the steps above replace them.\n\n"
            + _strip_steps(original.body)
        )
    return (
        "## Ticket context\n\n"
        + (f"Jira: https://becn.atlassian.net/browse/{key}. Read it with the Atlassian MCP before starting.\n"
           if key else "No Jira ticket was found for this MR.\n")
        + "Read the repo's AGENTS.md files for the touched paths and run the checks they name "
          "for every package you touch.\n"
    )


def _worktree(mr: MergeRequest, route: Route, kind: str) -> str:
    if route.project:
        return "Your worktree is set up on the throwaway branch the steps below name."
    return f"You have a scratch workspace. Clone the repo there once: `glab repo clone {mr.project} repo`."


def _merge_target(mr: MergeRequest) -> str:
    """Pre-push step for round and CI cards: one push carries the fix and the sync,
    so approvals reset once and GitLab never sees a conflicting head."""
    return (f"`git fetch origin {mr.target_branch}`; if `git merge-base --is-ancestor origin/{mr.target_branch} HEAD` "
            f"fails, check it merges cleanly with `git merge-tree --write-tree HEAD origin/{mr.target_branch}` "
            f"(non-zero exit means conflicts). Clean: `git merge --no-ff origin/{mr.target_branch}` with the message "
            f"`chore: merge {mr.target_branch} into {mr.source_branch}`, then re-run the checks. Conflicts: do not push; "
            "block the card with the conflicting files (the skill's Sync card rules say which you may resolve).")


def _checkout(mr: MergeRequest, kind: str, tag: str) -> str:
    wt = f"mr-steward/{slug(mr)}-{mr.iid}-{kind}-{tag}"
    return f"""At the start of every run, `git fetch origin {mr.source_branch}`. If `git rev-list origin/{mr.source_branch}..HEAD`
is empty, run `git switch -C {wt} origin/{mr.source_branch}` (never `git reset --hard`). Otherwise keep your commits.
{"" if kind == "sync" else "Before publishing, bring in the target: " + _merge_target(mr) + chr(10)}Publish with a normal `git push origin "$(git branch --show-current)":{mr.source_branch}`; never force-push."""


def sync_body(mr: MergeRequest, target: str, target_sha: str, why: str, route: Route,
              original: Card | None, generated: list[dict], approvers: tuple[str, ...] = ()) -> str:
    hold = (f"""
**Waiting for Nick:** this MR is approved by {', '.join('@' + u for u in approvers)}, and pushing the merge
resets those approvals. The card was created blocked; Nick unblocks it to go ahead.
""" if approvers else "")
    regen = "\n".join(f"- `{g['glob']}`: `{g['command']}`" for g in generated) or "- none configured"
    return f"""{SYNC_MARK.format(ref=mr.ref)}
Sync Nick's merge request {mr.web_url} with `{target}` ({why}).

Follow the **Sync card** procedure in the `mr-steward` skill.
{hold}
{_worktree(mr, route, "sync")}
{_checkout(mr, "sync", target_sha[:10])}
Merge in `origin/{target}` (at `{target_sha}` when this card was made) with the message
`chore: merge {target} into {mr.source_branch} ({why}; {jira_key(mr) or mr.ref})`.
Generated files you may regenerate on a conflict (anything else blocks the card):
- `pnpm-lock.yaml`: take `origin/{target}`'s version, then `pnpm install --lockfile-only`
{regen}

**Reviewer:** `{route.reviewer}` reviews `git show --remerge-diff <merge sha>` (what the merge changed beyond a
clean merge) plus any commits after it in `origin/{mr.source_branch}..HEAD`, re-runs the checks, then pushes as the skill says.

{ticket_context(mr, original)}
"""


def ci_body(mr: MergeRequest, pipeline: Pipeline, jobs: list, route: Route, original: Card | None) -> str:
    where = "the merge train" if pipeline.merge_train else f"head `{mr.sha}`"
    listed = "\n".join(f"- `{j.name}` ({j.stage}) job {j.id}: {j.web_url}" for j in jobs) or "- (no failed jobs listed)"
    return f"""{CI_MARK.format(ref=mr.ref)}
Pipeline {pipeline.id} failed on {where} of Nick's merge request {mr.web_url}
Pipeline: {pipeline.web_url}

Follow the **CI fix card** procedure in the `mr-steward` skill.

{_worktree(mr, route, "ci")}
{_checkout(mr, "ci", str(pipeline.id))}
Failed jobs (read each log with `glab api "projects/{urllib.parse.quote(mr.project, safe='')}/jobs/<id>/trace" | tail -200`):
{listed}

**Reviewer:** `{route.reviewer}` reviews `origin/{mr.source_branch}..HEAD`, re-runs the checks, then pushes as the skill says.

{ticket_context(mr, original)}
"""


def reviewers_body(mr: MergeRequest, suggested: dict[str, str], unresolved: list[OwnerRule]) -> str:
    picks = "\n".join(f"- @{u}: {why}" for u, why in suggested.items()) or "- nobody"
    rows = "\n".join(
        f"- `{r.pattern}`: {', '.join('@' + u for _, u in r.approvers[:12])}"
        + (f" (+{len(r.approvers) - 12} more)" if len(r.approvers) > 12 else "")
        for r in unresolved
    ) or "- none"
    return f"""{REVIEWERS_MARK.format(ref=mr.ref)}
Reviewers for {mr.web_url}: nothing has been requested. Adding a reviewer is Nick's call.

Suggested reviewers (not added):
{picks}

Code-owner sections with no obvious reviewer, and their eligible code owners:
{rows}

A long list of sections usually means the MR's diff against its target grew (for example a stacked
branch that merged a newer `main` than its parent has); fix the diff before asking anyone.

Nick: add whoever you want on GitLab (or nobody), then complete this card.
No worker runs this card, and no worker adds reviewers.
"""


def _real(path: str) -> str:
    return str(Path(path).expanduser().resolve())


# ── The pass ────────────────────────────────────────────────────────────────


@dataclass
class Steward:
    settings: Settings
    forge: Forge
    board: Board
    notifier: Notifier | None = None
    dry_run: bool = False
    actions: list[str] = field(default_factory=list)
    # Opens the git repo a card workspace belongs to; None turns branch removal off.
    repo_at: Callable[[str], Repo | None] | None = None
    bundle_dir: Path | None = None
    clock: Callable[[], float] = time.time

    def _do(self, message: str, effect) -> object:
        self.actions.append(("would " if self.dry_run else "") + message)
        return None if self.dry_run else effect()

    def _create(self, board: str, card: NewCard, message: str) -> None:
        """Create a card; stay silent when the key already maps to an existing card."""
        if self.dry_run:
            self.actions.append("would " + message)
            return
        before = {c.id for c in self.board.cards(board)}
        if self.board.create(board, card) not in before:
            self.actions.append(message)

    def run(self) -> list[str]:
        self.review_requests()
        self.close_finished_reviews()
        self.announce_ready_reviews()
        self.feedback_rounds()
        self.deferred_followups()
        self.stacks()
        self.pipelines()
        self.code_owner_reviewers()
        self.finished_branches()
        return self.actions

    # Reviews of other people's MRs

    def review_requests(self) -> None:
        for mr in self.forge.mrs_awaiting_my_review():
            if mr.ref in self.settings.ignore:
                continue
            route = self.settings.route(mr)
            every = review_cards(self.board.cards(route.board), mr.ref)
            existing = [c for c in every if c.is_open]
            if not every:
                new = NewCard(
                    title=f"Review {mr.ref.split('/')[-1]}: {mr.title}"[:200],
                    body=review_body(mr, route),
                    assignee=route.reviewer,
                    idempotency_key=f"mr-steward:review:{mr.ref}",  # one card for the MR's life
                    project=route.project,
                    branch=f"mr-steward/{slug(mr)}-review-{mr.iid}",
                )
                self._create(route.board, new, f"create review card for {mr.ref} on {route.board}")
                continue
            if not existing:
                continue  # Nick finished the review card; GitLab keeps him as reviewer until merge
            card = existing[0]
            if card.status != "scheduled":
                continue
            parked = self.board.parked_at(route.board, card.id)
            if parked is not None and author_active_since(self.forge, mr, self.settings.user, parked):
                self._do(f"release {card.id} ({mr.ref}): author activity",
                         lambda: self.board.unblock(route.board, card.id, "Author pushed or replied since the last review"))

    def close_finished_reviews(self) -> None:
        awaiting = {mr.ref: mr for mr in self.forge.mrs_awaiting_my_review()}
        for board in self.settings.boards():
            for card in review_cards(self.board.cards(board)):
                marks = _marks(card)
                if marks is None or not card.is_open:
                    continue
                ref = marks[1]
                if ref in awaiting:
                    self._park_approved(board, card, awaiting[ref])
                    continue
                else:
                    project, iid = ref.rsplit("!", 1)
                    mr = self.forge.get_mr(project, int(iid))
                    why = f"MR {mr.state}" if mr.state != "opened" else "review no longer requested"
                if card.status == "triage":
                    self.actions.append(f"{card.id} ({ref}) is in Triage but its {why}; close it by hand")
                elif card.status in ("blocked", "ready"):
                    if self.dry_run or self.board.complete(board, card.id, why):
                        self.actions.append(("would " if self.dry_run else "") + f"complete {card.id} ({ref}): {why}")
                    else:
                        self.actions.append(f"could not complete {card.id} ({ref}): {why}")
                elif card.status == "scheduled":
                    if self.dry_run:
                        self.actions.append(f"would complete {card.id} ({ref}): {why}")
                        continue
                    self.board.unblock(board, card.id, f"{why}; close the card")
                    done = self.board.complete(board, card.id, why)
                    self.actions.append(f"{'complete' if done else 'could not complete'} {card.id} ({ref}): {why}")

    def _park_approved(self, board: str, card: Card, mr: MergeRequest) -> None:
        """Park a review card Nick approved, so the author's next push brings it back for review.

        Completing it would end the watch: a push resets the approval, and Nick often gets more pushes.
        """
        if card.status not in ("blocked", "ready") or self.settings.user not in self.forge.approved_by(mr):
            return
        self._do(f"park {card.id} ({mr.ref}): Nick approved",
                 lambda: self.board.schedule(board, card.id, APPROVED_REASON))

    def announce_ready_reviews(self) -> None:
        """Notify Nick once per review verdict: a clean review ready for him, or findings posted as him.

        The reviewer puts the verdict in the block or schedule reason, which is also the card's
        latest summary, so the notification and the card say the same thing.
        """
        if self.notifier is None:
            return
        for board in self.settings.boards():
            for card in review_cards(self.board.cards(board)):
                verdict = self._verdict(board, card)
                if verdict is None:
                    continue
                at, title, detail = verdict
                told = self.board.last_comment_at(board, card.id, NOTIFIED)
                if told is not None and told >= at:
                    continue
                ref = _marks(card)[1]
                url = (m.group(1) if (m := REVIEW_URL.search(card.body)) else "")
                message = f"announce {card.id} ({ref}): {title}"
                if self.dry_run:
                    self.actions.append("would " + message)
                    continue
                if not self.notifier.notify(title, f"{ref.split('/')[-1]}: {card_title(card)}", detail, url):
                    self.actions.append(f"could not notify for {card.id} ({ref}); will retry next run")
                    continue
                self.board.comment(board, card.id, f"{NOTIFIED}: {title}")
                self.actions.append(message)

    def _verdict(self, board: str, card: Card) -> tuple[float, str, str] | None:
        """(time, notification title, one-line detail) for a review card's latest verdict, if any."""
        if card.status == "blocked":
            block = self.board.last_block(board, card.id)
            if block and block[1].startswith(READY_REASON):
                return block[0], "Review ready for you", verdict_line(block[1], READY_REASON) or "No findings"
        if card.status == "scheduled":
            park = self.board.last_schedule(board, card.id)
            if park and park[1].startswith(FINDINGS_REASON):
                line = verdict_line(park[1], FINDINGS_REASON) or "Findings posted"
                title = "Decision needed from you" if line.lower().startswith(DECISION) else "Changes requested as you"
                return park[0], title, line
        return None

    # Feedback on Nick's MRs

    def feedback_rounds(self) -> None:
        for mr in self.forge.my_open_mrs():
            if mr.ref in self.settings.ignore:
                continue
            threads = self.forge.threads(mr)
            todo = unanswered(threads, self.settings.user)
            if not todo or self._reviewer_still_writing(threads, todo):
                continue
            route = self.settings.route(mr)
            cards = self.board.cards(route.board)
            rounds = round_cards(cards, mr.ref)
            if self._waiting(mr, cards, "feedback round"):
                continue
            n = max((_marks(c)[2] for c in rounds), default=0) + 1
            original = self._original_card(cards, mr)
            linked = [original] if original is not None and original.status == "done" else []
            parents = tuple(c.id for c in linked + rounds[-1:])
            newest = max(note.id for t in todo if (note := t.last_human_note()))
            key = jira_key(mr) or mr.ref.split("/")[-1]
            new = NewCard(
                title=f"{key} {mr.ref.split('/')[-1]} feedback round {n}",
                body=round_body(mr, n, todo, route, original, newest),
                assignee=route.implementer,
                idempotency_key=f"mr-steward:round:{mr.ref}:{n}:{newest}",
                parents=parents,
                project=route.project,
                branch=f"mr-steward/{slug(mr)}-{mr.iid}-n{newest}",
            )
            self._create(route.board, new, f"create feedback round {n} for {mr.ref} on {route.board} ({len(todo)} threads)")

    def deferred_followups(self) -> None:
        """File the blocked follow-up card for a finished round's deferred nits. The round's
        reviewer can't: its shell may not write to the board."""
        for mr in self._mine():
            route = self.settings.route(mr)
            cards = self.board.cards(route.board)
            threads: dict[str, Thread] | None = None
            for card in round_cards(cards, mr.ref):
                key = followup_key(mr.ref, card.id)
                if card.status not in ("done", "archived") or has_key(cards, key):
                    continue
                plan = latest_plan(self.board.comment_bodies(route.board, card.id))
                if plan is None or f"fix={DEFERRED}" not in plan:
                    continue
                if threads is None:
                    threads = {t.id: t for t in self.forge.threads(mr)}
                new = deferred_followup(mr, card.id, plan, threads)
                if new is not None:
                    new = replace(new, body=new.body + key_mark(key))
                    self._create(route.board, new, f"file deferred nits from {card.id} ({mr.ref}) on {route.board}")

    def _reviewer_still_writing(self, threads: list[Thread], todo: list[Thread]) -> bool:
        """True while the newest comment is recent and its author hasn't submitted their review."""
        last = max((n for t in todo if (n := t.last_human_note())), key=lambda n: n.created_at)
        if self.clock() - last.created_at >= QUIET_SECONDS:
            return False
        return not any(n.system and n.author == last.author and n.created_at >= last.created_at - 60
                       and n.body.startswith(SUBMITTED) for t in threads for n in t.notes)

    @staticmethod
    def _original_card(cards: list[Card], mr: MergeRequest) -> Card | None:
        key = jira_key(mr)
        if not key:
            return None
        matches = [c for c in cards if c.title.startswith(f"{key}:") and _marks(c) is None]
        done = [c for c in matches if c.status == "done"]
        return (done or matches or [None])[0]

    # Stacked MRs

    def _mine(self) -> list[MergeRequest]:
        return [mr for mr in self.forge.my_open_mrs() if mr.ref not in self.settings.ignore]

    def _waiting(self, mr: MergeRequest, cards: list[Card], what: str) -> bool:
        """True when another card is pushing to this branch; say so if that card is stuck on Nick."""
        busy = writer_busy(cards, mr.ref)
        kind = {"sync": "sync", "CI fix": "ci", "feedback round": "round"}[what]
        if busy is not None and busy.status in ("blocked", "triage") and _marks(busy)[0] != kind:
            self.actions.append(f"{mr.ref}: {what} waits on {busy.id}, which is {busy.status}")
        return busy is not None

    def stacks(self) -> None:
        """Keep each MR's parent as a merge blocker and its branch in step with its target."""
        for mr in self._mine():
            parent = None if is_trunk(mr.target_branch) else self.forge.open_mr_for_branch(mr.project, mr.target_branch)
            if parent is not None and parent.gid and parent.gid not in self.forge.blocker_gids(mr):
                self._do(f"add {parent.ref} as merge blocker of {mr.ref}",
                         lambda mr=mr, parent=parent: self.forge.add_blocker(mr, parent.gid))
            self._sync(mr, parent)

    def _sync(self, mr: MergeRequest, parent: MergeRequest | None) -> None:
        if is_trunk(mr.target_branch):
            merged = self._unsynced_merged_parent(mr)
            if merged is not None:
                target, why, mark = mr.target_branch, f"its parent {merged.ref} merged", f"parent:{merged.iid}"
            elif mr.has_conflicts:
                target, why, mark = mr.target_branch, f"it conflicts with {mr.target_branch}", ""
            else:
                return
        elif parent is not None:
            if not self.forge.behind(mr.project, mr.source_branch, mr.target_branch):
                return
            target, why, mark = mr.target_branch, f"its parent {parent.ref} has new commits", ""
        else:
            merged = self.forge.merged_mr_for_branch(mr.project, mr.target_branch)
            head = self.forge.branch_head(mr.project, mr.target_branch)
            if merged is None or (head is not None and head != merged.sha):
                self.actions.append(f"{mr.ref} targets {mr.target_branch}, which has no open MR; check it by hand")
                return
            target, why, mark = merged.target_branch, f"its parent {merged.ref} merged", f"parent:{merged.iid}"
            self._do(f"retarget {mr.ref} from {mr.target_branch} to {target}", lambda: self.forge.retarget(mr, target))
            mr = replace(mr, target_branch=target)
        route = self.settings.route(mr)
        cards = self.board.cards(route.board)
        if self._waiting(mr, cards, "sync"):
            return
        head = self.forge.branch_head(mr.project, target)
        if head is None:
            self.actions.append(f"{mr.ref} targets {target}, which no longer exists; check it by hand")
            return
        key = jira_key(mr) or mr.ref.split("/")[-1]
        approvers = tuple(self.forge.approved_by(mr))
        new = NewCard(
            title=f"{key} {mr.ref.split('/')[-1]} sync with {target}",
            body=sync_body(mr, target, head, why, route, self._original_card(cards, mr),
                           self.settings.generated.get(mr.project, []), approvers),
            blocked=bool(approvers),
            assignee=route.implementer,
            # a parent merge is synced once; a parent push once per parent head
            idempotency_key=f"mr-steward:sync:{mr.ref}:{mark or target + ':' + head}",
            project=route.project,
            branch=f"mr-steward/{slug(mr)}-{mr.iid}-sync-{head[:10]}",  # same name the card's checkout uses
        )
        held = f"; blocked for Nick: merging resets approvals by {', '.join(approvers)}" if approvers else ""
        self._create(route.board, new, f"create sync card for {mr.ref} with {target} ({why}{held})")

    def _unsynced_merged_parent(self, mr: MergeRequest) -> MergeRequest | None:
        """A parent that merged into this MR's target and whose landed commit the branch still lacks.
        Judged on content, so a later push or a hand retarget can't hide or fake it."""
        old = {m.group(1) or m.group(3) for t in self.forge.threads(mr) for n in t.notes
               if n.system and (m := RETARGET.search(n.body)) and (m.group(2) or m.group(4)) == mr.target_branch}
        for branch in sorted(old):
            merged = self.forge.merged_mr_for_branch(mr.project, branch)
            if (merged is not None and merged.target_branch == mr.target_branch and merged.landed_sha
                    and not self.forge.contains(mr.project, mr.source_branch, merged.landed_sha)):
                return merged
        return None

    # Pipelines

    def pipelines(self) -> None:
        """A failed pipeline on the MR head, or in the merge train, gets one CI fix card per commit.
        Stale and missing pipelines are reported by the standup, not here."""
        for mr in self._mine():
            pipeline = self._failed_pipeline(mr)
            if pipeline is None:
                continue
            route = self.settings.route(mr)
            cards = self.board.cards(route.board)
            key = f"mr-steward:ci:{mr.ref}:" + (f"train:{pipeline.id}" if pipeline.merge_train else mr.sha)
            if has_key(cards, key) or self._waiting(mr, cards, "CI fix"):
                continue
            jobs = self.forge.failed_jobs(mr.project, pipeline)
            jira = jira_key(mr) or mr.ref.split("/")[-1]
            new = NewCard(
                title=f"{jira} {mr.ref.split('/')[-1]} CI fix: pipeline {pipeline.id}",
                body=ci_body(mr, pipeline, jobs, route, self._original_card(cards, mr)) + key_mark(key),
                assignee=route.implementer,
                idempotency_key=key,
                project=route.project,
                branch=f"mr-steward/{slug(mr)}-{mr.iid}-ci-{pipeline.id}",
            )
            where = "merge train" if pipeline.merge_train else "head"
            self._create(route.board, new, f"create CI fix card for {mr.ref} (pipeline {pipeline.id} failed on {where})")

    def _failed_pipeline(self, mr: MergeRequest) -> Pipeline | None:
        head = self.forge.head_pipeline(mr)
        if head is not None and head.status == "failed":
            return head
        latest = self.forge.latest_pipeline(mr)
        if (latest is not None and latest.merge_train and latest.status == "failed"
                and latest.created_at >= self.forge.head_pushed_at(mr)):
            return latest  # the train ran this head and failed
        return None

    # Reviewers

    def code_owner_reviewers(self) -> None:
        """Suggest reviewers to Nick on a blocked card; never request a review on GitLab.

        The project team comes first, then a configured or sole code owner per section. Anyone
        already reviewing or ever removed from the MR's reviewers is not suggested."""
        for mr in self._mine():
            route = self.settings.route(mr)
            rules = self.forge.owner_rules(mr)
            current = self.forge.reviewers(mr)
            have = {u for _, u in current}
            skip = {self.settings.user, mr.author} | self.forge.removed_reviewers(mr)
            eligible = [(r, names) for r in rules if (names := {u: i for i, u in r.approvers if u not in skip})]
            covered = set(have)
            suggested: dict[str, str] = {}
            team = {u for _, names in eligible for u in names if u in route.team}
            for u in route.team:  # the project team first, whenever any section lets them approve
                if u in team and u not in have:
                    suggested[u] = "project team"
                    covered.add(u)
            unresolved = []
            for r, names in eligible:
                if covered & names.keys():
                    continue
                picks = [u for u in self._configured(r.pattern) if u in names]
                why = "configured for"
                if not picks and len(names) == 1:
                    picks, why = list(names), "sole code owner of"
                if picks:
                    for u in picks:
                        suggested.setdefault(u, f"{why} `{r.pattern}`")
                        covered.add(u)
                else:
                    unresolved.append(OwnerRule(r.pattern, tuple((i, u) for u, i in names.items())))
            if suggested or unresolved:
                self._ask_reviewers(mr, route, suggested, unresolved)

    def _ask_reviewers(self, mr: MergeRequest, route: Route, suggested: dict[str, str],
                       unresolved: list[OwnerRule]) -> None:
        patterns = ",".join(sorted(r.pattern for r in unresolved))
        key = f"mr-steward:reviewers:{mr.ref}:{','.join(sorted(suggested))}:{patterns}"
        if has_key(self.board.cards(route.board), key):
            return
        jira = jira_key(mr) or mr.ref.split("/")[-1]
        new = NewCard(
            title=f"{jira} {mr.ref.split('/')[-1]}: pick reviewers",
            body=reviewers_body(mr, suggested, unresolved) + key_mark(key),
            assignee=None,  # a question for Nick; no worker
            idempotency_key=key,
            blocked=True,
        )
        self._create(route.board, new, f"ask Nick about reviewers for {mr.ref}")

    def _configured(self, pattern: str) -> list[str]:
        for glob, users in self.settings.path_reviewers.items():
            if glob == pattern or fnmatch.fnmatch(pattern, glob):
                return list(users)
        return []

    # Branches and worktrees of finished cards

    def finished_branches(self) -> None:
        """Remove `mr-steward/*` branches (and their worktrees) that no open card needs.

        Runs last, against a fresh read of every board, so a card created earlier in
        this pass, or by anyone since the pass began, counts as live.
        """
        if self.repo_at is None:
            return
        self.board.refresh()
        cards = [c for b in self.settings.boards() for c in self.board.cards(b)]
        live_branches = {c.branch for c in cards if c.is_open and c.branch}
        live_dirs = {_real(c.workspace) for c in cards if c.is_open and c.workspace}
        live_reviews = {int(mk[1].rsplit("!", 1)[1]) for c in cards
                        if c.is_open and (mk := _marks(c)) and mk[0] == "review"}
        repos: dict[str, Repo] = {}
        for workspace in sorted({c.workspace for c in cards if c.workspace}):
            if (repo := self.repo_at(workspace)) is not None:
                repos.setdefault(repo.root, repo)
        for repo in repos.values():
            for branch in repo.branches():
                live = branch.name in live_branches or (branch.worktree is not None
                                                        and _real(branch.worktree) in live_dirs)
                self._finish_branch(repo, branch, live)
            for ref in repo.review_refs():
                m = REVIEW_REF.match(ref)
                if m and int(m["iid"]) not in live_reviews:
                    self._do(f"delete {ref} (no open review card)", lambda r=repo, ref=ref: r.delete_ref(ref))

    def _finish_branch(self, repo: Repo, branch: LocalBranch, live: bool) -> None:
        who = owner(branch.name)
        if live or branch.in_main_checkout:
            verdict = decide(branch, who, live, False, 0, None, None)
        else:
            dirty = branch.worktree is not None and repo.is_dirty(branch.worktree)
            unpushed = 0 if dirty else repo.unpushed(branch.name)
            mr = self._branch_mr(who) if unpushed and who and not who.review else None
            unlanded = repo.unlanded(branch.name, mr.source_branch) if mr else None
            verdict = decide(branch, who, False, dirty, unpushed, unlanded, mr.state if mr else None)
        if not verdict.remove:
            return
        if self.dry_run:
            self.actions.append(f"would remove {branch.name}: {verdict.why}")
            return
        if verdict.bundle:
            if self.bundle_dir is None:
                return
            dest = self.bundle_dir / f"{branch.name.replace('/', '_')}-{int(time.time())}.bundle"
            if not repo.bundle(branch.name, dest):
                self.actions.append(f"kept {branch.name}: could not save its commits to {dest}")
                return
        if branch.worktree is not None and not repo.remove_worktree(branch.worktree):
            self.actions.append(f"kept {branch.name}: git refused to remove {branch.worktree}")
            return
        if repo.delete_branch(branch.name):
            self.actions.append(f"removed {branch.name}: {verdict.why}")
        else:
            self.actions.append(f"could not delete {branch.name}")

    def _branch_mr(self, who) -> MergeRequest | None:
        """The MR a work branch was made for, from the repo slug and iid in its name."""
        projects = [p for p in self.settings.repos if repo_slug(p) == who.slug]
        if len(projects) != 1:
            return None
        try:
            return self.forge.get_mr(projects[0], who.iid)
        except Exception:  # an unreachable GitLab keeps the branch
            return None
