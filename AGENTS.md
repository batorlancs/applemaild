# applemaild

A local server for Apple Mail, written in Blood. It reads what Mail has already synced to this Mac,
keeps its own index, and serves it over HTTP and MCP on 127.0.0.1. **Read-only by default**: changes
need a stronger token, drafts stay in applemaild's own store, sending goes through Mail.app.

## Rules

`just guard`, the compiler and the hooks hold most of these. They are here so that you do not
design against them.

- **Only `lib/mailapp/change.blood` changes mail**, and only the write worker reaches it. **Never
  permanently delete mail**: Trash and archive are moves. **A mail goes to the draft's recipients
  and to nobody else.** No SMTP, no Gmail write scopes.
- **MCP sending is off** without `--dangerously-allow-mcp-send`. Never turn it on yourself.
- **Mail.app is only asked about the real mailbox.** With `--mail <folder>` (every test) changes
  refuse with `not_real_mailbox`. Never quit or restart Mail, never set its feature flag.
- **Never open Mail's files for writing**, nor with another engine than the system SQLite.
- **No mail content in output.** From the real mailbox print counts, ids and timings only: no
  subject, address or text in a log, a report, the repository, a pull request or the network.
- **The only network is Google's**, for accounts the user allowed, with `gmail.metadata` only.
- **Do not copy code** from crypt (no license) or imdinu/apple-mail-mcp (GPL-3).
- **Live tests on real mail** only when the user names the account in the same task (`/live-test`).
- Commit only when the user asks; "make a PR" or "ship it" is asking (`pr` skill). Never merge.

## The loop

```
just quick     while working: all checks and tests but the two slow parts, about 15 s
just all       a change is done when this passes: check-all, then the rules on the real mailbox
just check-all the same without mail (a worktree, another Mac); say that e2e-real was not run
just try …     ask a real server on invented mail (`verify` skill)
just --list    the rest: one test part alone, bench, find, doctor
```

See the test fail first: add the case to `tests/fixtures/build.py` or a unit test, then change the code.
A performance change needs a `just bench` run that shows it. CI runs no Blood: tests run here.

**Blood 0.0.26**, pinned: `PATH="$HOME/.blood/bin:$PATH"`. Run `blood guide` before writing it.

## Where to look

`server/` is the program; `lib/` its packages: `sqlite3`, `mime`, `htmltext` (the last two pure) and
`mailapp`, the only one that talks to Mail. Feature → route → file → test:
`.claude/skills/verify/features.md`.

| For | Read |
| --- | --- |
| Blood code | `docs/blood-notes.md` |
| Structure, which file holds what | `docs/architecture.md` |
| Routes, JSON shapes | `docs/api.md` |
| Mail's store, sync, ids | `docs/mail-store.md`, `docs/findings/store.md` |
| Actions, sending | `docs/findings/actions.md`, `docs/findings/sending.md` |
| Sending fails, Mail misbehaves | `just doctor`, then `docs/troubleshooting.md` |
| Tests, fixtures, benchmarks | `docs/testing.md`, `tests/fixtures/README.md`, `bench/README.md` |
| Search ranking | `docs/search-engines.md`, `bench/find/README.md` (never tune on `test`) |
| Something to do | `docs/next.md` |

A change to how something works changes its note in the same commit. A new measurement goes to
`docs/findings/`. A correction becomes a check or a test before it becomes a line here (`correct` skill).
