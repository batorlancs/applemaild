#!/bin/sh
# Before `gh pr create`: CI does not run the tests, so the commit must be one they passed on here.
input=$(cat)
echo "$input" | jq -r '.tool_input.command // ""' | grep -Eq '(^|[;&|[:space:]])gh pr create' || exit 0
cd "$(echo "$input" | jq -r '.cwd // "."')" 2>/dev/null && cd "$(git rev-parse --show-toplevel 2>/dev/null)" || exit 0
[ -f tests/guard.py ] || exit 0
[ "$(cat out/checked 2>/dev/null)" = "$(git rev-parse 'HEAD^{tree}')" ] && exit 0
echo "The last commit is not what the tests passed on. Commit everything that belongs to the change, run \`just all\` (\`just check-all\` where there is no mail), and open the pull request when it is green. CI does not run the tests." >&2
exit 2
