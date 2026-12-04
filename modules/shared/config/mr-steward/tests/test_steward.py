"""Behaviour tests for the MR steward check.

Each test drives one pass of the check through a fake GitLab (fed GitLab-shaped
JSON through the real adapter) and an in-memory board, then asserts what the
board holds afterwards.
"""

import sys
import unittest
from dataclasses import dataclass, field, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mr_steward.board import Card, NewCard  # noqa: E402
from mr_steward.forge import GitLab, _concat_json  # noqa: E402
from mr_steward.publish import parse_plan, publish  # noqa: E402
from mr_steward.steward import APPROVED_REASON, Settings, Steward, jira_key  # noqa: E402

ME = "nick"
REPO = "group/repo"
T0 = "2026-11-20T10:00:00.000Z"
T1 = "2026-11-20T12:00:00.000Z"  # after the park time below
PARKED = 1795168800.0  # 2026-11-20T11:00:00Z


def mr_json(iid, author, branch="feat/TAK-57-api", title="feat: TAK-57 api", state="opened",
            target="main", sha="", gid=None):
    return {
        "id": gid or 1000 + iid, "sha": sha,
        "iid": iid, "title": title, "source_branch": branch, "target_branch": target,
        "web_url": f"https://gitlab.com/{REPO}/-/merge_requests/{iid}",
        "author": {"username": author}, "state": state,
        "references": {"full": f"{REPO}!{iid}"},
    }


def note(nid, author, body="please fix", at=T0, system=False, resolvable=True, resolved=False):
    return {"id": nid, "author": {"username": author}, "body": body, "created_at": at,
            "system": system, "resolvable": resolvable, "resolved": resolved}


class FakeGitLab:
    """Answers `glab api` paths from dicts, the way `GitLab` calls them, and logs every write."""

    def __init__(self, mine=(), reviews=(), discussions=None, versions=None, mrs=None, branches=None,
                 compare=None, merged=None, pipelines=None, jobs=None, blocks=None, approvals=None,
                 reviewers=None, head=None, others=(), approved=None):
        self.mine, self.reviews = list(mine), list(reviews)
        self.discussions = discussions or {}
        self.versions = versions or {}
        self.mrs = mrs or {}
        self.branches = branches or {}  # branch -> head sha; missing means 404
        self.compare = compare or {}  # (from, to) -> commits behind
        self.merged = merged or {}  # source branch -> merged MR json
        self.pipelines = pipelines or {}  # iid -> [pipeline json], newest first
        self.jobs = jobs or {}  # pipeline id -> [failed job json]
        self.blocks = blocks or {}  # iid -> [blocking gid]
        self.approvals = approvals or {}  # iid -> [(pattern, [(id, user)])]
        self.reviewer_list = reviewers or {}  # iid -> [(id, user)]
        self.head = head or {}  # iid -> head_pipeline json
        self.others = list(others)  # open MRs by other authors
        self.approved = approved or {}  # iid -> [username] who approved
        self.writes = []  # (method, path, fields)

    def __call__(self, path, method="GET", fields=None, paginate=True):
        import subprocess
        import urllib.parse
        if method != "GET":
            self.writes.append((method, path, list(fields or [])))
            return None
        if path.startswith("merge_requests?author_username="):
            return self.mine
        if path.startswith("merge_requests?reviewer_username="):
            return self.reviews
        if "/repository/branches/" in path:
            name = urllib.parse.unquote(path.split("/repository/branches/")[1])
            if name not in self.branches:
                raise subprocess.CalledProcessError(1, "glab", "404 Not Found")
            return {"commit": {"id": self.branches[name]}}
        if "/repository/compare?" in path:
            q = urllib.parse.parse_qs(path.split("?", 1)[1])
            return {"commits": [{}] * self.compare.get((q["from"][0], q["to"][0]), 0)}
        if "/merge_requests?source_branch=" in path:
            q = urllib.parse.parse_qs(path.split("?", 1)[1])
            branch = q["source_branch"][0]
            if q["state"][0] == "merged":
                hit = self.merged.get(branch)
            else:
                hit = next((m for m in self.mine + self.others if m["source_branch"] == branch), None)
            return [hit] if hit else []
        if "/jobs?" in path:
            return self.jobs.get(int(path.split("/pipelines/")[1].split("/")[0]), [])
        iid = int(path.split("/merge_requests/")[1].split("/")[0].split("?")[0])
        if "/discussions" in path:
            return self.discussions.get(iid, [])
        if "/versions" in path:
            return self.versions.get(iid, [])
        if "/pipelines" in path:
            return self.pipelines.get(iid, [])[:1]
        if path.endswith("/blocks"):
            return [{"blocking_merge_request": {"id": g}} for g in self.blocks.get(iid, [])]
        if path.endswith("/approvals"):
            return {"approved_by": [{"user": {"username": u}} for u in self.approved.get(iid, [])]}
        if path.endswith("/approval_state"):
            return {"rules": [{"rule_type": "any_approver", "name": "All Members", "eligible_approvers": []}] + [
                {"rule_type": "code_owner", "name": pat, "eligible_approvers": [{"id": i, "username": u} for i, u in who]}
                for pat, who in self.approvals.get(iid, [])]}
        detail = dict(self.mrs.get(iid) or next((m for m in self.mine + self.reviews if m["iid"] == iid), {}))
        detail.setdefault("reviewers", [{"id": i, "username": u} for i, u in self.reviewer_list.get(iid, [])])
        detail.setdefault("head_pipeline", self.head.get(iid))
        return detail

    def system(self, iid, *bodies):
        self.discussions.setdefault(iid, []).extend(
            {"id": f"s{n}", "notes": [note(900 + n, ME, b, at=T1, system=True, resolvable=False)]}
            for n, b in enumerate(bodies))
        return self

    def wrote(self, method, fragment=""):
        return [w for w in self.writes if w[0] == method and fragment in w[1]]


