---
name: mr-steward
description: Use when working an mr-steward feedback round or review card.
---

# MR steward

The hourly `mr-steward` check creates two kinds of Kanban cards from GitLab activity. This skill says how to work them. The card body names which procedure applies, the MR, the branches and the reviewer profile; read it first.

GitLab writes go through `glab` and post under Nick's account. Do not add a bot marker to anything you post. Never approve, merge, rebase, or force-push.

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

1. Review `origin/<source>..HEAD` with `code-review` against the repo standards and the Jira ticket, and re-run the checks the card names yourself.
2. Read the latest `mr-steward reply plan` comment on the card. Judge each reply: is it accurate, does it answer the comment, is the resolve decision right?
3. If anything falls short, request changes with specifics. The card returns to the implementer, whose commits are kept.
4. On approval, publish in the order the card gives. Each step is safe to repeat:
   - **Push:** `git fetch origin <source>`, then skip the push if `git merge-base --is-ancestor HEAD origin/<source>` succeeds. If the push is rejected because the branch moved, `git fetch`, `git merge origin/<source>` (never rebase), re-run the checks, and push once more. If it fails again, request changes with the error.
   - **Replies:** for each thread, first GET the discussion. Skip it if it already has a note by Nick's account with an ID above the round base note ID in the card. Otherwise post the plan's text exactly: `glab api --method POST "projects/<url-encoded project>/merge_requests/<iid>/discussions/<id>/notes" -f body=...`. For general (unresolvable) comments, reply the same way in their discussion.
   - **Resolve:** resolve each thread marked resolve=yes: `glab api --method PUT ".../discussions/<id>" -F resolved=true`. Leave disputed human threads open.
   - **Record:** make the single Jira comment (or MR note) the card names, listing threads, commit SHA and verdict.
5. Complete the card with the commit SHA and a one-line outcome per thread.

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

## Never

- Approve or merge an MR, or set the reviewer state to approved.
- Push to someone else's branch.
- Rebase, force-push, or merge the target branch into an MR branch.
- Resolve a human's thread when you disagreed with it and changed nothing.
