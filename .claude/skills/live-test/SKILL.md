---
name: live-test
description: Check on the real Mail.app that marks, Trash, moves and sending work, on the one account the user names.
argument-hint: <address of the test account>
disable-model-invocation: true
---

# Live test

Changes real mail and sends three mails, from the account $ARGUMENTS to itself. Only on an account the
user named in this task; with no address given, ask for it and stop.

1. `just doctor`. Any `WRONG` line: stop and tell the user what `docs/troubleshooting.md` says.
2. Once: `just e2e-writes-live <address>`. It takes 5 to 10 minutes on Gmail, and its three sends
   count against the 30 to 60 Mail can make by script before it needs a restart: never in a loop.
3. Report counts, ids and timings. No subject, address or text of a mail, and never the address of
   the account in a file of the repository.

Never quit or restart Mail, and never set the feature flag: say what the owner should run.
It is due after a change to `lib/mailapp/change.blood` or `server/worker.blood`, and after a macOS update.