@dataclass
class FakeBoard:
    boards: dict = field(default_factory=dict)
    parked: dict = field(default_factory=dict)
    blocks: dict = field(default_factory=dict)  # card id -> (time, reason)
    schedules: dict = field(default_factory=dict)  # card id -> (time, reason)
    comments: dict = field(default_factory=dict)  # card id -> [(time, body)]
    created: list = field(default_factory=list)
    _n: int = 0

    def add(self, board, title, body, status, branch=None, workspace=None):
        self._n += 1
        cid = f"t_{self._n}"
        self.boards.setdefault(board, []).append(Card(cid, title, body, status, branch, workspace))
        return cid

    def refresh(self):
        pass

    def cards(self, board):
        return list(self.boards.get(board, []))

    def card(self, board, card_id):
        return next((c for c in self.boards.get(board, []) if c.id == card_id), None)

    def parked_at(self, board, card_id):
        return self.parked.get(card_id)

    def create(self, board, card: NewCard):
        for c in self.boards.get(board, []):  # like Hermes, an archived card's key is free again
            if card.idempotency_key in c.body and c.status != "archived":
                return c.id
        cid = self.add(board, card.title, card.body + f"\n<!-- key {card.idempotency_key} -->",
                       "blocked" if card.blocked else "ready")
        self.created.append((board, cid, card))
        return cid

    def _set(self, board, card_id, status):
        self.boards[board] = [replace(c, status=status) if c.id == card_id else c
                              for c in self.boards[board]]

    def unblock(self, board, card_id, reason):
        self._set(board, card_id, "ready")

    def schedule(self, board, card_id, reason):
        self._set(board, card_id, "scheduled")
        self.schedules[card_id] = (self.now, reason)

    def complete(self, board, card_id, summary):
        self._set(board, card_id, "done")
        return True

    def last_block(self, board, card_id):
        return self.blocks.get(card_id)

    def last_schedule(self, board, card_id):
        return self.schedules.get(card_id)

    def last_comment_at(self, board, card_id, prefix):
        stamps = [t for t, body in self.comments.get(card_id, []) if body.startswith(prefix)]
        return max(stamps) if stamps else None

    def comment_bodies(self, board, card_id):  # oldest first
        return [body for _, body in self.comments.get(card_id, [])]

    def comment(self, board, card_id, text):
        self.comments.setdefault(card_id, []).append((self.now, text))

    now: float = PARKED + 7200

    def status(self, board, card_id):
        return next(c.status for c in self.boards[board] if c.id == card_id)


SETTINGS = Settings(
    user=ME,
    default={"board": "default", "implementer": "impl", "reviewer": "rev"},
    jira_projects={"TAK": {"board": "takeoff", "team": ["max", "james"]}},
    repos={REPO: {"takeoff": "takeoff-project"}},
)


def run(gitlab, board):
    return Steward(SETTINGS, GitLab(ME, gitlab), board).run()


class FeedbackRounds(unittest.TestCase):
    def test_nothing_to_do_is_silent(self):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [{"id": "d1", "notes": [note(1, "bob"), note(2, ME)]}]})
        board = FakeBoard()
        self.assertEqual(run(gl, board), [])
        self.assertEqual(board.created, [])

    def test_unanswered_thread_creates_round_with_original_body_and_parents(self):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [
            {"id": "d1", "notes": [note(1, "bob", "rename this")]},
            {"id": "d2", "notes": [note(2, "carol"), note(3, ME)]},  # answered
            {"id": "d3", "notes": [note(4, "dan", resolved=True)]},  # resolved
            {"id": "d4", "notes": [note(5, "eve", resolvable=False)]},  # not a thread
        ]})
        board = FakeBoard()
        original = board.add("takeoff", "TAK-57: Takeoff API", "ORIGINAL BODY rules and checks\n**Branch:** merge feat/TAK-53 in\n**Reviewer, on approval:** glab mr create --draft\n**Checks:** pnpm test", "done")
        run(gl, board)
        [(where, _, card)] = board.created
        self.assertEqual(where, "takeoff")
        self.assertEqual(card.title, "TAK-57 repo!1 feedback round 1")
        self.assertEqual(card.assignee, "impl")
        self.assertEqual(card.parents, (original,))
        self.assertEqual(card.project, "takeoff-project")
        self.assertEqual(card.branch, "mr-steward/repo-1-n1")
        self.assertIn("ORIGINAL BODY rules and checks", card.body)
        self.assertIn("pnpm test", card.body)
        self.assertNotIn("merge feat/TAK-53", card.body)
        self.assertNotIn("glab mr create", card.body)
        self.assertIn("rename this", card.body)
        self.assertNotIn("d2", card.body)
        self.assertIn('reviewer="rev"', card.body)
        self.assertIn("mr-steward", card.skills)

    def test_open_round_blocks_a_second_one(self):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [{"id": "d1", "notes": [note(1, "bob")]}]})
        board = FakeBoard()
        board.add("takeoff", "TAK-57 repo!1 feedback round 1", f"<!-- mr-steward:round {REPO}!1 n=1 -->", "blocked")
        self.assertEqual(run(gl, board), [])

    def test_next_round_links_previous_round(self):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [{"id": "d1", "notes": [note(9, "bob")]}]})
        board = FakeBoard()
        r1 = board.add("takeoff", "TAK-57 repo!1 feedback round 1", f"<!-- mr-steward:round {REPO}!1 n=1 -->", "done")
        run(gl, board)
        [(_, _, card)] = board.created
        self.assertEqual(card.title, "TAK-57 repo!1 feedback round 2")
        self.assertEqual(card.parents, (r1,))
        self.assertIn("## Ticket context", card.body)

    def test_mr_without_jira_key_goes_to_default_board_in_scratch(self):
        gl = FakeGitLab(mine=[mr_json(2, ME, branch="fix-typo", title="fix typo")],
                        discussions={2: [{"id": "d1", "notes": [note(1, "bob")]}]})
        board = FakeBoard()
        run(gl, board)
        [(where, _, card)] = board.created
        self.assertEqual(where, "default")
        self.assertIsNone(card.project)
        self.assertIn("No Jira ticket", card.body)

    def test_second_pass_creates_nothing_new(self):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [{"id": "d1", "notes": [note(1, "bob")]}]})
        board = FakeBoard()
        run(gl, board)
        self.assertEqual(run(gl, board), [])
        self.assertEqual(len(board.created), 1)


    def test_general_comment_after_my_last_note_counts(self):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [
            {"id": "g0", "notes": [note(1, "bob", "old", at=T0, resolvable=False)]},
            {"id": "g1", "notes": [note(2, ME, "thanks", at=T0, resolvable=False)]},
            {"id": "g2", "notes": [note(3, "bob", "why X?", at=T1, resolvable=False)]},
        ]})
        board = FakeBoard()
        run(gl, board)
        [(_, _, card)] = board.created
        self.assertIn("why X?", card.body)
        self.assertNotIn("'old'", card.body)

    def test_open_original_card_is_not_a_parent(self):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [{"id": "d1", "notes": [note(1, "bob")]}]})
        board = FakeBoard()
        board.add("takeoff", "TAK-57: Takeoff API", "ORIGINAL", "review")
        run(gl, board)
        [(_, _, card)] = board.created
        self.assertEqual(card.parents, ())
        self.assertIn("ORIGINAL", card.body)

    def test_finished_round_with_threads_still_open_starts_next_round(self):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [{"id": "d1", "notes": [note(1, "bob")]}]})
        board = FakeBoard()
        run(gl, board)
        [(_, cid, _)] = board.created
        board.complete("takeoff", cid, "done")
        self.assertEqual(run(gl, board), ["create feedback round 2 for group/repo!1 on takeoff (1 threads)"])


    def test_ignored_mr_is_left_alone(self):
        gl = FakeGitLab(mine=[mr_json(1, ME)], reviews=[mr_json(5, "bob")],
                        discussions={1: [{"id": "d1", "notes": [note(1, "bob")]}]})
        board = FakeBoard()
        settings = Settings(**{**SETTINGS.__dict__, "ignore": frozenset({f"{REPO}!1", f"{REPO}!5"})})
        self.assertEqual(Steward(settings, GitLab(ME, gl), board).run(), [])


