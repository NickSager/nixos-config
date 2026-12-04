---
name: mr-steward
description: Use when working an mr-steward feedback round or review card.
---

# MR steward

The hourly `mr-steward` check creates Kanban cards from GitLab activity: feedback rounds, review cards, sync cards, CI fix cards, and reviewer suggestions. It also makes these GitLab changes itself: it adds a stacked MR's parent as a merge blocker, moves a child to its merged parent's target when GitLab didn't. It makes a sync card when a stacked MR's parent moves or merges, and when any MR conflicts with its target. A round card waits until the reviewer has been quiet for 30 minutes or has submitted their review, so one review becomes one round. Stale or missing pipelines are reported by the standup, not by the check. This skill says how to work them. The card body names which procedure applies, the MR, the branches and the reviewer profile; read it first.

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
   - **Nit** (see *Blocking or nit* below): fix it when this round pushes anyway. When every thread in the round is a nit or a question and the MR already has an approval, push nothing. Instead, put the nits on a follow-up Jira ticket: one per MR, created in the MR's Jira project the first time and linked to the MR's ticket, then reused. Plan each nit as `fix=deferred:<ticket key>`, resolve=yes, with a reply naming the ticket. Once the round card is done, the hourly check files a blocked follow-up card on the board listing them, so the deferral shows on the board and Nick sees it, not only in Jira. A push resets approvals, so a nit alone never earns one.
   - **"Use the shared X instead of Y":** satisfy the reason the reviewer gives (provider-neutral, one shared interface), not just the function they name. Nothing from Y may remain: no imports, no types, no shapes converted back into Y's format, no dependency. A card brief that says "keep the stored shape" or "remove only Y's client" contradicts the request; block and ask. Add a test that fails if Y comes back (an import rule in the package's boundaries test). Routing calls through the wrapper and then converting its answers back into Y's types loses every benefit the reviewer asked for, and they will ask again.
   - **Cross-MR merge-order note:** confirm it against the other MR's diff; draft an acknowledgement.
   - **Needs a design or scope decision:** stop. Block the card with the question, the options and your recommendation. Nick answers on the card.
   - **Summaries and status notes** (a reviewer's "LGTM with a few comments" overview, a bot's coverage note, an "approval-held note withdrawn" notice, a bot failure notice): reply if a reply adds anything, then resolve=yes. They are never findings, and left open they only clutter the MR before merge.
   - **Suggestions you decline** (an optional idea, not a defect): reply with the reason and resolve=yes. Leave a decline open (resolve=no) only when the reviewer marked it blocking or it disputes a defect they reported; the reviewer then closes it.
   - **Automated review bot thread** (author matches `project_<id>_bot…` or the body has a `droid-review` marker): treat the same, except that a concern you can prove wrong from the code gets a reply and is resolved, because no one will come back to it.
   **Blocking or nit.** Give each thread one class in the reply plan:
   - `blocking`: a defect (wrong behaviour, missing check, broken contract, failing test, security), a request the reviewer marks blocking or "must", or anything the repo's AGENTS.md rules require.
   - `nit`: style, naming, wording, a comment, an optional idea, anything marked `nit:`, `optional`, `minor`, `suggestion:` or `non-blocking`, and a bot finding rated low or info. On an approved MR, a comment from the approver that names no defect is a nit.
   - `question`: asks for an explanation only; answer it, no change.
   When unsure, pick `blocking` and say why in one line. Read approvals with `glab api ".../merge_requests/<iid>/approvals"` (`approved_by`).
5. Commit with conventional-commit messages that include the Jira key. Run every check the card names. For each fix, name the test that fails without it. Do not push.
6. Post the **reply plan** as one `kanban_comment`, in full on every pass (after changes are requested too):

   ```
   mr-steward reply plan
   - <thread id>: class=blocking|nit|question, resolve=yes|no, fix=<sha, none, or deferred:<ticket key>>
     <reply text exactly as it should be posted, indented; it may run several lines>
   ```

   The publish script reads this comment, so keep the format exact: each reply indented under its thread line, `(no reply)` as the reply only for summaries and status notes. Every other thread gets a reply. Notes for the reviewer go after the last thread, unindented.

   Then call `kanban_request_review` with the reviewer from the card body, pasting the check results.

