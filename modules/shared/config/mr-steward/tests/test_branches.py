"""Removing finished cards' `mr-steward/*` branches and worktrees, against real git repos."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mr_steward.branches import GitRepo  # noqa: E402
from mr_steward.forge import GitLab  # noqa: E402
from mr_steward.steward import Steward  # noqa: E402
from test_steward import ME, SETTINGS, FakeBoard, FakeGitLab, mr_json  # noqa: E402

GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
ROUND = "mr-steward/repo-7-n100"
REVIEW_MARK = "<!-- mr-steward:review group/repo!8 -->"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


def commit(cwd, name, text="x", message=None):
    (Path(cwd) / name).write_text(text)
    git(cwd, "add", name)
    git(cwd, "commit", "-qm", message or name)
    return git(cwd, "rev-parse", "HEAD")


class FinishedBranches(unittest.TestCase):
    def setUp(self):
        os.environ.update(GIT_ENV)
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        origin, self.repo = self.tmp / "origin.git", self.tmp / "repo"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(origin))
        git(self.tmp, "clone", "-q", str(origin), str(self.repo))
        commit(self.repo, "a")
        git(self.repo, "push", "-q", "origin", "HEAD:main", "HEAD:feat/x")
        git(self.repo, "fetch", "-q")
        self.board = FakeBoard()
        self.bundles = self.tmp / "bundles"

    def tearDown(self):
        subprocess.run(["chmod", "-R", "u+w", str(self.tmp)])
        subprocess.run(["rm", "-r", str(self.tmp)])

    def worktree(self, branch, name="wt"):
        path = self.tmp / name
        git(self.repo, "worktree", "add", "-q", "-b", branch, str(path), "origin/feat/x")
        return path

    def card(self, status, branch=None, workspace=None, body=""):
        return self.board.add("default", "card", body, status, branch, str(workspace) if workspace else None)

    def run_pass(self, state="opened", dry_run=False, reviews=()):
        gl = FakeGitLab(mrs={7: mr_json(7, ME, branch="feat/x", state=state)}, reviews=reviews)
        return Steward(SETTINGS, GitLab(ME, gl), self.board, dry_run=dry_run,
                       repo_at=lambda p: GitRepo.containing(p), bundle_dir=self.bundles).run()

    def branches(self):
        return git(self.repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/").split()

    def test_finished_pushed_round_loses_worktree_and_branch(self):
        wt = self.worktree(ROUND)
        self.card("archived", ROUND, wt)
        self.card("archived", workspace=self.repo)  # how the pass finds the repo once the worktree is gone
        out = self.run_pass()
        self.assertFalse(wt.exists())
        self.assertNotIn(ROUND, self.branches())
        self.assertEqual(out, [f"removed {ROUND}: card finished, every commit is on the remote"])

    def test_open_card_naming_the_branch_keeps_it(self):
        wt = self.worktree(ROUND)
        self.card("blocked", ROUND, wt)
        self.assertEqual(self.run_pass(), [])
        self.assertTrue(wt.exists())

    def test_open_card_working_in_the_worktree_keeps_it_without_a_branch_name(self):
        wt = self.worktree(ROUND)
        self.card("archived", ROUND, wt)
        self.card("ready", workspace=wt)  # a publish card pointed at the round's folder
        self.run_pass()
        self.assertIn(ROUND, self.branches())

    def test_uncommitted_changes_keep_it(self):
        wt = self.worktree(ROUND)
        (wt / "scratch").write_text("work")
        self.card("done", ROUND, wt)
        self.assertEqual(self.run_pass(), [])  # kept by the rule, not by git refusing
        self.assertIn(ROUND, self.branches())

    def test_unpushed_commit_on_an_open_mr_keeps_it(self):
        wt = self.worktree(ROUND)
        commit(wt, "fix")
        self.card("archived", ROUND, wt)
        self.run_pass()
        self.assertIn(ROUND, self.branches())

    def test_unpushed_commit_whose_mr_cannot_be_found_keeps_it(self):
        branch = "mr-steward/repo-9-n100"  # GitLab has no MR 9
        wt = self.worktree(branch)
        commit(wt, "fix")
        self.card("archived", branch, wt)
        self.run_pass()
        self.assertIn(branch, self.branches())

    def test_superseded_round_whose_change_landed_under_another_sha_goes(self):
        wt = self.worktree(ROUND)
        commit(wt, "fix", "same change")
        later = self.worktree("mr-steward/repo-7-n200", "later")
        commit(later, "fix", "same change", "fix, redone in round 2")  # same diff, new sha
        git(later, "push", "-q", "origin", "HEAD:feat/x")
        git(self.repo, "fetch", "-q")
        self.card("archived", ROUND, wt)
        self.card("blocked", "mr-steward/repo-7-n200", later)
        out = self.run_pass()
        self.assertNotIn(ROUND, self.branches())
        self.assertIn("mr-steward/repo-7-n200", self.branches())
        self.assertEqual(out, [f"removed {ROUND}: card finished, its commits landed on the MR branch"])

    def test_unpushed_commit_on_a_merged_mr_is_bundled_then_deleted(self):
        wt = self.worktree(ROUND)
        sha = commit(wt, "fix")
        self.card("archived", ROUND, wt)
        self.run_pass(state="merged")
        self.assertNotIn(ROUND, self.branches())
        [bundle] = list(self.bundles.iterdir())
        self.assertIn(sha, git(self.repo, "bundle", "list-heads", str(bundle)))

    def test_review_checkout_goes_and_its_fetched_ref_too(self):
        git(self.repo, "update-ref", "refs/mr-steward/review-8", "HEAD")
        wt = self.worktree("mr-steward/repo-review-8")
        commit(wt, "their-change")  # another author's MR head, never on our remotes
        self.card("done", "mr-steward/repo-review-8", wt, REVIEW_MARK)
        self.run_pass()
        self.assertNotIn("mr-steward/repo-review-8", self.branches())
        self.assertEqual(git(self.repo, "for-each-ref", "refs/mr-steward/"), "")

    def test_open_review_card_keeps_its_fetched_ref(self):
        git(self.repo, "update-ref", "refs/mr-steward/review-8", "HEAD")
        self.card("scheduled", workspace=self.repo, body=REVIEW_MARK)
        self.run_pass(reviews=[mr_json(8, "bob", branch="their/x")])
        self.assertNotEqual(git(self.repo, "for-each-ref", "refs/mr-steward/"), "")

    def test_primary_checkout_and_other_branches_are_left_alone(self):
        git(self.repo, "switch", "-q", "-c", ROUND)
        git(self.repo, "branch", "feat/mine", "origin/feat/x")
        self.card("archived", ROUND, self.repo)
        self.assertEqual(self.run_pass(), [])
        self.assertIn(ROUND, self.branches())
        self.assertIn("feat/mine", self.branches())

    def test_dry_run_changes_nothing(self):
        wt = self.worktree(ROUND)
        self.card("archived", ROUND, wt)
        out = self.run_pass(dry_run=True)
        self.assertTrue(wt.exists())
        self.assertIn(ROUND, self.branches())
        self.assertEqual(out, [f"would remove {ROUND}: card finished, every commit is on the remote"])


if __name__ == "__main__":
    unittest.main()