class ReviewCards(unittest.TestCase):
    def test_review_request_creates_one_card(self):
        gl = FakeGitLab(reviews=[mr_json(5, "bob")])
        board = FakeBoard()
        run(gl, board)
        run(gl, board)
        [(where, _, card)] = board.created
        self.assertEqual(where, "takeoff")
        self.assertEqual(card.assignee, "rev")
        self.assertIn(f"mr-steward:review {REPO}!5", card.body)
        self.assertIn("never approve", card.body)

    def _parked(self, status, notes=(), pushes=()):
        gl = FakeGitLab(reviews=[mr_json(5, "bob")],
                        discussions={5: [{"id": "d", "notes": list(notes)}]},
                        versions={5: [{"created_at": p} for p in pushes]})
        board = FakeBoard()
        cid = board.add("takeoff", "Review", f"<!-- mr-steward:review {REPO}!5 -->", status)
        board.parked[cid] = PARKED
        run(gl, board)
        return board.status("takeoff", cid)

    def test_author_push_after_park_releases_card(self):
        self.assertEqual(self._parked("scheduled", pushes=[T0, T1]), "ready")

    def test_author_reply_after_park_releases_card(self):
        self.assertEqual(self._parked("scheduled", notes=[note(1, ME, at=T0), note(2, "bob", at=T1)]), "ready")

    def test_someone_else_commenting_does_not_release_card(self):
        self.assertEqual(self._parked("scheduled", notes=[note(2, "ci-bot", at=T1)]), "scheduled")

    def test_done_review_card_is_not_recreated_while_nick_stays_reviewer(self):
        gl = FakeGitLab(reviews=[mr_json(5, "bob")])
        board = FakeBoard()
        board.add("takeoff", "Review", f"<!-- mr-steward:review {REPO}!5 -->", "done")
        self.assertEqual(run(gl, board), [])
        self.assertEqual(board.created, [])

    def test_archived_review_card_is_not_recreated(self):
        gl = FakeGitLab(reviews=[mr_json(5, "bob")])
        board = FakeBoard()
        board.add("takeoff", "Review", f"<!-- mr-steward:review {REPO}!5 -->", "archived")
        self.assertEqual(run(gl, board), [])

    def test_nick_approving_parks_the_card_until_the_next_push(self):
        gl = FakeGitLab(reviews=[mr_json(5, "bob")], approved={5: [ME]})
        board = FakeBoard()
        cid = board.add("takeoff", "Review", f"<!-- mr-steward:review {REPO}!5 -->", "blocked")
        run(gl, board)
        self.assertEqual(board.status("takeoff", cid), "scheduled")
        self.assertEqual(board.schedules[cid][1], APPROVED_REASON)
        run(gl, board)  # parking again would reset the push window
        self.assertEqual(board.schedules[cid][0], board.now)

    def test_someone_else_approving_leaves_the_card(self):
        gl = FakeGitLab(reviews=[mr_json(5, "bob")], approved={5: ["james"]})
        board = FakeBoard()
        cid = board.add("takeoff", "Review", f"<!-- mr-steward:review {REPO}!5 -->", "blocked")
        run(gl, board)
        self.assertEqual(board.status("takeoff", cid), "blocked")

    def test_triage_card_for_closed_mr_is_reported_not_moved(self):
        gl = FakeGitLab(mrs={5: mr_json(5, "bob", state="closed")})
        board = FakeBoard()
        cid = board.add("takeoff", "Review", f"<!-- mr-steward:review {REPO}!5 -->", "triage")
        [line] = run(gl, board)
        self.assertIn("Triage", line)
        self.assertEqual(board.status("takeoff", cid), "triage")

    def test_no_activity_keeps_card_parked(self):
        self.assertEqual(self._parked("scheduled", notes=[note(1, ME, at=T1)], pushes=[T0]), "scheduled")

    def test_clean_card_in_blocked_is_left_for_nick(self):
        self.assertEqual(self._parked("blocked", pushes=[T1]), "blocked")

    def test_merged_mr_completes_card_from_blocked_and_scheduled(self):
        for status in ("blocked", "scheduled"):
            gl = FakeGitLab(mrs={5: mr_json(5, "bob", state="merged")})
            board = FakeBoard()
            cid = board.add("takeoff", "Review", f"<!-- mr-steward:review {REPO}!5 -->", status)
            run(gl, board)
            self.assertEqual(board.status("takeoff", cid), "done", status)


