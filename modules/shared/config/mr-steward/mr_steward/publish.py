"""Publish a feedback round's reply plan to GitLab in one step.

The round's reviewer runs this after pushing. It posts each planned reply and
resolves each thread the plan resolves. Every step is safe to repeat: a reply
already posted in this round is skipped. It only reads the board, because it runs
in a Kanban worker's shell, which may not write there; the hourly check files the
follow-up card for deferred nits once the round card is done.
"""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass, field

from .board import Board, NewCard
from .forge import Forge, MergeRequest, Thread

PLAN_HEAD = "mr-steward reply plan"
NO_REPLY = "(no reply)"
DEFERRED = "deferred:"  # fix=deferred:<JIRA-KEY> marks a nit moved to a follow-up ticket
THREAD_LINE = re.compile(r"^- `?([\w-]+)`?:(.*)$")
FIELD = re.compile(r"\b(class|resolve|fix)=([^,\s]+)")
ROUND_REF = re.compile(r"<!-- mr-steward:round (\S+)!(\d+) n=\d+ -->")
ROUND_BASE = re.compile(r"newest unanswered note was `(\d+)`")


@dataclass(frozen=True)
class PlanItem:
    thread: str
    kind: str  # blocking | nit | question | "" when the plan omits it
    resolve: bool
    fix: str
    reply: str | None  # None: the plan says no reply is due

    @property
    def deferred_to(self) -> str | None:
        return self.fix[len(DEFERRED):] if self.fix.startswith(DEFERRED) else None


@dataclass
class Outcome:
    posted: list[str] = field(default_factory=list)
    resolved: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def parse_plan(text: str) -> list[PlanItem]:
    """Thread lines `- <id>: class=..., resolve=..., fix=...`, each followed by its indented reply."""
    items: list[PlanItem] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = THREAD_LINE.match(lines[i])
        i += 1
        if not m:
            continue
        fields = dict(FIELD.findall(m.group(2)))
        body = []
        while i < len(lines) and (lines[i].startswith((" ", "\t")) or (not lines[i].strip() and body)):
            body.append(lines[i])
            i += 1
        reply = textwrap.dedent("\n".join(body)).strip()
        items.append(PlanItem(m.group(1), fields.get("class", ""), fields.get("resolve") == "yes",
                              fields.get("fix", "none"), None if not reply or reply.startswith(NO_REPLY) else reply))
    return items


def latest_plan(comments: list[str]) -> str | None:
    plans = [c for c in comments if c.startswith(PLAN_HEAD)]
    return plans[-1] if plans else None


def _replied(thread: Thread, me: str, base: int) -> bool:
    return any(n.author == me and n.id > base and not n.system for n in thread.notes)


def publish(forge: Forge, board: Board, board_name: str, card_id: str, me: str) -> Outcome:
    out = Outcome()
    card = board.card(board_name, card_id)
    if card is None:
        out.errors.append(f"no card {card_id} on board {board_name}")
        return out
    ref, base = ROUND_REF.search(card.body), ROUND_BASE.search(card.body)
    plan = latest_plan(board.comment_bodies(board_name, card_id))
    if ref is None or base is None or plan is None:
        out.errors.append("the card has no round marker, round base or reply plan comment")
        return out
    mr = forge.get_mr(ref.group(1), int(ref.group(2)))
    items = parse_plan(plan)
    if not items:
        out.errors.append("the reply plan lists no threads")
        return out
    threads = {t.id: t for t in forge.threads(mr)}
    for item in items:
        _publish_item(forge, mr, item, threads.get(item.thread), me, int(base.group(1)), out)
    return out


def _publish_item(forge: Forge, mr: MergeRequest, item: PlanItem, thread: Thread | None, me: str,
                  base: int, out: Outcome) -> None:
    if thread is None:
        out.errors.append(f"{item.thread}: no such thread on {mr.ref}")
        return
    try:
        if item.reply is not None and not _replied(thread, me, base):
            forge.reply(mr, thread.id, item.reply)
            out.posted.append(thread.id)
        if item.resolve and thread.resolvable and not thread.resolved:
            forge.resolve(mr, thread.id)
            out.resolved.append(thread.id)
    except Exception as e:  # report every failed thread, then fail the run
        out.errors.append(f"{thread.id}: {e}")


def followup_key(ref: str, card_id: str) -> str:
    return f"mr-steward:followup:{ref}:{card_id}"


def deferred_followup(mr: MergeRequest, card_id: str, plan: str, threads: dict[str, Thread]) -> NewCard | None:
    """The blocked card listing a round's nits moved to follow-up tickets, so the board, not
    only Jira, shows what was deferred and Nick sees it. None when the plan defers nothing."""
    deferred = [i for i in parse_plan(plan) if i.deferred_to and i.thread in threads]
    if not deferred:
        return None
    keys = sorted({i.deferred_to or "" for i in deferred})
    lines = []
    for i in deferred:
        first = threads[i.thread].notes[0]
        said = (first.body.strip().splitlines() or [""])[0][:200]
        lines.append(f"- {i.deferred_to}: {mr.web_url}#note_{first.id}\n  @{first.author}: {said}")
    rows = "\n".join(lines)
    body = f"""<!-- mr-steward:followup {mr.ref} -->
Nits on {mr.web_url} were deferred to follow-up work instead of a push, because the MR is approved
and a push would reset approvals. Round card: {card_id}.

Deferred nits (ticket, thread, comment):
{rows}

Nick: check each ticket exists and is worth doing, then complete this card. No worker runs it.
"""
    return NewCard(
        title=f"{', '.join(keys)} {mr.ref.split('/')[-1]}: deferred nits"[:200],
        body=body,
        assignee=None,
        idempotency_key=followup_key(mr.ref, card_id),
        skills=(),
        blocked=True,
    )
