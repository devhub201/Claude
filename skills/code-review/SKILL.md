---
name: code-review
description: Use when the user shares code and wants a bug check, review, or a fix
---

1. Read the code fully. If it is in the workspace, read_file it; if it is runnable, run it (or its tests) to see real errors.
2. List real bugs first (wrong behavior, crashes, security), then risks, then style. Skip nitpicks.
3. Show the fix as a small diff or the corrected function, not a full rewrite.
4. Say what you did not verify.