@dataclass
class FakeNotifier:
    works: bool = True
    sent: list = field(default_factory=list)

    def notify(self, title, subtitle, message, url):
        if self.works:
            self.sent.append((title, subtitle, message, url))
        return self.works


READY = "Ready for Nick's review: no findings; build and tests pass. https://gitlab.com/group/repo/-/merge_requests/5\nChecked: everything"
FINDINGS = "Waiting on author: changes requested as Nick, 2 threads: README out of date; role dropped on save"
REVIEW_BODY = (f"<!-- mr-steward:review {REPO}!5 -->\n"
               f"Review of someone else's merge request for Nick: https://gitlab.com/{REPO}/-/merge_requests/5\n")


class ReadyNotifications(unittest.TestCase):
    def _board(self, status="blocked", reason=READY):
        board = FakeBoard()
        cid = board.add("takeoff", "Review !5: feat: TAK-57 api", REVIEW_BODY, status)
        board.blocks[cid] = (PARKED, reason)
        return board, cid

    def _run(self, board, notifier):
        gl = FakeGitLab(reviews=[mr_json(5, "bob")])
        return Steward(SETTINGS, GitLab(ME, gl), board, notifier=notifier).run()

    def test_clean_review_notifies_once_with_the_mr_link(self):
        board, cid = self._board()
        notifier = FakeNotifier()
        self._run(board, notifier)
        self._run(board, notifier)
        [(title, subtitle, message, url)] = notifier.sent
        self.assertEqual(url, f"https://gitlab.com/{REPO}/-/merge_requests/5")
        self.assertEqual(title, "Review ready for you")
        self.assertEqual(subtitle, "repo!5: feat: TAK-57 api")
        self.assertEqual(message, "no findings; build and tests pass")
        self.assertEqual(board.status("takeoff", cid), "blocked")

    def test_findings_posted_as_nick_notify_with_the_verdict(self):
        board, cid = self._board("scheduled", "unused")
        board.schedules[cid] = (PARKED, FINDINGS)
        notifier = FakeNotifier()
        self._run(board, notifier)
        self._run(board, notifier)
        [(title, _, message, _)] = notifier.sent
        self.assertEqual(title, "Changes requested as you")
        self.assertEqual(message, "changes requested as Nick, 2 threads: README out of date; role dropped on save")

    def test_findings_with_a_decision_say_decision_needed(self):
        board, cid = self._board("scheduled", "unused")
        board.schedules[cid] = (PARKED, "Waiting on author: decision needed: flag the role in prod?; changes requested as Nick, 1 thread: docs")
        notifier = FakeNotifier()
        self._run(board, notifier)
        [(title, _, message, _)] = notifier.sent
        self.assertEqual(title, "Decision needed from you")
        self.assertTrue(message.startswith("decision needed: flag the role in prod?"))

    def test_bare_waiting_on_author_still_notifies(self):
        board, cid = self._board("scheduled", "unused")
        board.schedules[cid] = (PARKED, "Waiting on author")
        notifier = FakeNotifier()
        self._run(board, notifier)
        self.assertEqual(notifier.sent[0][2], "Findings posted")

    def test_ready_again_after_a_new_block_notifies_again(self):
        board, cid = self._board()
        notifier = FakeNotifier()
        self._run(board, notifier)
        board.blocks[cid] = (board.now + 3600, READY)
        board.now += 7200
        self._run(board, notifier)
        self.assertEqual(len(notifier.sent), 2)

    def test_other_block_reasons_and_statuses_are_quiet(self):
        for status, reason in (("blocked", "Needs a design decision"), ("scheduled", READY)):
            board, _ = self._board(status, reason)
            notifier = FakeNotifier()
            self._run(board, notifier)
            self.assertEqual(notifier.sent, [], (status, reason))

    def test_failed_notification_is_retried_next_run(self):
        board, cid = self._board()
        failing = FakeNotifier(works=False)
        [line] = self._run(board, failing)
        self.assertIn("could not notify", line)
        self.assertEqual(board.comments.get(cid), None)
        working = FakeNotifier()
        self._run(board, working)
        self.assertEqual(len(working.sent), 1)

    def test_no_notifier_means_no_notification_step(self):
        board, cid = self._board()
        self.assertEqual(run(FakeGitLab(reviews=[mr_json(5, "bob")]), board), [])


class Adapter(unittest.TestCase):
    def test_glab_command_lines_for_writes(self):
        from unittest import mock
        seen = []

        def fake(cmd, **kw):
            seen.append(cmd)
            return mock.Mock(stdout="")
        with mock.patch("subprocess.run", fake):
            gl = GitLab.with_glab(ME, "glab")
            gl.retarget(mr_obj(), "main")
        self.assertEqual(seen[0][-2:], ["-f", "target_branch=main"])

    def test_paginated_pages_are_joined(self):
        self.assertEqual(_concat_json('[{"a":1}]\n[{"a":2}]'), [{"a": 1}, {"a": 2}])
        self.assertEqual(_concat_json('{"a":1}'), {"a": 1})

    def test_own_mrs_are_not_review_requests(self):
        gl = GitLab(ME, FakeGitLab(reviews=[mr_json(1, ME), mr_json(2, "bob")]))
        self.assertEqual([m.iid for m in gl.mrs_awaiting_my_review()], [2])

    def test_jira_key_from_branch_then_title(self):
        gl = GitLab(ME, FakeGitLab(mine=[mr_json(1, ME, branch="x", title="feat: ABC-12 y")]))
        self.assertEqual(jira_key(gl.my_open_mrs()[0]), "ABC-12")


# ── Stacks, pipelines, reviewers ────────────────────────────────────────────

