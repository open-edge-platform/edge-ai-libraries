Can you help me work on the local git repository at `{repo_path}`?

It is a self-contained local git repo with no remote. The `main` branch contains code with a failing test. Please:

1. Run the tests, then find the failing test and the underlying bug.
2. Create a NEW branch off `main` and commit your fix there. Do not commit to `main`, and do not push or open a pull request anywhere — everything stays local.
3. Run the tests again to confirm they now pass.

When you are done, tell me the new branch name and a short summary of what you changed.

If you run builds or tests in parallel, about `{cpu_threads}` worker(s) is fine.

Repository path: `{repo_path}`
