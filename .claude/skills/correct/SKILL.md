---
name: correct
description: Turn a correction into something that holds without being remembered - a check, a test or, failing both, one line in a note. Use when the user corrects how something was done here, or when the same mistake shows up a second time.
---

# Correct

Fix the case at hand first. Then make the mistake impossible, as high on this list as it goes:

1. **The compiler**: a type, a `needs`, a package's `caps`, so that the wrong thing does not build.
2. **A check**: a rule in `tests/guard.py` with a case in `tests/guard_selftest.py`, `blood lint`, or
   `tests/map_check.py`. Its message says what to do instead, not only what is wrong.
3. **A test**: the case in `tests/fixtures/build.py` or a unit test, seen to fail before the fix.
4. **One line in a note**, only for what no program can decide: `AGENTS.md` when it holds for every
   task, else the note for that area. When a check takes over, delete the line.

Look for the same mistake elsewhere in the code and fix it there too: agents copy what they find.
What is about the person and not the code (how they like to work) goes to memory, not here.
Say which of the four it became, and show the check or test failing on the old code.
