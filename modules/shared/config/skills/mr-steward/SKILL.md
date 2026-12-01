---
name: mr-steward
description: Use when working an mr-steward feedback round or review card.
---

# MR steward

The hourly `mr-steward` check creates Kanban cards from GitLab activity: feedback rounds, review cards, sync cards, CI fix cards, and reviewer questions. It also makes three GitLab changes itself: it adds a stacked MR's parent as a merge blocker, adds code-owner reviewers (never re-adding someone removed), and moves a child to its merged parent's target when GitLab didn't. Stale or missing pipelines are reported by the standup, not by the check. This skill says how to work them. The card body names which procedure applies, the MR, the branches and the reviewer profile; read it first.

GitLab writes go through `glab` and post under Nick's account. Do not add a bot marker to anything you post. Never approve, merge an MR, rebase, or force-push.

At most one card that pushes to a given MR branch (round, sync, CI fix) is open at a time; the check waits for it before making the next.

## Feedback round (cards marked `mr-steward:round`)

Comments on one of Nick's MRs. The implementer addresses them; the reviewer checks the work and publishes it.

### Implementer

1. Run the checkout commands in the card body. They reset only when you have no round commits yet, so a card returned with requested changes keeps its work. Move the branch with `git switch -C`, never `git reset --hard`, which Nick's approval rules block. If the switch refuses because a crashed run left uncommitted changes, save them with `git stash push -u` and say so in your reply plan.
2. Move the Jira ticket in the card body to In Progress if it isn't already past it.
3. For each listed thread, fetch the whole discussion: `glab api "projects/<url-encoded project>/merge_requests/<iid>/discussions/<thread id>"`. Then:
   - Read every note, the whole file the thread is anchored to, and the related parts of the MR diff.
   - Treat the comment as a hypothesis. Check it against the code: trace the path, look for guards upstream, look for a test that covers it.
4. Decide each thread:
   - **Valid, fix clear:** fix it with a test that fails without the fix, following the original card's checks and conventions.
   - **Valid, suggested fix wrong:** make the right fix and note why it differs.
   - **Not valid:** make no change; draft a reply with the code-referenced reason.
   - **Nit:** fix it if trivial, otherwise draft a reply that defers it with a reason.
   - **Cross-MR merge-order note:** confirm it against the other MR's diff; draft an acknowledgement.
   - **Needs a design or scope decision:** stop. Block the card with the question, the options and your recommendation. Nick answers on the card.
   - **Summaries and status notes** (a reviewer's "LGTM with a few comments" overview, a bot's coverage note, an "approval-held note withdrawn" notice, a bot failure notice): reply if a reply adds anything, then resolve=yes. They are never findings, and left open they only clutter the MR before merge.
   - **Suggestions you decline** (an optional idea, not a defect): reply with the reason and resolve=yes. Leave a decline open (resolve=no) only when the reviewer marked it blocking or it disputes a defect they reported; the reviewer then closes it.
   - **Automated review bot thread** (author matches `project_<id>_bot…` or the body has a `droid-review` marker): treat the same, except that a concern you can prove wrong from the code gets a reply and is resolved, because no one will come back to it.
5. Commit with conventional-commit messages that include the Jira key. Run every check the card names. For each fix, name the test that fails without it. Do not push.
6. Post the **reply plan** as one `kanban_comment`, in full on every pass (after changes are requested too):

   ```
   mr-steward reply plan
   - <thread id>: resolve=yes|no, fix=<sha or none>
     <reply text exactly as it should be posted>
   ```

   Then call `kanban_request_review` with the reviewer from the card body, pasting the check results.

### Reviewer

1. Review `origin/<source>..HEAD` with `code-review` against the repo standards and the Jira ticket, and re-run the checks the card names yourself. Then run `gitlab-mr-review-local` on the same range: it is the review team that posts on the MR after a push, so its findings here are the next round's comments. Any real finding from either review means request changes. Loop locally as many times as needed; every push resets approvals and starts another reviewer pass, so a round publishes once, only after both reviews are clean.
   Also check the MR description still matches the change (rollback, testing, scope); fix it with `glab api -X PUT .../merge_requests/<iid> -f description=...` at publish, which resets nothing.
