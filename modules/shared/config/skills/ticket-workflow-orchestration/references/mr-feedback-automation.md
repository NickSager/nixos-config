# MR feedback and review-request automation

Agreed design for turning MR activity into Kanban work. One generic skill plus one adapter per forge (GitLab now, GitHub later), packaged in nixos-config beside `implement-tickets`. The spec is written with `to-spec` as a local untracked file under nixos-config `.scratch/<feature>/spec.md`, not Jira, and shown in full in chat when the user asks to see it.

## Detection

- Polling only: a script-only Hermes cron job (`hermes cron create <schedule> --name <n> --script <file> --no-agent --deliver local`) whose schedule is one nixos-config value (default hourly, easy to move to every 4h). The script runs with no model and wakes the agent only when it finds work. No webhooks: a public tunnel to the work Mac is unacceptable under QXO security, and events are lost while it sleeps. No email (mail MCP unavailable at work).
- Stateless: no local "last seen" store. Each run asks the forge:
  - My MRs: unresolved threads whose last non-system note is not from my account. Agent replies post as me with no `[claude]` marker (org convention).
  - Review requests: open MRs listing me as reviewer; re-review when the author pushed or replied since the last submitted review.
  - Dedupe with `kanban create --idempotency-key` (e.g. `review:<project>!<iid>`) and by looking up an open card for the MR, never with local state.
- Scope: my user only. A settings table maps Jira project key to board and profiles (TAK -> `takeoff`, else `default`); the key comes from the branch name or MR title. Profiles are not bound to boards, so any board can use any profile.
- Cron jobs live in `~/.hermes/cron` per profile and show in the web portal; nixos-config activation creates/edits them idempotently. Explain as: cron job = alarm clock (schedule, script, skill); skill = instructions once woken.

## Kanban mechanics this design rests on (verified in source and with a live card)

- `block` accepts only running/ready cards; `schedule` accepts todo/ready/running/blocked. Neither accepts `review`, so a reviewer cannot park its card after approving; approval ends in `done`.
- `complete` accepts running/ready/blocked/review, not `scheduled`. Close a Blocked card directly from the CLI; close a Scheduled card by unblocking it with a reason ("MR merged") and letting the worker complete.
- Re-blocking a card with the same block kind after an `unblock` routes it to `triage` at the second recurrence (`BLOCK_RECURRENCE_LIMIT = 2`). `schedule` has no counter, so use it for any card that waits repeatedly. The user accepts Triage as a second "needs Nick" column; say so when explaining where cards land.
- A worker can park itself with `kanban_schedule`; `unblock` from the CLI returns it to ready and the dispatcher re-runs it within a tick. Tested three park/resume rounds and a final self-complete with no triage.
- A child card's context gets only each done parent's latest run summary, not its body or comments.

## Cards

- Ticket card runs the normal chain and completes, unlocking children. Never park it waiting on MR feedback, because children gate on `done`/`archived`.
- Feedback on my MRs: one card per comment round ("<KEY> !<iid> feedback round N"), created by the detector only when no round card for that MR is open, with the ticket card and the previous round as `--parent`. Its body copies the original ticket card's full body (Jira link, criteria, repo rules, branch rules, checks, reviewer instruction) and replaces the task with the thread texts and links, and the on-approval steps with: push to the existing branch, reply in each thread, resolve fixed threads, leave disputed ones open, one Jira comment, complete. Skills come from profile `auto_load` plus card `--skill <mr skill>`, so rigor matches the ticket card. A design-decision comment: implementer blocks the card with the question.
  - Unverified alternative for reusing one card: the dashboard's direct status write (Done -> Ready, see `implementation-runtimes.md`). Test it with a throwaway card before offering it.
- Others' MRs: one "Review !<iid>" card for the MR's life, assigned to the reviewer profile as worker (no review lane). The user looks only at the last round:
  1. Problems found: post them as one submitted review (draft notes then bulk publish with reviewer state `requested_changes`, one notification), park with `kanban_schedule` "Waiting on author".
  2. Author pushes or replies: detector unblocks; reviewer re-reviews the delta, resolves its own fixed threads, answers replies, back to step 1 if problems remain.
  3. Clean (no open threads of its own): block with "Ready for Nick's review". It stays Blocked while the user reviews; later pushes do not release it. The user unblocks with a comment to have it re-check.
  4. MR merged or closed: detector completes the card straight from Blocked (or unblocks a Scheduled one so the worker completes).
  Never approve or merge for the user.
- Jira is the record: one comment per round on the original ticket.

## Implementation rules (learned building and reviewing the detector)

