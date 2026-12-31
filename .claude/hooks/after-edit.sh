#!/bin/sh
# After an edit: the guard and the type check, a quarter of a second, while the edit is still in mind.
file=$(jq -r '.tool_input.file_path // ""')
case "$file" in *.blood) ;; *) exit 0 ;; esac
top=$(git -C "$(dirname "$file")" rev-parse --show-toplevel 2>/dev/null) || exit 0
[ -f "$top/tests/guard.py" ] || exit 0
cd "$top" || exit 0
said=$(python3 tests/guard.py 2>&1) || { echo "$said" >&2; exit 2; }
blood="$HOME/.blood/bin/blood"
[ -x "$blood" ] || exit 0
# In the middle of a change of several files the check may fail: that is news, not a stop.
said=$("$blood" check 2>&1) || { echo "blood check, after this edit:" >&2; echo "$said" | head -40 >&2; exit 2; }
