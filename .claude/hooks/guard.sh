#!/bin/sh
# After an edit of a Blood file, runs the read-only check and tells the agent what it broke.
case "$(jq -r '.tool_input.file_path // ""')" in
    *.blood) ;;
    *) exit 0 ;;
esac
said=$(sh "$(dirname "$0")/../../tests/guard.sh" 2>&1) && exit 0
echo "$said" >&2
exit 2
