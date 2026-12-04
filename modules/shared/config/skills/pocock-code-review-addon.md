
## Comments the change made false

Add this check to the **Standards** sub-agent's brief in step 4. Paste it in full, because the sub-agent can't see this file. It looks only for comments and prose the change made wrong. It is not a general comment audit.

Check these, and nothing else:

1. Comments, JSDoc, docstrings, config-file comments and README or doc lines that the diff adds or edits.
2. Comments right next to code the diff changes: the doc comment on a changed type, field, function, constant or config key, and comments inside a changed hunk or the block that holds it.
3. The MR or PR description, if one exists. Check its claims about behaviour, names, steps and reasons against the final diff.
4. Only when the diff renames or deletes an exported name, or changes its type, required-ness or meaning: search the repo for comments that mention that name.

Report a comment only when it was true at the fixed point and the diff makes it false. A comment that was already wrong before this change is not a finding. Skip it, and don't list it as a side note either. Never report a comment for its style, its length, or whether it should exist at all.

For each finding, give the file and line, quote the comment, quote the diff line that makes it false, and give a corrected wording. A finding that can't point to a line of this diff is dropped.