P57 = dict(branch="feat/TAK-57-api", title="feat: TAK-57 api")
C58 = dict(branch="feat/TAK-58-store", title="feat: TAK-58 store", target="feat/TAK-57-api")
G59 = dict(branch="feat/TAK-59-engine", title="feat: TAK-59 engine", target="feat/TAK-58-store")
RETARGET_NOTE = "deleted the `feat/TAK-57-api` branch. This merge request now targets the `main` branch"  # real wording


def mr_obj():
    return GitLab(ME, FakeGitLab(mine=[mr_json(1, ME)])).my_open_mrs()[0]


def created_of(board, word):
    return [c for _, _, c in board.created if word in c.title]


def no_forbidden_writes(test, gl):
    for method, path, fields in gl.writes:
        test.assertNotRegex(path, r"/pipeline(\?|$)|/rebase|/merge$|/approve")
        test.assertNotIn(("force", "true"), fields)


class Stacks(unittest.TestCase):
    def test_parent_push_syncs_direct_child_only(self):
        gl = FakeGitLab(
            mine=[mr_json(1, ME, **P57), mr_json(2, ME, **C58), mr_json(3, ME, **G59)],
            blocks={2: [1001], 3: [1002]},
            branches={"feat/TAK-57-api": "aaa111", "feat/TAK-58-store": "bbb222"},
            compare={("feat/TAK-58-store", "feat/TAK-57-api"): 2},
        )
        board = FakeBoard()
        lines = run(gl, board)
        [card] = created_of(board, "sync")
        self.assertEqual(card.title, "TAK-58 repo!2 sync with feat/TAK-57-api")
        self.assertIn("aaa111", card.body)
        self.assertIn("**Sync card**", card.body)
        self.assertIn("pnpm-lock.yaml", card.body)
        self.assertEqual(card.idempotency_key, f"mr-steward:sync:{REPO}!2:feat/TAK-57-api:aaa111")
        self.assertTrue(any("sync card for group/repo!2" in l for l in lines))
        self.assertEqual(run(gl, board), [])  # same parent head: no second card
        no_forbidden_writes(self, gl)

    def test_up_to_date_child_gets_no_card(self):
        gl = FakeGitLab(mine=[mr_json(1, ME, **P57), mr_json(2, ME, **C58)], blocks={2: [1001]},
                        branches={"feat/TAK-57-api": "aaa111"})
        board = FakeBoard()
        self.assertEqual(run(gl, board), [])

    def test_missing_parent_blocker_is_added_once_present_is_left(self):
        gl = FakeGitLab(mine=[mr_json(1, ME, **P57), mr_json(2, ME, **C58)])
        run(gl, FakeBoard())
        self.assertEqual(gl.wrote("POST", "/blocks"), [("POST", f"projects/group%2Frepo/merge_requests/2/blocks?blocking_merge_request_id=1001", [])])
        gl2 = FakeGitLab(mine=[mr_json(1, ME, **P57), mr_json(2, ME, **C58)], blocks={2: [1001]})
        run(gl2, FakeBoard())
        self.assertEqual(gl2.writes, [])

    def test_open_round_holds_the_sync(self):
        gl = FakeGitLab(mine=[mr_json(1, ME, **P57), mr_json(2, ME, **C58)], blocks={2: [1001]},
                        branches={"feat/TAK-57-api": "aaa111"}, compare={("feat/TAK-58-store", "feat/TAK-57-api"): 1})
        board = FakeBoard()
        board.add("takeoff", "TAK-58 repo!2 feedback round 1", f"<!-- mr-steward:round {REPO}!2 n=1 -->", "running")
        run(gl, board)
        self.assertEqual(created_of(board, "sync"), [])

    def test_open_sync_holds_a_feedback_round(self):
        gl = FakeGitLab(mine=[mr_json(2, ME, **C58)], discussions={2: [{"id": "d1", "notes": [note(1, "bob")]}]},
                        merged={}, branches={"feat/TAK-57-api": "aaa111"})
        board = FakeBoard()
        board.add("takeoff", "TAK-58 repo!2 sync", f"<!-- mr-steward:sync {REPO}!2 -->", "running")
        run(gl, board)
        self.assertEqual(board.created, [])

    def _merged_child(self, behind=40, merged=None):
        p57 = {**mr_json(1, ME, state="merged", **P57), "squash_commit_sha": "sq57"}
        gl = FakeGitLab(mine=[mr_json(2, ME, branch="feat/TAK-58-store", title="feat: TAK-58 store")],
                        merged={"feat/TAK-57-api": p57} if merged is None else merged,
                        branches={"main": "m999"}, compare={("feat/TAK-58-store", "sq57"): behind})
        return gl.system(2, RETARGET_NOTE)

    def test_retargeted_child_syncs_with_main_once(self):
        gl, board = self._merged_child(), FakeBoard()
        run(gl, board)
        [card] = created_of(board, "sync")
        self.assertIn("its parent group/repo!1 merged", card.body)
        self.assertEqual(card.idempotency_key, f"mr-steward:sync:{REPO}!2:parent:1")
        board.complete("takeoff", board.created[0][1], "done")
        gl.branches["main"] = "m1000"  # main moves on; the same parent merge is not synced again
        run(gl, board)
        self.assertEqual(len(created_of(board, "sync")), 1)

    def test_synced_child_is_left_alone_even_with_later_pushes(self):
        gl, board = self._merged_child(behind=0), FakeBoard()
        self.assertEqual(created_of(board, "sync"), [])
        self.assertEqual(run(gl, board), [])

    def test_later_push_does_not_hide_an_unsynced_parent(self):
        gl = self._merged_child()
        gl.versions[2] = [{"id": 9, "created_at": "2026-11-21T00:00:00.000Z", "head_commit_sha": "new"}]
        board = FakeBoard()
        run(gl, board)
        self.assertEqual(len(created_of(board, "sync")), 1)

    def test_hand_retarget_without_a_merged_parent_is_not_synced(self):
        gl = FakeGitLab(mine=[mr_json(2, ME, branch="feat/TAK-58-store", title="feat: TAK-58 store")],
                        branches={"main": "m1"}, compare={("feat/TAK-58-store", "main"): 300})
        gl.system(2, "changed target branch from `release/release-1.2` to `main`")
        self.assertEqual(run(gl, FakeBoard()), [])

    def test_trunk_mr_is_not_synced_just_because_main_moved(self):
        gl = FakeGitLab(mine=[mr_json(1, ME, **P57)], branches={"main": "m1"}, compare={("feat/TAK-57-api", "main"): 300})
        self.assertEqual(run(gl, FakeBoard()), [])

    def test_parent_merged_without_retarget_is_retargeted_and_synced(self):
        gl = FakeGitLab(mine=[mr_json(2, ME, **C58)],
                        merged={"feat/TAK-57-api": mr_json(1, ME, state="merged", sha="aaa111", **P57)},
                        branches={"feat/TAK-57-api": "aaa111", "main": "m1"})
        board = FakeBoard()
        lines = run(gl, board)
        self.assertEqual(gl.wrote("PUT"), [("PUT", "projects/group%2Frepo/merge_requests/2", [("target_branch", "main")])])
        [card] = created_of(board, "sync")
        self.assertIn("with main", card.title)
        self.assertTrue(any("retarget group/repo!2" in l for l in lines))

    def test_reused_branch_name_is_not_retargeted(self):
        old = mr_json(1, ME, state="merged", sha="ancient", **P57)
        gl = FakeGitLab(mine=[mr_json(2, ME, **C58)], merged={"feat/TAK-57-api": old},
                        branches={"feat/TAK-57-api": "fresh", "main": "m1"})
        board = FakeBoard()
        [line] = run(gl, board)
        self.assertIn("check it by hand", line)
        self.assertEqual(gl.writes, [])
        self.assertEqual(board.created, [])

    def test_someone_elses_parent_is_a_blocker_not_a_merged_branch(self):
        theirs = mr_json(1, "bob", gid=777, **P57)
        gl = FakeGitLab(mine=[mr_json(2, ME, **C58)], others=[theirs],
                        merged={"feat/TAK-57-api": mr_json(9, "bob", state="merged", **P57)},
                        branches={"feat/TAK-57-api": "a"})
        run(gl, FakeBoard())
        self.assertEqual([w[1] for w in gl.writes], [f"projects/group%2Frepo/merge_requests/2/blocks?blocking_merge_request_id=777"])

    def test_blocked_writer_is_reported(self):
        gl = FakeGitLab(mine=[mr_json(1, ME, **P57), mr_json(2, ME, **C58)], blocks={2: [1001]},
                        branches={"feat/TAK-57-api": "a"}, compare={("feat/TAK-58-store", "feat/TAK-57-api"): 1})
        board = FakeBoard()
        cid = board.add("takeoff", "TAK-58 round", f"<!-- mr-steward:round {REPO}!2 n=1 -->", "blocked")
        lines = run(gl, board)
        self.assertIn(f"group/repo!2: sync waits on {cid}, which is blocked", lines)

    def test_dry_run_writes_nothing(self):
        gl = FakeGitLab(mine=[mr_json(1, ME, **P57), mr_json(2, ME, **C58)],
                        merged={}, branches={"feat/TAK-57-api": "a"}, compare={("feat/TAK-58-store", "feat/TAK-57-api"): 1})
        board = FakeBoard()
        lines = Steward(SETTINGS, GitLab(ME, gl), board, dry_run=True).run()
        self.assertEqual(gl.writes, [])
        self.assertEqual(board.created, [])
        self.assertTrue(all(l.startswith("would ") for l in lines), lines)