### Reviewer

1. Review `origin/<source>..HEAD` with `code-review` against the repo standards and the Jira ticket, and re-run the checks the card names yourself. Then run `gitlab-mr-review-local` on the same range: it is the review team that posts on the MR after a push, so its findings here are the next round's comments. Any real finding from either review means request changes. Loop locally as many times as needed; every push resets approvals and starts another reviewer pass, so a round publishes once, only after both reviews are clean.
   Also check the MR description still matches the change (rollback, testing, scope); fix it with `glab api -X PUT .../merge_requests/<iid> -f description=...` at publish, which resets nothing.
2. Read the latest `mr-steward reply plan` comment on the card. Judge each reply: is it accurate, does it answer the comment, is the resolve decision right, is the class right? A defect filed as a nit, or a round that pushes only nits on an approved MR, means request changes.
3. If anything falls short, request changes with specifics. The card returns to the implementer, whose commits are kept.
4. On approval, publish in the order the card gives. Each step is safe to repeat:
   - **Bring in the target:** follow the card's "Before publishing" step. If the target merges cleanly, merge it and re-run the checks so this push carries both. If it conflicts, do not push: request changes with the conflicting files, or block for Nick when they are hand-written.
   - **Push:** `git fetch origin <source>`, then skip the push if `git merge-base --is-ancestor HEAD origin/<source>` succeeds. If the push is rejected because the branch moved, `git fetch`, `git merge origin/<source>` (never rebase), re-run the checks, and push once more. If it fails again, request changes with the error.
   - **Replies, resolves and deferred nits:** run `python3 ~/.hermes/scripts/mr-steward-publish.py`. It reads the latest reply plan on this card, posts each reply not already posted this round and resolves each thread marked resolve=yes. It doesn't file the follow-up card for `fix=deferred:` nits: a worker's shell may not write to the board, so the hourly check files it after the round card is done. It exits non-zero and names each thread that failed; fix the cause and run it again, since it skips what already landed. Never post or resolve threads by hand. Threads marked resolve=no stay open: a disputed defect or blocking thread, or one waiting on later work.
   - **Record:** make the single Jira comment (or MR note) the card names, listing threads, commit SHA and verdict.
5. Complete the card with the commit SHA, the publish script's output, and a one-line outcome per thread. Don't complete it until the script exits 0.

## Sync card (cards marked `mr-steward:sync`)

Nick's MR is stacked and its target branch moved (the parent got new commits, or the parent merged and the MR now targets `main`), or the MR conflicts with its target. When the MR already has approvals, the card is created blocked with a **Waiting for Nick** note, because the push resets them; work it only after Nick unblocks it. Bring the target in by **merge**, never rebase: squash-on-merge turns the branch into one commit on `main`, so `main` stays one logical commit per ticket in dependency order.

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
4. `kanban_request_review`. The reviewer reviews `origin/<source>..HEAD`, follows the card's "Before publishing" step, re-runs the checks, pushes normally (same moved-branch rule as sync), and completes the card with the pipeline link. A merge-train failure on a change that `main` broke goes to Nick as a block, not a fix.

## Reviewer question (cards marked `mr-steward:reviewers`)

Created blocked for Nick, with no assignee. The check requests no reviews itself: the card suggests the project team and any configured or sole code owner, and lists code-owner sections it couldn't settle, with candidates. Nick adds reviewers on GitLab and completes it. If a worker ever picks one up, block it again and change nothing.

**Requesting a review is Nick's step, always.** No card, worker or script adds, swaps or re-adds an MR reviewer (`reviewer_ids`, `glab mr create --reviewer`, `glab mr update --reviewer`, `/assign_reviewer`), even a sole code owner or the project team. Need one? Block the card with the suggestion and wait for Nick. Removing a reviewer is also his call.

