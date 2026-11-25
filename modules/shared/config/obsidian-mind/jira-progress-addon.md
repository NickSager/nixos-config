
## Nix-managed Jira progress and dependencies

Every standup includes a **Jira Progress and Dependencies** section. Scope
comes from the vault, not from this file: run it for every project note under
`work/active/<Project>/<Project>.md` whose frontmatter has a `jira:` key (the
Jira project key, such as `TAK`). Cover the whole Jira project, every
assignee, because Nick leads it. To change scope, add or remove the `jira:`
key; a project with none gets no Jira section. Read Jira through the
Atlassian MCP. Jira is the source of truth for dates: take release dates from
the project's versions (`getJiraProjectVersions`), never from vault notes or
earlier work records, which go stale.

A blocker counts as cleared when its status category is Done. That includes
Done, Won't Do and Invalid/Duplicate.

1. **Newly unblocked:** `project = <key> AND status = Blocked`. For each ticket,
   read its "is blocked by" links. If every blocker is cleared, move it to To Do
   and say so.
2. **Newly blocked:** To Do tickets with an "is blocked by" link to a ticket
   that isn't cleared. Move them to Blocked.
3. **Dead links:** "is blocked by" links to Won't Do or Invalid/Duplicate
   tickets. List them so Nick can remove them; no Atlassian MCP operation
   deletes an issue link.
4. **Missing dates:** `project = <key> AND statusCategory != Done AND
   ("Start date" is EMPTY OR duedate is EMPTY)`. Set dates from the dependency
   order so the ticket shows on the Timeline.
5. **Due today or late:** `duedate <= now()` and not Done. Don't move dates
   silently. Report each ticket, what it blocks, and a proposed new date.
6. **Can't start:** Start date passed and still Blocked. Name the blocker and
   its owner.
7. **Release at risk:** compare the latest due date per fix version with that
   version's release date, and flag any version whose tickets end after it.
8. **Code vs ticket:** a ticket in Code Review or Done whose MR has no
   successful pipeline on its current head is not done. Flag it.

Report one short list: moved, dated, late, at risk, dead links. Never change
release dates or scope without Nick's approval. Dates skip 12/24 to 1/1 and US
holidays. Put anything due today, and any release at risk, into **Suggested
Focus**.