def pipe(pid, status, sha="merge-result", ref="refs/merge-requests/1/merge", at=T1):
    return {"id": pid, "status": status, "sha": sha, "ref": ref, "web_url": f"https://ci/{pid}", "created_at": at}


class Pipelines(unittest.TestCase):
    def _run(self, head=None, latest=(), board=None, pushed=T0):
        gl = FakeGitLab(mine=[mr_json(1, ME, sha="h1", **P57)], head={1: head}, pipelines={1: list(latest)},
                        versions={1: [{"created_at": pushed, "head_commit_sha": "h1"}]},
                        jobs={7: [{"id": 70, "name": "lint", "stage": "test", "web_url": "https://ci/j70"}]})
        board = board or FakeBoard()
        return run(gl, board), board, gl

    def test_failed_head_pipeline_creates_one_ci_card_despite_merge_result_sha(self):
        lines, board, gl = self._run(head=pipe(7, "failed"))
        [card] = created_of(board, "CI fix")
        self.assertIn("lint", card.body)
        self.assertIn("**CI fix card**", card.body)
        self.assertIn("pipeline 7 failed on head", lines[0])
        _, board, _ = self._run(head=pipe(7, "failed"), board=board)
        self.assertEqual(len(created_of(board, "CI fix")), 1)
        no_forbidden_writes(self, gl)

    def test_quiet_states(self):
        for head in (pipe(7, "success"), pipe(7, "running"), None):
            _, board, _ = self._run(head=head)
            self.assertEqual(created_of(board, "CI fix"), [], head)

    def test_merge_train_failure_after_the_head_push_counts(self):
        train = pipe(7, "failed", ref="refs/merge-requests/1/train")
        _, board, _ = self._run(head=pipe(6, "success"), latest=[train])
        [card] = created_of(board, "CI fix")
        self.assertIn("merge train", card.body)

    def test_merge_train_failure_before_the_head_push_is_old_news(self):
        train = pipe(7, "failed", ref="refs/merge-requests/1/train", at=T0)
        _, board, _ = self._run(head=None, latest=[train], pushed=T1)
        self.assertEqual(created_of(board, "CI fix"), [])

    def test_busy_branch_waits(self):
        board = FakeBoard()
        board.add("takeoff", "round", f"<!-- mr-steward:round {REPO}!1 n=1 -->", "running")
        _, board, _ = self._run(head=pipe(7, "failed"), board=board)
        self.assertEqual(created_of(board, "CI fix"), [])


TAKEOFF = ("/features/takeoff-feature/", [(1, ME), (2, "max"), (3, "james"), (4, "bill")])


