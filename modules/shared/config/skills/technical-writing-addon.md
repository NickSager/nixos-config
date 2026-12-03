
## Describe the current state

- Text that outlives the moment describes the thing as it is now, in the present tense: code comments, docs, READMEs, config, and MR and PR descriptions. It is not a history of edits, review rounds or earlier versions. Never write "this MR adds", "now uses", "no longer", "until now", "in this round" or "earlier versions of this MR". History belongs in commit messages and review replies.
- An MR or PR description covers the whole change compared with its target branch, for a reviewer meeting it for the first time. A template is fine: fill each section, "What changed?" included, with that whole change, never with one round's slice. When a later commit makes part of the description untrue, rewrite that part in place.
- Ticket keys go only in branch names, commit messages, MR and PR titles and descriptions, and tickets. Never in code comments, docs, READMEs or config.
