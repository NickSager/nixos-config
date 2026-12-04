
## Nix-managed GitLab activity and reviews

Every Jira key and MR reference in the standup carries a short description in
parentheses, every time, including keys in lists, tables and dead-link lists,
such as "TAK-98 (authorization-service grant, Won't Do)".

Every standup includes a **GitLab Activity and Reviews** section. Nick reads it
here instead of being notified, so cover it even when nothing happened, and say
so plainly ("no human review came in overnight").

Query GitLab with `glab api` from inside a repo checkout such as
`~/Documents/qxo-takeoff`; the vault has no Git remote, so `glab` errors there.
Never use a browser for GitLab. "Since yesterday" means since 17:00 local time
on the previous working day (Friday for a Monday standup).

1. **Nick's open MRs.** `merge_requests?scope=created_by_me&state=opened`. For
   each, read `projects/<url-encoded project>/merge_requests/<iid>/notes?sort=desc&per_page=100`
   filtered to `created_at` since yesterday, plus `/pipelines` (latest) and
   `/approvals`. Report a short timeline in local time: who commented, what was
   fixed and resolved, which threads are still open, bot failures, pipeline
   state, approvals given and still needed, and draft status.
   Report the pipeline as one of: `success`, `failed` (name the failed jobs),
   `running`, `stale` (the latest pipeline was created before the head commit
   was pushed; merged-results pipelines run on a merge commit, so a SHA
   mismatch alone is not stale), or `none`. `none` is never green. If the MR targets a branch other than
   `main` or `release/*`, say "no CI: stacked on <target>", because the repo's
   `workflow:rules` only run merge request pipelines into `main` and
   `release/*`. If it targets `main` and still has no pipeline, flag it.
2. **Reviews assigned to Nick.** `merge_requests?scope=all&reviewer_username=NSag8862&state=opened`,
   leaving out his own MRs. For each, find its mr-steward review card: search
   the `default` and `takeoff` boards (`hermes kanban --board <b> list --archived --json`)
   for a body containing `<!-- mr-steward:review <group/repo!iid> -->`. Report
   the MR, author, title, and the card state:
   - `blocked` with a reason starting `Ready for Nick's review`: **ready for
     Nick**. List these first, quoting the verdict line after that prefix
     (what was checked, what is left for Nick). They stay on the list until he
     finishes the card.
   - `scheduled`: findings posted **under Nick's account**, waiting on the
     author. Quote the card's summary, whose first line is the verdict
     (`Waiting on author: changes requested as Nick, <n> threads: ...`), and
     give each thread's gist and link from the lines under it. Older cards say
     only "Waiting on author"; for those, read Nick's threads from the MR's
     `/discussions`. A summary starting `Waiting on author: decision needed:`
     is waiting on Nick's answer too: list it in **Suggested Focus** with the
     question, options and recommendation.
   - `ready` or `running`: the reviewer is working on it.
   - `blocked` for any other reason: needs Nick, quote the reason.
   - `done`: Nick already finished his review.
   - No card: not picked up yet; the hourly check runs weekdays 08:00 to 18:00.
3. **Feedback rounds on Nick's MRs.** Open cards whose body has
   `<!-- mr-steward:round <ref> n=<n> -->`. Report each with its state; a
   `blocked` round is waiting on Nick's answer, so quote its question.
   A `blocked` sync card whose body says **Waiting for Nick** needs his go-ahead
   to merge the target into an approved MR; list it in **Suggested Focus**.
   So does a `blocked` card whose body has `<!-- mr-steward:followup <ref> -->`:
   nits deferred to a follow-up ticket instead of a push. Give the tickets and
   the MR; Nick completes the card once he has looked.
4. **Threads waiting on a reviewer.** On each of Nick's open MRs, list every
   unresolved resolvable thread whose last human note is Nick's and is more than
   24 hours old: the reviewer hasn't come back to a reply Nick left open. Give
   the reviewer, the thread link (`<MR URL>#note_<first note id>`), and the
   first line of Nick's reply, so he can nudge them.

Keep it to what changed and what needs Nick. Put any review that is ready for
him, and any blocked round, into **Suggested Focus**.
