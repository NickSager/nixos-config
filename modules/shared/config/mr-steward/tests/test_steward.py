"""Behaviour tests for the MR steward check.

Each test drives one pass of the check through a fake GitLab (fed GitLab-shaped
JSON through the real adapter) and an in-memory board, then asserts what the
board holds afterwards.
"""

import sys
import unittest
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mr_steward.board import Card, NewCard  # noqa: E402
from mr_steward.forge import GitLab, _concat_json  # noqa: E402
from mr_steward.steward import Settings, Steward, jira_key  # noqa: E402

ME = "nick"
REPO = "group/repo"
T0 = "2026-11-20T10:00:00.000Z"
T1 = "2026-11-20T12:00:00.000Z"  # after the park time below
PARKED = 1795168800.0  # 2026-11-20T11:00:00Z


def mr_json(iid, author, branch="feat/TAK-57-api", title="feat: TAK-57 api", state="opened"):
    return {
        "iid": iid, "title": title, "source_branch": branch, "target_branch": "main",
        "web_url": f"https://gitlab.com/{REPO}/-/merge_requests/{iid}",
        "author": {"username": author}, "state": state,
        "references": {"full": f"{REPO}!{iid}"},
    }


def note(nid, author, body="please fix", at=T0, system=False, resolvable=True, resolved=False):
    return {"id": nid, "author": {"username": author}, "body": body, "created_at": at,
            "system": system, "resolvable": resolvable, "resolved": resolved}


class FakeGitLab:
    """Answers `glab api` paths from a dict, the way `GitLab` calls them."""

    def __init__(self, mine=(), reviews=(), discussions=None, versions=None, mrs=None):
        self.mine, self.reviews = list(mine), list(reviews)
        self.discussions = discussions or {}
        self.versions = versions or {}
        self.mrs = mrs or {}

    def __call__(self, path):
        if path.startswith("merge_requests?author_username="):
            return self.mine
        if path.startswith("merge_requests?reviewer_username="):
            return self.reviews
        iid = int(path.split("/merge_requests/")[1].split("/")[0].split("?")[0])
        if "/discussions" in path:
            return self.discussions.get(iid, [])
        if "/versions" in path:
            return self.versions.get(iid, [])
        return self.mrs[iid]


@dataclass
class FakeBoard:
    boards: dict = field(default_factory=dict)
    parked: dict = field(default_factory=dict)
    blocks: dict = field(default_factory=dict)  # card id -> (time, reason)
    comments: dict = field(default_factory=dict)  # card id -> [(time, body)]
    created: list = field(default_factory=list)
    _n: int = 0

    def add(self, board, title, body, status):
        self._n += 1
        cid = f"t_{self._n}"
        self.boards.setdefault(board, []).append(Card(cid, title, body, status))
        return cid

    def cards(self, board):
        return list(self.boards.get(board, []))

    def parked_at(self, board, card_id):
        return self.parked.get(card_id)

    def create(self, board, card: NewCard):
        for c in self.boards.get(board, []):
            if card.idempotency_key in c.body:
                return c.id
        cid = self.add(board, card.title, card.body + f"\n<!-- key {card.idempotency_key} -->", "ready")
        self.created.append((board, cid, card))
        return cid

    def _set(self, board, card_id, status):
        self.boards[board] = [Card(c.id, c.title, c.body, status) if c.id == card_id else c
                              for c in self.boards[board]]

    def unblock(self, board, card_id, reason):
        self._set(board, card_id, "ready")

    def complete(self, board, card_id, summary):
        self._set(board, card_id, "done")
        return True

    def last_block(self, board, card_id):
        return self.blocks.get(card_id)

    def last_comment_at(self, board, card_id, prefix):
        stamps = [t for t, body in self.comments.get(card_id, []) if body.startswith(prefix)]
        return max(stamps) if stamps else None

    def comment(self, board, card_id, text):
        self.comments.setdefault(card_id, []).append((self.now, text))

    now: float = PARKED + 7200

    def status(self, board, card_id):
        return next(c.status for c in self.boards[board] if c.id == card_id)


SETTINGS = Settings(
    user=ME,
    default={"board": "default", "implementer": "impl", "reviewer": "rev"},
    jira_projects={"TAK": {"board": "takeoff"}},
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


READY = "Ready for Nick's review: https://gitlab.com/group/repo/-/merge_requests/5"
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
        self.assertEqual(subtitle, "repo!5")
        self.assertIn("TAK-57", message)
        self.assertEqual(board.status("takeoff", cid), "blocked")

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
    def test_paginated_pages_are_joined(self):
        self.assertEqual(_concat_json('[{"a":1}]\n[{"a":2}]'), [{"a": 1}, {"a": 2}])
        self.assertEqual(_concat_json('{"a":1}'), {"a": 1})

    def test_own_mrs_are_not_review_requests(self):
        gl = GitLab(ME, FakeGitLab(reviews=[mr_json(1, ME), mr_json(2, "bob")]))
        self.assertEqual([m.iid for m in gl.mrs_awaiting_my_review()], [2])

    def test_jira_key_from_branch_then_title(self):
        gl = GitLab(ME, FakeGitLab(mine=[mr_json(1, ME, branch="x", title="feat: ABC-12 y")]))
        self.assertEqual(jira_key(gl.my_open_mrs()[0]), "ABC-12")


if __name__ == "__main__":
    unittest.main()