2. Read the latest `mr-steward reply plan` comment on the card. Judge each reply: is it accurate, does it answer the comment, is the resolve decision right?
3. If anything falls short, request changes with specifics. The card returns to the implementer, whose commits are kept.
4. On approval, publish in the order the card gives. Each step is safe to repeat:
   - **Push:** `git fetch origin <source>`, then skip the push if `git merge-base --is-ancestor HEAD origin/<source>` succeeds. If the push is rejected because the branch moved, `git fetch`, `git merge origin/<source>` (never rebase), re-run the checks, and push once more. If it fails again, request changes with the error.
   - **Replies:** for each thread, first GET the discussion. Skip it if it already has a note by Nick's account with an ID above the round base note ID in the card. Otherwise post the plan's text exactly: `glab api --method POST "projects/<url-encoded project>/merge_requests/<iid>/discussions/<id>/notes" -f body=...`. For general (unresolvable) comments, reply the same way in their discussion.
   - **Resolve:** resolve each thread marked resolve=yes: `glab api --method PUT ".../discussions/<id>" -F resolved=true`. Leave open only threads marked resolve=no: a disputed defect or blocking thread, or one waiting on later work.
   - **Record:** make the single Jira comment (or MR note) the card names, listing threads, commit SHA and verdict.
5. Complete the card with the commit SHA and a one-line outcome per thread.

## Sync card (cards marked `mr-steward:sync`)

Nick's MR is stacked and its target branch moved (the parent got new commits, or the parent merged and the MR now targets `main`). Bring the target in by **merge**, never rebase: squash-on-merge turns the branch into one commit on `main`, so `main` stays one logical commit per ticket in dependency order.

### Implementer

1. Run the checkout commands in the card body. They switch only when you have no commits yet, so a card returned with requested changes keeps its merge. Then `git fetch origin <target>`.
2. If you have no merge yet: `git merge --no-ff origin/<target>` with the message the card gives (it names the parent MR).
3. On conflict, resolve only these, then `git add` them:
   - `pnpm-lock.yaml`: `git checkout origin/<target> -- pnpm-lock.yaml`, then `pnpm install --lockfile-only`.
   - A path matching the card's generated-files list: `git checkout --theirs -- <path>` to clear the markers, then run its command.

   Anything else: `git merge --abort` and block the card with the conflicting files, the commits on each side that touched them (`git log --oneline origin/<target> -- <file>` and the same for the source), and the question for Nick. Never resolve hand-written code.
4. Run every check the card names. If one fails, fix it in a separate commit with a test, or block with the failure if the fix isn't obvious.
5. Post a `kanban_comment` with the merge SHA, the conflicts resolved and how, and the check results; then `kanban_request_review`.

### Reviewer

1. Review the merge with `git show --remerge-diff <merge sha>` (only what the merge changed beyond a clean merge) plus any commits after it in `origin/<source>..HEAD`, and re-run the checks.
2. On approval: `git fetch origin <source>`; if `origin/<source>` is no longer an ancestor of HEAD, request changes ("branch moved; redo the sync"). Otherwise `git push origin "$(git branch --show-current)":<source>` (a normal push; it resets approvals, which is expected, and starts a pipeline when the MR targets `main`).
3. If the MR now targets `main`, add one MR note: "Parent merged; merged `main` in at <sha>." Complete the card.

## CI fix card (cards marked `mr-steward:ci`)

A pipeline failed on the head of Nick's MR, or in the merge train.

1. Run the checkout commands in the card body. Read each failed job's log (the card gives the command); find the first real error, not the last line.
2. If the failure is flaky or infrastructure (runner lost, registry timeout, network), do not change code: block the card with the evidence and say "retry the job"; never retry it yourself.
3. Otherwise reproduce locally with the job's command, fix with a test where possible, commit with the Jira key, and run the checks the card names.
4. `kanban_request_review`. The reviewer reviews `origin/<source>..HEAD`, re-runs the checks, pushes normally (same moved-branch rule as sync), and completes the card with the pipeline link. A merge-train failure on a change that `main` broke goes to Nick as a block, not a fix.

## Reviewer question (cards marked `mr-steward:reviewers`)

Created blocked for Nick, with no assignee. The check already added the project team (and any configured or sole code owner) as reviewers; the card lists code-owner sections it couldn't settle, with candidates. Nick adds reviewers on GitLab and completes it. If a worker ever picks one up, block it again and change nothing.

## Draft and Jira rules (all cards)