## Draft and Jira rules (all cards)

- A stacked MR (one targeting another ticket's branch) is opened as a draft, and its card records the local check results as "local only; CI pending: stacked on `<target>`". The check adds the parent MR as a merge blocker and suggests reviewers to Nick.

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
   - `kanban_comment` exactly `mr-steward reviewed head <sha>; open threads: <ids>`, then `kanban_schedule` with a reason whose first line is the verdict: `Waiting on author: changes requested as Nick, <n> threads: <gist>; <gist>` (a few words per thread, plain language). On the next lines give each thread's link (`<MR URL>#note_<id>`) and its gist in one sentence, then anything you left for Nick to decide. The reason becomes the card's summary and the notification text, so it must stand alone.
6. If the MR is clean (none of your threads remain open and you found nothing new): `kanban_comment` the `reviewed head` line, then `kanban_block` with a reason whose first line is `Ready for Nick's review: no findings; <one-line gist of what you checked> <MR URL>`, followed by the summary of what you checked and anything left for Nick to decide. On a card released from `Approved by Nick`, put `approval reset by new push; ` right after `no findings; `. Do not post or approve. The GitLab reviewer state stays as it is for Nick to change. A card blocked this way is Nick's prompt to do his human review; he completes the card when he's done. If Nick's GitLab reviewer state still shows "requested changes" from an earlier round, say so in the verdict line so he clears it when he reviews.
7. **Block only for step 6.** A review card is blocked only when it is ready for Nick's human review with no changes requested. Anything with findings is scheduled `Waiting on author` (step 5). A question for Nick never blocks a review card. With findings, start the step 5 reason `Waiting on author: decision needed: <question in a few words>; changes requested as Nick, <n> threads: ...` and give the options and your recommendation under it; the card stays scheduled, so an author push still brings it back for review. On a clean review, put it under "left for Nick to decide" in the step 6 reason. On every run, re-read the decisions in the card's latest reason: carry open ones forward, and for each one the author's new commits or replies settled, add a line `Decision settled: <question> -> <what the author did>` and start the verdict line with `decision settled: <question in a few words>; ` so Nick sees it in the notification. This overrides the general advice elsewhere in this skill to block and ask.

The check releases a parked card when the author pushes or replies, and completes the card when the MR merges or closes. When Nick approves, the check parks the card as scheduled `Approved by Nick; watching for new pushes`; a later push releases it like any other, and a clean re-review blocks it again for Nick to re-approve, saying in the verdict that the push reset his approval. The check sends Nick one macOS notification per verdict and records it with a `mr-steward notified Nick` card comment: "Review ready for you" when a review card is blocked with a reason starting `Ready for Nick's review`, and "Changes requested as you" when it is scheduled with a reason starting `Waiting on author` ("Decision needed from you" when that reason continues `: decision needed:`). The notification shows the reason's first line, so keep both prefixes exact and put the verdict right after them. A blocked card stays blocked until Nick acts or the MR closes. If Nick completes a review card, no new one is made for that MR. Archiving it doesn't change that.

## Answering Nick's status questions about the steward

- **"Can't GitLab merge `main` in for us?"** No. The Rebase button only works when nothing conflicts, and it rewrites the branch, which resets approvals anyway. Merge trains and merged-results pipelines only *test* the MR against `main`; they never change the branch. Show the conflict with `git merge-tree --write-tree origin/main origin/<source>` (non-zero exit means conflicts) or `has_conflicts` from `/changes`, then do the merge on a sync card or with Nick's go-ahead.
- **Stuck round card.** If the card says `ready` but `respawn_guarded blocker_auth` keeps appearing in its Events, `block` then `unblock` the card to clear the old usage-limit error (see `om-standup`). When the work needs extra steps (a `main` merge, decisions Nick just made), post them as a card comment first so the respawned worker picks them up.
- **"Has the steward picked up MR X?"** Search every board, archived cards included, before saying no: `for b in default takeoff; do hermes kanban --board $b list --archived --json; done`, and grep for the MR iid. Project MRs live on the project board, not `default`, so a default-only check misses them.
- `hermes kanban show` truncates long block reasons and worker output. Read them in full from the board's SQLite: `sqlite3 ~/.hermes/kanban/boards/<board>/kanban.db "select kind,payload from task_events where task_id='<id>' and kind in ('blocked','commented') order by id desc limit 3"` and `select author,body from task_comments where task_id='<id>'`.
- **"Where is the AI review feedback?"** A clean review posts nothing to GitLab, so its findings and open questions exist only in the card's block reason. Say so, and separate them from other AI reviewers' MR notes (another engineer's review-team coverage note, the company review bot), noting which commit each one reviewed.
- **Open-thread counts.** Count every resolvable discussion that isn't resolved, summary comments included ("LGTM with minor nits" is resolvable), so your number matches GitLab's "N of M resolved". Filing summaries as plain notes makes you report 0 open when GitLab shows one.
- **No open sync card but the MR conflicts with `main`.** The check makes one on its next run (GitLab's `has_conflicts` can lag a few minutes after a push). Make one by hand only when it can't, for example to add Nick's authorization for a hand-written conflict:
  1. List the MR's cards (`--archived` included) and copy the body of its latest `mr-steward:sync` card: `sqlite3 ~/.hermes/kanban/boards/<board>/kanban.db "select body from tasks where id='<old>'"`, plus its `workspace_kind, branch_name, project_id, skills`.
  2. Swap in the current `origin/main` SHA, a new throwaway branch `mr-steward/<repo>-<iid>-sync-<sha10>`, and a merge message naming the reason.
  3. If the conflict is in a hand-written file, append a section headed "Nick's authorization for this conflict" with the exact resolution, the checks, and "any other conflict blocks the card". Without it, the implementer correctly blocks.
  4. `hermes kanban --board <board> create "<title>" --body-file <file> --assignee work-implementer --skill mr-steward --project <id> --workspace worktree --branch <branch>`.
  Write the body with `write_file`, not a heredoc or `sed` in the shell command: the body contains `git push origin HEAD:<branch>` and `main`, which trips Nick's push deny rule when it appears in command text.
- **Shared restart-token conflicts** (e.g. `qxo.com/sync-hash` in the gateway `values.yaml`). Every route or auth ConfigMap change bumps one value, so two MRs touching the gateway always conflict there. Resolve by keeping every dated comment from both sides in date order and setting one new value that names both changes. It's a one-line fix, but it's hand-written, so it needs the authorization section above.
- **Explaining options.** Each option's reason must stand on its own and match what the option actually changes. Don't justify an option with the state of a sibling MR ("the gateway route hasn't merged yet"): sibling MRs are expected to merge, so plan as if they have.
- **"Who added these reviewers?"** Not the check any more: it only suggests them. A request in GitLab's system notes under Nick's account was Nick, or an older steward build (its cron output in `~/.hermes/cron/output/<job id>/` logs `add reviewers ...`). Unexpected code-owner sections usually mean the branch's diff against its target grew, e.g. a merge that pulled a newer `main` into a stacked branch whose parent is behind. Check the changed-file count before suggesting reviewers; syncing the parent with `main` or retargeting after the parent merges removes those sections, and their reviewer-question cards can be closed instead of answered.

## Never

- Approve or merge an MR, or set the reviewer state to approved.
- Write a teammate's change for them. When Nick asks to answer an author's question ("fix here or follow-up?"), post the answer as a comment naming what to change, and stop: no worktree, patch or branch on their MR.
- Push to someone else's branch, unless the card body states Nick's explicit authorization for that card. A sync on a teammate's branch whose conflict is not additive (main replaced an API or schema the branch builds on) is rework for the author: block with the conflicting files, what changed, and a recommendation, never rewrite their feature.
- Rebase or force-push. A target branch is merged in only on a sync card or by a card's "Before publishing" step.
- Create or retry a pipeline; pipelines come only from pushes.
- Resolve a human's blocking thread, or one disputing a defect, when you disagreed with it and changed nothing.