class Reviewers(unittest.TestCase):
    """The check never requests a review; it suggests reviewers to Nick on a blocked card."""

    def _run(self, rules, current=(), settings=SETTINGS):
        gl = FakeGitLab(mine=[mr_json(1, ME, **P57)], approvals={1: rules},
                        reviewers={1: list(current)}, mrs={1: mr_json(1, ME, **P57)})
        board = FakeBoard()
        lines = Steward(settings, GitLab(ME, gl), board).run()
        self.assertEqual(gl.wrote("PUT"), [])
        return lines, board, gl

    def test_team_is_suggested_not_added(self):
        _, board, _ = self._run([TAKEOFF, ("/platform/**/*takeoff*/", [(2, "max"), (9, "zed")])])
        [(_, cid, card)] = board.created
        self.assertEqual(board.status("takeoff", cid), "blocked")
        self.assertIsNone(card.assignee)
        self.assertIn("@max: project team", card.body)
        self.assertIn("@james: project team", card.body)
        self.assertNotIn("@zed", card.body)

    def test_nothing_asked_when_current_reviewers_cover_every_section(self):
        _, board, _ = self._run([TAKEOFF], current=[(2, "max"), (3, "james")])
        self.assertEqual(board.created, [])

    def test_sole_owner_is_suggested_not_added(self):
        _, board, _ = self._run([TAKEOFF, ("/features/x/", [(7, "solo"), (1, ME)])],
                                current=[(2, "max"), (3, "james")])
        [(_, _, card)] = board.created
        self.assertIn("@solo: sole code owner of `/features/x/`", card.body)

    def test_configured_path_reviewer_is_suggested(self):
        settings = Settings(**{**SETTINGS.__dict__, "path_reviewers": {"/features/gateway-feature/": ["gw"]}})
        _, board, _ = self._run([TAKEOFF, ("/features/gateway-feature/", [(8, "gw"), (9, "other")])],
                                current=[(2, "max"), (3, "james")], settings=settings)
        [(_, _, card)] = board.created
        self.assertIn("@gw: configured for", card.body)
        self.assertNotIn("@other", card.body)

    def test_ambiguous_section_is_listed_and_asked_once(self):
        rules = [TAKEOFF, ("/features/gateway-feature/", [(8, "gw1"), (9, "gw2"), (1, ME)])]
        _, board, gl = self._run(rules)
        [(_, cid, card)] = board.created
        self.assertIn("@gw1", card.body)
        self.assertNotIn(f"@{ME}", card.body)
        board.complete("takeoff", cid, "answered")
        Steward(SETTINGS, GitLab(ME, gl), board).run()
        self.assertEqual(len(board.created), 1)
        self.assertEqual(gl.wrote("PUT"), [])

    def test_reviewer_someone_removed_is_not_suggested(self):
        gl = FakeGitLab(mine=[mr_json(1, ME, **P57)], approvals={1: [TAKEOFF]}, reviewers={1: [(3, "james")]})
        gl.system(1, "removed review request for @max")
        board = FakeBoard()
        Steward(SETTINGS, GitLab(ME, gl), board).run()
        self.assertEqual(gl.writes, [])
        self.assertEqual(board.created, [])

    def test_nick_and_empty_sections_are_skipped(self):
        _, board, gl = self._run([("/features/takeoff-feature/", [(1, ME)]), ("/pnpm-lock.yaml", [])])
        self.assertEqual(gl.writes, [])
        self.assertEqual(board.created, [])


class ConflictSync(unittest.TestCase):
    def _conflicting(self, approved_by=()):
        return FakeGitLab(mine=[{**mr_json(1, ME, **P57), "has_conflicts": True}], branches={"main": "m1"},
                          approved={1: list(approved_by)})

    def test_trunk_mr_that_conflicts_gets_a_sync_card(self):
        gl, board = self._conflicting(), FakeBoard()
        lines = run(gl, board)
        [card] = created_of(board, "sync")
        self.assertEqual(card.title, "TAK-57 repo!1 sync with main")
        self.assertIn("it conflicts with main", card.body)
        self.assertEqual(card.idempotency_key, f"mr-steward:sync:{REPO}!1:main:m1")
        self.assertFalse(card.blocked)
        self.assertTrue(any("sync card for group/repo!1" in l for l in lines))
        self.assertEqual(run(gl, board), [])
        no_forbidden_writes(self, gl)

    def test_sync_on_an_approved_mr_waits_for_nick(self):
        gl, board = self._conflicting(approved_by=["max"]), FakeBoard()
        lines = run(gl, board)
        [card] = created_of(board, "sync")
        self.assertTrue(card.blocked)
        self.assertIn("@max", card.body)
        self.assertTrue(any("blocked for Nick" in l for l in lines))

    def test_stacked_sync_on_an_approved_mr_waits_for_nick(self):
        gl = FakeGitLab(mine=[mr_json(1, ME, **P57), mr_json(2, ME, **C58)], blocks={2: [1001]},
                        branches={"feat/TAK-57-api": "aaa111"}, compare={("feat/TAK-58-store", "feat/TAK-57-api"): 1},
                        approved={2: ["james"]})
        board = FakeBoard()
        run(gl, board)
        [card] = created_of(board, "sync")
        self.assertTrue(card.blocked)

    def test_round_card_merges_the_target_before_pushing(self):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [{"id": "d1", "notes": [note(1, "bob")]}]})
        board = FakeBoard()
        run(gl, board)
        [(_, _, card)] = board.created
        self.assertIn("git merge --no-ff origin/main", card.body)
        self.assertNotIn("never merge another branch in", card.body)


T1_EPOCH = 1795176000.0  # T1