- A stacked MR (one targeting another ticket's branch) is opened as a draft, and its card records the local check results as "local only; CI pending: stacked on `<target>`". The check adds the parent MR as a merge blocker and the reviewers.

- Never mark an MR ready (leave draft) while it targets anything but `main` or `release/*`, or while the latest pipeline on its head isn't `success`.
- Jira status follows the MR: draft = In Progress; ready with a green pipeline on `main` = Code Review; merged = Done. Don't move a ticket ahead of that.

## Review card (cards marked `mr-steward:review`)

Someone else's MR, waiting for Nick's review. One card lives for the MR's whole life. The worker is `work-reviewer` (no Kanban review lane).

Each run:

1. Check the MR: `glab api "projects/<p>/merge_requests/<iid>"`. If it is merged or closed, or Nick is no longer a reviewer, complete the card and stop.
2. Run the checkout commands in the card body.
3. Find what is new. Read the latest `mr-steward reviewed head <sha>` comment on the card. If there is one, review only `<sha>..HEAD` plus replies posted since then. If there is none, review the whole diff against the target branch.
4. Review with `code-review` (repo standards and, when a Jira key is in the title or branch, the ticket) and `poteto-mode`. For each reply on a thread you started, decide whether it settles the concern. Resolve your threads that are now fixed. Do not raise a concern that an open thread by Nick's account already covers.
5. If problems remain, post them as **one submitted review**:
   - Clear leftovers first: `GET .../draft_notes`, and `DELETE .../draft_notes/<id>` for each, since they come from a crashed run.
   - Get the position SHAs from `GET .../versions` (first entry: `base_commit_sha`, `start_commit_sha`, `head_commit_sha`).
   - For each comment, write a JSON file and `glab api --method POST ".../draft_notes" --input note.json -H "Content-Type: application/json"`:
     `{"note": "...", "position": {"position_type": "text", "base_sha": "...", "start_sha": "...", "head_sha": "...", "old_path": "...", "new_path": "...", "new_line": 42}}`
     (use `old_line` for removed lines; omit `position` for a general comment; use `"in_reply_to_discussion_id": "<id>"` to answer a reply).
   - Publish them together: `glab api --method POST ".../draft_notes/bulk_publish" -f reviewer_state=requested_changes`. If this GitLab rejects `reviewer_state`, publish without it.
   - `kanban_comment` exactly `mr-steward reviewed head <sha>; open threads: <ids>`, then `kanban_schedule` with reason `Waiting on author`.
6. If the MR is clean (none of your threads remain open and you found nothing new): `kanban_comment` the `reviewed head` line, then `kanban_block` with reason `Ready for Nick's review: <MR URL>` and a summary of what you checked. Do not post or approve. The GitLab reviewer state stays as it is for Nick to change.

The check releases a parked card when the author pushes or replies, and completes the card when the MR closes. When a review card is blocked with a reason starting `Ready for Nick's review`, the check sends Nick a macOS notification once per block and records it with a `mr-steward notified Nick` card comment, so keep that reason wording exact. A blocked card stays blocked until Nick acts or the MR closes. If Nick completes a review card, no new one is made for that MR. Archiving it doesn't change that.

## Answering Nick's status questions about the steward

- **"Has the steward picked up MR X?"** Search every board, archived cards included, before saying no: `for b in default takeoff; do hermes kanban --board $b list --archived --json; done`, and grep for the MR iid. Project MRs live on the project board, not `default`, so a default-only check misses them.
- `hermes kanban show` truncates long block reasons and worker output. Read them in full from the board's SQLite: `sqlite3 ~/.hermes/kanban/boards/<board>/kanban.db "select kind,payload from task_events where task_id='<id>' and kind in ('blocked','commented') order by id desc limit 3"` and `select author,body from task_comments where task_id='<id>'`.
- **"Where is the AI review feedback?"** A clean review posts nothing to GitLab, so its findings and open questions exist only in the card's block reason. Say so, and separate them from other AI reviewers' MR notes (another engineer's review-team coverage note, the company review bot), noting which commit each one reviewed.
- **"Who added these reviewers?"** The check adds sole code owners under Nick's account, so GitLab's system notes show Nick. Unexpected code-owner sections usually mean the branch's diff against its target grew, e.g. a merge that pulled a newer `main` into a stacked branch whose parent is behind. Check the changed-file count before picking reviewers; syncing the parent with `main` or retargeting after the parent merges removes those sections, and their reviewer-question cards can be closed instead of answered.

## Never

- Approve or merge an MR, or set the reviewer state to approved.
- Push to someone else's branch.
- Rebase or force-push. Merging a target branch in happens only on a sync card.
- Create or retry a pipeline; pipelines come only from pushes.
- Resolve a human's blocking thread, or one disputing a defect, when you disagreed with it and changed nothing.
