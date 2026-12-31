#!/bin/sh
# Before an agent says it is done: what a shell command changed was seen by no edit hook. Says so
# once; when the agent stops again it may, so that it can report what it could not fix.
input=$(cat)
[ "$(echo "$input" | jq -r '.stop_hook_active // false')" = true ] && exit 0
cd "$(echo "$input" | jq -r '.cwd // "."')" 2>/dev/null && cd "$(git rev-parse --show-toplevel 2>/dev/null)" || exit 0
[ -f tests/guard.py ] || exit 0
[ -n "$(git status --porcelain -- '*.blood' '*.md' tests .claude)" ] || exit 0
blood="$HOME/.blood/bin/blood"
said=$(python3 tests/guard.py 2>&1 && python3 tests/map_check.py 2>&1) || { echo "$said" >&2; exit 2; }
[ -x "$blood" ] || exit 0
said=$("$blood" check 2>&1 && "$blood" lint 2>&1) || { echo "Not done yet: blood check and blood lint must pass." >&2; echo "$said" | head -40 >&2; exit 2; }
