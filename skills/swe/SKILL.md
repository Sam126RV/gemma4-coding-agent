---
name: swe
description: Three tools for fixing an issue fast - find the code (locate.py), change it safely (edit.py), verify it (check.py).
---

# swe skill

Call each script with `run_skill_script`. Each call is one tool call.

1. Find the code:
   `run_skill_script` with {"skill_name": "swe", "file_path": "scripts/locate.py", "args": {"query": "<function/class names and error text from the issue>"}}
   Returns the most likely source files with the matching line numbers.

2. Change the code:
   `run_skill_script` with {"skill_name": "swe", "file_path": "scripts/edit.py", "args": {"path": "pkg/module.py", "old": "<lines copied from read_file>", "new": "<new lines>"}}
   Works even if your indentation is a little off. Refuses test files and edits that break the syntax.

3. Verify:
   `run_skill_script` with {"skill_name": "swe", "file_path": "scripts/check.py", "args": {}}
   Compiles your changes and runs the related tests. Starts with `CHECK OK`, `CHECK WARN` or `CHECK FAIL`.
   Optional: `args={"test": "tests/test_x.py", "k": "test_name"}`.
