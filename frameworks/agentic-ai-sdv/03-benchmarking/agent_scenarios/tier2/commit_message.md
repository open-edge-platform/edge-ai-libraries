Work in the directory `{workspace_dir}`. It already contains `change.diff`. Write any output files there.

`change.diff` is a unified diff that a teammate is about to commit. Write the commit message for it and save it as `commit_message.txt`.

The message must:

1. Start with a subject line in Conventional Commits form, `<type>(<scope>): <summary>`, written in the imperative mood and no longer than 72 characters.
2. Leave exactly one blank line after the subject, then add a body that explains the motivation for the change and its effect on callers, not a line-by-line list of edits. Wrap body lines at 72 characters.
3. Only describe what the diff actually does.
4. Be plain text: no Markdown, no code fences, and no copied diff lines.
