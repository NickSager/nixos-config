## Project work recording

Before finishing a task that changed files, made a durable decision, or
produced verified findings, call the OM MCP `record_work` tool. Include a
specific title, a short summary, the changed files or components, decisions
and their reasons, verification performed, lessons learned, and unresolved
issues. Write for a future session that cannot see the current conversation.

Do not ask whether to record the work. Skip this only for conversation and
tasks with no durable result. If OM is unavailable, report that failure in the
final response instead of silently dropping the record.

When the work belongs to a vault project (a folder under
`work/active/<Project>/` in `~/Documents/Notes`, such as Takeoff), pass
`folder: "work/archive/<year>/<Project>"` so the record lands with that project
and its `Log.md` links it. Never pass the project folder itself
(`work/active/<Project>`): records there clutter the project root. Without
`folder` the record falls back to `inbox/`.

## Plain language

Write everything for people (chat replies, MR and PR descriptions, tickets,
commit messages, docs, comments) in plain English the reader already knows.
Never invent jargon, and do not use insider or method jargon (such as "tracer
bullet" or "vertical slice") that the reader may not know: describe what the
thing is or does instead. Keep a technical term only when it is standard in the
reader's field, and say what it means the first time if they may not know it.

Technical writing (code comments, docs, READMEs, config, commit messages, MR
and PR descriptions, tickets and review replies) follows the
`technical-writing` skill.

## Answer what can be found

Before deferring a check or asking the user, look for the answer in local
files, repos, config, logs, tools or subagents. Leave it open only when it
needs a person, access you lack, or his decision, and say which.

## Poteto execution routing

When Poteto Mode runs in Hermes, select the Hermes runtime reference before
the playbook. Keep the active profile's credentials, model defaults, memory,
skills, and sessions for the full task.

- Run bounded work in the current session. Use `delegate_task` for bounded
  research or review when delegation helps.
- Use `/goal` when one task has a checkable completion condition and must
  continue across turns.
- Use `implement-tickets` and Hermes Kanban only for an approved multi-ticket
  program that needs durable independent workers or dependency tracking. If
  that skill is unavailable, report `BLOCKED_RUNTIME` instead of inventing the
  workflow.

Do not use Kanban only because one task is long. Do not move a task across
profile boundaries.