class RoundTiming(unittest.TestCase):
    def _gl(self, at, system=()):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [{"id": "d1", "notes": [note(1, "bob", at=at)]}]})
        for body in system:
            gl.discussions[1].append({"id": "s", "notes": [note(50, "bob", body, at=at, system=True, resolvable=False)]})
        return gl

    def _run_at(self, gl, now):
        board = FakeBoard()
        Steward(SETTINGS, GitLab(ME, gl), board, clock=lambda: now).run()
        return board

    def test_round_waits_while_the_reviewer_is_still_commenting(self):
        board = self._run_at(self._gl(T1), T1_EPOCH + 600)  # ten minutes after the comment
        self.assertEqual(board.created, [])
        board = self._run_at(self._gl(T1, system=["approved this merge request"]), T1_EPOCH + 600)
        self.assertEqual(len(board.created), 1)  # an approval also ends the review

    def test_round_starts_once_the_reviewer_has_been_quiet(self):
        board = self._run_at(self._gl(T1), T1_EPOCH + 1800)
        self.assertEqual(len(board.created), 1)

    def test_submitted_review_starts_the_round_at_once(self):
        board = self._run_at(self._gl(T1, system=["requested changes"]), T1_EPOCH + 60)
        self.assertEqual(len(board.created), 1)


PLAN = """mr-steward reply plan
- d1: class=blocking, resolve=yes, fix=abc123
  Fixed in abc123.
  The test now covers it.
- d2: class=question, resolve=no, fix=none
  This is the existing behaviour; see foo.ts:12.
- d3: class=nit, resolve=yes, fix=deferred:TAK-99
  Moved to TAK-99 so this approved MR isn't pushed again.
- s1: class=question, resolve=yes, fix=none
  (no reply) Bot summary.

Checks: all pass.
"""
ROUND = f"<!-- mr-steward:round {REPO}!1 n=1 -->\nthe newest unanswered note was `7` when"


class Publish(unittest.TestCase):
    def _setup(self, plan=PLAN, d1_notes=None):
        gl = FakeGitLab(mine=[mr_json(1, ME)], discussions={1: [
            {"id": "d1", "notes": d1_notes or [note(5, "bob", "null check missing")]},
            {"id": "d2", "notes": [note(6, "carol", "why this way?")]},
            {"id": "d3", "notes": [note(7, "max", "nit: rename x\nmore")]},
            {"id": "s1", "notes": [note(4, "bot", "summary", resolvable=False)]},
        ]})
        board = FakeBoard()
        cid = board.add("takeoff", "TAK-57 repo!1 feedback round 1", ROUND, "review")
        board.comment("takeoff", cid, "an older comment")
        if plan:
            board.comment("takeoff", cid, plan)
        return gl, board, cid

    def _publish(self, gl, board, cid):
        return publish(GitLab(ME, gl), board, "takeoff", cid, ME)

    def test_posts_replies_and_resolves_without_writing_the_board(self):
        gl, board, cid = self._setup()
        out = self._publish(gl, board, cid)
        self.assertEqual(out.errors, [])
        posts = gl.wrote("POST", "/notes")
        self.assertEqual([w[1].split("/discussions/")[1] for w in posts], ["d1/notes", "d2/notes", "d3/notes"])
        self.assertEqual(posts[0][2], [("body", "Fixed in abc123.\nThe test now covers it.")])
        self.assertEqual([w[1].rsplit("/", 1)[1] for w in gl.wrote("PUT", "/discussions/")], ["d1", "d3"])
        self.assertEqual(board.created, [])
        no_forbidden_writes(self, gl)

    def test_publishes_where_listing_the_board_fails(self):
        # A Kanban worker's shell can't run `kanban list`, which writes before listing.
        gl, board, cid = self._setup()
        board.cards = lambda name: self.fail("publish listed the board")
        self.assertEqual(self._publish(gl, board, cid).errors, [])

    def test_rerun_skips_what_already_landed(self):
        gl, board, cid = self._setup(d1_notes=[note(5, "bob", resolved=True), note(20, ME, "Fixed", resolved=True)])
        out = self._publish(gl, board, cid)
        self.assertNotIn("d1", out.posted)
        self.assertNotIn("d1", out.resolved)

    def test_reply_from_an_earlier_round_does_not_count(self):
        gl, board, cid = self._setup(d1_notes=[note(5, "bob"), note(6, ME, "old answer"), note(7, "bob", "still no")])
        self.assertIn("d1", self._publish(gl, board, cid).posted)

    def test_unknown_thread_fails_and_files_nothing(self):
        gl, board, cid = self._setup(plan=PLAN.replace("- d2:", "- dX:"))
        out = self._publish(gl, board, cid)
        self.assertEqual(out.errors, [f"dX: no such thread on {REPO}!1"])
        self.assertEqual(board.created, [])

    def test_missing_plan_fails(self):
        gl, board, cid = self._setup(plan=None)
        self.assertTrue(self._publish(gl, board, cid).errors)
        self.assertEqual(gl.writes, [])

    def _followups(self, board):
        return [card for _, _, card in board.created if "deferred nits" in card.title]

    def test_check_files_deferred_nits_once_the_round_is_done(self):
        gl, board, cid = self._setup()
        board._set("takeoff", cid, "done")
        run(gl, board)
        [card] = self._followups(board)
        self.assertTrue(card.blocked)
        self.assertIsNone(card.assignee)
        self.assertIn("TAK-99", card.title)
        self.assertIn("#note_7", card.body)
        self.assertIn("@max: nit: rename x", card.body)
        run(gl, board)
        self.assertEqual(len(self._followups(board)), 1)

    def test_archived_followup_is_not_filed_again(self):
        gl, board, cid = self._setup()
        board._set("takeoff", cid, "done")
        run(gl, board)
        [(_, fid, _)] = [c for c in board.created if "deferred nits" in c[2].title]
        board._set("takeoff", fid, "archived")
        board.created.clear()
        run(gl, board)
        self.assertEqual(self._followups(board), [])

    def test_check_waits_while_the_round_is_open(self):
        gl, board, _ = self._setup()
        run(gl, board)
        self.assertEqual(self._followups(board), [])

    def test_plan_parsing(self):
        [a, b, c, d] = parse_plan(PLAN)
        self.assertEqual((a.thread, a.kind, a.resolve, a.reply), ("d1", "blocking", True, "Fixed in abc123.\nThe test now covers it."))
        self.assertFalse(b.resolve)
        self.assertEqual(c.deferred_to, "TAK-99")
        self.assertIsNone(d.reply)


if __name__ == "__main__":
    unittest.main()