Detector (check script):
- Hermes only runs cron scripts that live under `~/.hermes/scripts` (symlinks are resolved and rejected), so Nix activation copies the tested package there; tests run inside the Nix derivation so a failing test fails the build. A no-agent job prints nothing when idle, so print one line per action only.
- Find cards by an HTML marker in the body (`<!-- tool:review <project>!<iid> -->`, `<!-- tool:round <ref> n=<N> -->`); `kanban list --json` has no idempotency-key field.
- Idempotency keys match `done` cards but not `archived` ones, and the forge keeps me as reviewer until merge. Review cards: one fixed key per MR, read the board with `kanban list --archived --json`, and never create a review card when any card (done or archived) exists for the MR, so finishing or archiving a review never restarts it. Round cards: key = MR + round number + newest note id. Log a create only when the returned id was not already on the board.
- Round number = highest marker n + 1, not a card count. Round worktree branch = `<prefix>/<repo-slug>-<iid>-n<newest note id>`, unique even after archiving (a reused branch would carry stale commits past the reset guard).
- Keep an `ignore` list of MR refs in the settings for MRs the user handles elsewhere; check it before both detectors.
- Report every `complete()` failure as an action line; the CLI refuses some states.
- Why a script and not an agent cron job: a no-agent script costs nothing on quiet runs and makes the exact dedupe decisions (card exists, unanswered, round number) deterministically and under test; agents only do the judgement work on cards. Offer the agent-driven cron job only as the costlier alternative.
- Unanswered also covers general (unresolvable) comments newer than my last note; reviewers often ask in top-level comments.
- Release a parked review card only on pushes (`/versions`) or notes by the MR author; bot and other-reviewer notes would burn runs.
- Cards in `triage` cannot be completed; report them instead of moving.
- Link the original ticket card as a parent only when it is `done`, otherwise the round waits on it; still copy its body.
- Worktree branch names need a repo slug as well as the iid.
- Activation runs under `set -eu -o pipefail`: wrap the cron sync in a function called from `if !` with a guarded jq lookup (missing `jobs.json` makes jq exit non-zero) and warn on failure, so a convenience job never fails the switch. Compare the schedule against both `.schedule.expr` and `.display`.

Card bodies and worker skill:
- Round checkout: reset to the remote branch only when `git rev-list origin/<src>..HEAD` is empty; an unconditional reset wipes the implementer's commits when the reviewer sends the card back.
- Embed the original card body last, as context only, with its Branch / Jira / Review / Reviewer-on-approval paragraphs stripped; workers follow the later, more concrete steps and would open a new MR or merge a parent branch.
- Record the MR head SHA as the round base; the reviewer reviews `origin/<src>..HEAD` and re-runs the checks itself.
- The implementer posts a structured reply plan (thread id, resolve yes/no, fix SHA, exact text) as a card comment on every pass; the reviewer publishes exactly that, because request-review summaries are not reliably visible.
- Publishing is retried after failures, so make each step idempotent: skip the push when HEAD is already on the remote, skip a reply when a note by me newer than the round base exists; on a rejected push merge (never rebase) and retry once.
- Review cards: delete leftover draft notes before drafting, build line positions from `/versions` (base/start/head SHA, paths, new_line/old_line) posted with `--input` JSON, bulk publish with `reviewer_state=requested_changes`, and end each run with a card comment `reviewed head <sha>` so the next run reviews only the delta. Fetch the MR head into its own ref, `git fetch origin <target> +refs/merge-requests/<iid>/head:refs/<prefix>/review-<iid>`, then reset to that ref, so forks work; never `reset FETCH_HEAD` after a multi-ref fetch, because it points at the first ref (the target branch).
- Reply skip rule compares note IDs (monotonic) against the newest note id recorded in the round body, not timestamps; fetch before the push-skip ancestry check.
- Finished cards sit in Done (terminal); the user archives them by hand or `hermes kanban archive <id>`. Auto-archive after the MR closes is an offered, unbuilt option.

Process: build it through the lifecycle (spec, local tickets under `.scratch/<feature>/issues/`, implement, independent subagent reviews in separate contexts until no blockers or majors), run a `--dry-run` against the real forge, and keep everything in nixos-config, nothing ephemeral.
- Where the user looks: Blocked (clean review ready, or a question) and Triage (re-blocked card); Scheduled means waiting on someone else. A no-agent cron job's output goes only to `~/.hermes/cron/output/<id>/`, so printing a line never reaches the user.
- Review verdict notification (built): the check, not the reviewer agent, posts one macOS notification per verdict: "Review ready for you" when a review card's latest `blocked` reason starts with "Ready for Nick's review", and "Changes requested as you" when its latest `scheduled` reason starts with "Waiting on author". The body is the reason's first line, where the reviewer skill puts the verdict, so the card summary and the notification match (keep both prefixes exact in the reviewer skill). Dedupe statelessly: comment `mr-steward notified Nick` on the card and notify only when no such comment is newer than the latest block, so re-blocks notify again; on a failed send, log and retry next run. Send with `terminal-notifier -open <MR url>` (Nix store path in settings) and fall back to `/usr/bin/osascript display notification`, because macOS blocks terminal-notifier until allowed in System Settings > Notifications. Test end to end on a throwaway board (`hermes kanban boards create/rm`); a card must leave `triage` before it can be blocked. Telegram via the gateway is deferred future work; the standup stays pull-based and must not receive these pushes.
- Asking about an MR before reviewing: the dashboard has no chat-from-card. Reopen the reviewer's conversation with `hermes -p work-reviewer sessions list` then `--resume <id>` (`-z "<q>"` for one-shot); it only works while the card's worktree exists (done cards' worktrees are removed, and `--in`/`--no-restore-cwd` are refused on resume). Tell it to answer only, since it can post to GitLab as the user. Fallback: a fresh chat in the repo that reads `hermes kanban --board <b> show <card>` and the MR.
- Ship the cron job so the first run is predictable: dry-run against the live forge before the switch, and tell the user which cards the first run will create so they can ignore stale MRs or ship `enabled = false`.
