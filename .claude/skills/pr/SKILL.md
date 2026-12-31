---
name: pr
description: Take a finished change of applemaild to an open pull request - branch, the full local tests, push, gh pr create, green checks. Use only when the user asks for a pull request or says to ship it. Never merges.
---

# Pull request

`main` takes only pull requests whose `ci` check is green, squashed into one commit.

1. Start from fresh `main`, on a branch: `git fetch && git switch -c fix/short-name origin/main`.
   Several agents at once: `git worktree add .claude/worktrees/<name> -b <branch> origin/main` each.
2. One change per pull request. Commit all of it, then run `just all`, or `just check-all` where
   there is no mail. CI runs no Blood, so this run is the only test there is. `check-all` notes the
   files it passed on, and `gh pr create` is refused for any other commit.
3. `git push -u origin HEAD`, then `gh pr create`, filling in `.github/pull_request_template.md`. The
   title becomes the commit on `main`: `fix: what is different now`. Say which of the two you ran.
   A pull request is public: nothing from a real mailbox in its text or its logs.
4. `gh pr checks --watch`. Red: `gh run view --log-failed`, fix the cause, push again. Never skip or
   loosen a test, the guard or the workflow to get to green.
5. Behind `main`: `gh pr update-branch`. Then stop and give the user the link. Merging is theirs.
