"""One pass of the MR steward check.

Reads the forge and the board, then creates, releases or completes cards.
It keeps no state of its own: every decision comes from what GitLab and the
board say right now, and cards are found again by the marker in their body.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .board import Board, Card, NewCard
from .forge import Forge, MergeRequest, Thread
from .notify import Notifier

JIRA_KEY = re.compile(r"\b([A-Z][A-Z0-9]+)-(\d+)\b")


# ── Settings ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Route:
    board: str
    implementer: str
    reviewer: str
    project: str | None  # Hermes project slug for worktrees in this repo


@dataclass(frozen=True)
class Settings:
    user: str
    default: dict
    glab: str = "glab"
    jira_projects: dict = field(default_factory=dict)
    repos: dict = field(default_factory=dict)  # repo path -> {board: hermes project slug}
    ignore: frozenset = frozenset()  # MR refs ("group/repo!123") the check leaves alone
    terminal_notifier: str | None = None

    @classmethod
    def load(cls, path: Path) -> "Settings":
        raw = json.loads(path.read_text())
        return cls(
            user=raw["gitlab_user"],
            glab=raw.get("glab", "glab"),
            default=raw["default"],
            jira_projects=raw.get("jira_projects", {}),
            repos=raw.get("repos", {}),
            ignore=frozenset(raw.get("ignore", [])),
            terminal_notifier=raw.get("terminal_notifier"),
        )

    def route(self, mr: MergeRequest) -> Route:
        key = jira_key(mr)
        cfg = {**self.default, **(self.jira_projects.get(key.split("-")[0], {}) if key else {})}
        board = cfg["board"]
        return Route(board, cfg["implementer"], cfg["reviewer"], self.repos.get(mr.project, {}).get(board))

    def boards(self) -> list[str]:
        names = [self.default["board"]] + [p.get("board", self.default["board"]) for p in self.jira_projects.values()]
        return list(dict.fromkeys(names))


def slug(mr: MergeRequest) -> str:
    return re.sub(r"[^a-z0-9]+", "-", mr.project.split("/")[-1].lower()).strip("-")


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
NOTIFIED = "mr-steward notified Nick"  # card comment that records the notification
ROUND_MARK = "<!-- mr-steward:round {ref} n={n} -->"
MARK = re.compile(r"<!-- mr-steward:(review|round) (\S+!\d+)(?: n=(\d+))? -->")


def _marks(card: Card) -> tuple[str, str, int] | None:
    m = MARK.search(card.body)
    return (m.group(1), m.group(2), int(m.group(3) or 0)) if m else None


def review_cards(cards: list[Card], ref: str | None = None) -> list[Card]:
    return [c for c in cards if (mk := _marks(c)) and mk[0] == "review" and (ref is None or mk[1] == ref)]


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
already have round commits: keep them, never reset. Publish with `git push origin HEAD:{mr.source_branch}`;
never force-push and never merge another branch in."""
    if original is not None:
        context = (
            f"## Context from the original ticket card {original.id}\n\nContext only. Its source of truth, "
            "acceptance criteria, repo rules, checks and conventions apply to this round. Its branch, Jira-status, review, "
            "publish, draft-MR and next-branch steps were removed; the round steps above replace them.\n\n"
            + _strip_steps(original.body)
        )
    else:
        context = (
            "## Ticket context\n\n"
            + (f"Jira: https://becn.atlassian.net/browse/{key}. Read it with the Atlassian MCP before starting; "
               "its acceptance criteria still define done.\n" if key else "No Jira ticket was found for this MR.\n")
            + "Read the repo's AGENTS.md files for the touched paths and run the checks they name "
              "for every package you touch.\n"
        )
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

**Reviewer, on approval** (idempotently, in this order, then complete the card): push as above; post each
reply from the latest reply plan; resolve the threads marked resolve; {record}.
If any step fails, request changes with the error instead of completing.

{context}
"""


# ── The pass ────────────────────────────────────────────────────────────────


@dataclass
class Steward:
    settings: Settings
    forge: Forge
    board: Board
    notifier: Notifier | None = None
    dry_run: bool = False
    actions: list[str] = field(default_factory=list)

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
        awaiting = {mr.ref for mr in self.forge.mrs_awaiting_my_review()}
        for board in self.settings.boards():
            for card in review_cards(self.board.cards(board)):
                marks = _marks(card)
                if marks is None or not card.is_open or marks[1] in awaiting:
                    continue
                ref = marks[1]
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

    def announce_ready_reviews(self) -> None:
        """Notify Nick once each time a reviewer blocks a review card as ready for him."""
        if self.notifier is None:
            return
        for board in self.settings.boards():
            for card in review_cards(self.board.cards(board)):
                if card.status != "blocked":
                    continue
                block = self.board.last_block(board, card.id)
                if block is None or not block[1].startswith(READY_REASON):
                    continue
                told = self.board.last_comment_at(board, card.id, NOTIFIED)
                if told is not None and told >= block[0]:
                    continue
                ref = _marks(card)[1]
                url = (m.group(1) if (m := REVIEW_URL.search(card.body)) else "")
                message = f"announce {card.id} ({ref}): ready for Nick's review"
                if self.dry_run:
                    self.actions.append("would " + message)
                    continue
                if not self.notifier.notify("MR ready for your review", ref.split("/")[-1], card.title, url):
                    self.actions.append(f"could not notify for {card.id} ({ref}); will retry next run")
                    continue
                self.board.comment(board, card.id, f"{NOTIFIED}: ready for review")
                self.actions.append(message)

    # Feedback on Nick's MRs

    def feedback_rounds(self) -> None:
        for mr in self.forge.my_open_mrs():
            if mr.ref in self.settings.ignore:
                continue
            todo = unanswered(self.forge.threads(mr), self.settings.user)
            if not todo:
                continue
            route = self.settings.route(mr)
            cards = self.board.cards(route.board)
            rounds = round_cards(cards, mr.ref)
            if any(c.is_open for c in rounds):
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

    @staticmethod
    def _original_card(cards: list[Card], mr: MergeRequest) -> Card | None:
        key = jira_key(mr)
        if not key:
            return None
        matches = [c for c in cards if c.title.startswith(f"{key}:") and _marks(c) is None]
        done = [c for c in matches if c.status == "done"]
        return (done or matches or [None])[0]
