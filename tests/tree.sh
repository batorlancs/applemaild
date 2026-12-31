#!/bin/sh
# Prints git's id of the files as they are now, committed or not, without touching the real index.
# The same files give the same id, so "the tests passed on this" can be compared with a commit.
cd "$(git rev-parse --show-toplevel)" || exit 1
index=$(mktemp -d) || exit 1
trap 'rm -rf "$index"' EXIT
cp "$(git rev-parse --git-path index)" "$index/index" 2>/dev/null
GIT_INDEX_FILE="$index/index" git add -A . && GIT_INDEX_FILE="$index/index" git write-tree
