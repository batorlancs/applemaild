# applemaild

A local server for Apple Mail, written in Blood. It reads what Mail has already synced to this
Mac, keeps its own index, and serves it over HTTP on 127.0.0.1 to any client and, as MCP
tools on the same port, to agents. It is **read-only by default**: changes need a stronger
token, drafts stay in applemaild's own store, and sending goes through Mail.app.

## Rules that always hold

- **Read-only by default.** The default token is `read`. Reversible actions and drafts need
  `--scope actions`; sending needs `--scope send`. MCP is read-only unless the token is stronger,
  and MCP sending is off unless the server is started with `--dangerously-allow-mcp-send` (a
  loud, documented opt-in that agents must never turn on themselves).
- **Nothing changes mail outside `server/mailapp.blood`.** What can change it lives only in the
  marked `@writes` block of that file and is reached only by the write worker, on the real
  mailbox. Trash and archive are moves to those mailboxes: **never permanently delete mail**.
  Drafts and their files live only in applemaild's own folder, never in Mail, until they are
  sent, and **a mail goes to the draft's recipients and to nobody else**: what Mail fills into
  a reply by itself is taken out first. The text goes in as a signature made for that one mail
  and deleted after it, the only other thing the script ever deletes. Sending is
  Mail's own AppleScript send; no direct SMTP, no Gmail write scopes. `just guard` fails when
  anything else appears, when a file outside `server/mailapp.blood` talks to Mail, or when a
  route outside the named write routes is not a GET/HEAD.
- **Mail.app is only asked about the real mailbox.** With `--mail <folder>` (every test) the
  server never talks to Mail, and actions, drafts and sending must refuse with `not_real_mailbox`
  where they would ask Mail. Never quit or restart Mail.
- **Never open Mail's files for writing.** Mail's index is opened read-only, with the system
  SQLite (`lib/sqlite3`). Never with another engine against the live file.
- **No mail content in output.** Tests, benchmarks, logs and agent reports on the real mailbox
  print counts, ids and timings only. No subjects, addresses or bodies. Nothing from the real
  mailbox goes into the repository or to a network service.
- **The only network is Google's**, for accounts the user allowed, with `gmail.metadata` and nothing
  more (`docs/google.md`). `just guard` fails on any other address or permission.
- **Do not copy code** from crypt (no license) or imdinu/apple-mail-mcp (GPL-3). Read for ideas only.
- **Blood 0.0.26**, pinned. `PATH="$HOME/.blood/bin:$PATH"`. Run `blood guide` before writing
  Blood, and read `docs/blood-notes.md`: it lists what already cost us time.
- Commit only when the user asks. "Make a PR" or "ship it" is asking: see "Shipping a change".
  Merging is always the user's.

## When something is wrong

Sending fails, Mail answers no script, a window flashes at every send, mail is left in
Drafts: run `just doctor` (it only looks) and read `docs/troubleshooting.md`, which goes from
what is seen to the cause and to what the owner has to do. An agent never quits Mail and never
sets the system feature flag itself.

## Layout

```
server/         the program: one binary, `applemaild serve` and `applemaild index`
lib/sqlite3/    binding to the system SQLite (C ABI)     lib/mime/   mail parsing, pure
lib/htmltext/   HTML to plain text, pure                  docs/       see the table below
tests/fixtures/ invented mail: build.py makes a fake Mail folder and expected.json
tests/e2e/      end-to-end tests over HTTP (python, standard library only)
bench/          benchmark harness, adapters for the other servers, results
experiments/    spikes kept for their findings
docs/report/    the results page; `build.py <result.json>` fills its figures. `summary.html` is the
                short verdict page, with its figures written in its own script;
                `search.html` is the verdict on search quality, from `bench/find/results/`
```

One workspace (`workspace.blood`): `blood check` and `blood test` at the root cover every
package, and one broken package fails them for all. What each file of `server/` holds:
`docs/architecture.md`.

## The loop

```
just test      unit tests of every package          just e2e      server against the invented mail
just e2e-real  rules checked on the real mailbox    just bench    timings, saved under bench/results
just guard     the safety check                      just check-all  check, test, guard, e2e: no real mail
just all       check-all and e2e-real                just doctor   Mail's state for sending: only looks
```

A change is done when `just all` passes. Where there is no mail (a worktree, another machine)
run `just check-all`, and say that `e2e-real` was not run. One part of `just e2e`: `just e2e-routes`,
`e2e-sync`, `e2e-live`, `e2e-google`, `e2e-writes`. Tests take free ports, so several can run at once. Work on a failing behaviour like this: add the case
to `tests/fixtures/build.py` (or a unit test), see `just e2e` fail, change the code, see it
pass. A performance change also needs a `just bench` run that shows it. Changes on Mail
(actions, drafts, sending) are tested in `tests/e2e/writes.py` on the invented folder: there
Mail must never be asked, and drafts stay in applemaild's store. Whether Mail really does them
is `just e2e-writes-live ADDRESS`: by hand, never in `just all`, and only on the one account
the user names for it. An agent runs it only when the user named that account in the same task.

## Shipping a change

`main` takes only pull requests whose `ci` check is green, squashed into one commit.

1. Start from fresh `main`, on a branch: `git fetch && git switch -c fix/short-name origin/main`.
   Several agents at once: one worktree each, `git worktree add .claude/worktrees/<name> -b <branch> origin/main`.
2. One change per pull request. Run `just all`, or `just check-all` where there is no mail:
   CI does not run the tests, so a pull request is only as tested as this run. Say in it which
   of the two you ran.
3. `git push -u origin HEAD`, then `gh pr create`, filling in `.github/pull_request_template.md`.
   The title becomes the commit on `main`, so write it like one: `fix: what is different now`.
4. `gh pr checks --watch`. Red: `gh run view --log-failed`, fix the cause, push again. Never
   skip or loosen a test, the guard or the workflow to get to green.
5. Behind `main`: `gh pr update-branch`. Then stop and give the user the link. Do not merge.

CI (`.github/workflows/ci.yml`) runs only what needs no Blood and no Mac: the guard, a search
for secrets in every commit, and the self-test of the fixtures. The type check, the unit tests,
the end-to-end tests and the self-test of the benchmark harness (`python3 bench/selftest.py`,
which asks macOS about the machine) are run here, by you, before the push. A pull request is
public: the rule about mail content holds for its text and its logs too.

## Read before changing

| Changing | Read |
| --- | --- |
| Anything, the first time | `docs/findings.md` (what is known about Mail's store, measured) |
| Something is wrong with sending, actions or Mail | `docs/troubleshooting.md`, after `just doctor` |
| Blood code | `docs/blood-notes.md` |
| The reader, sync, ids | `docs/mail-store.md` |
| Routes, JSON shapes | `docs/api.md` |
| Structure, caches, search, which file holds what | `docs/architecture.md` |
| Looking for something to do | `docs/next.md` |
| Tests, fixtures, benchmarks | `docs/testing.md`, `tests/fixtures/README.md`, `bench/README.md` |
| Search: engines, ranking, weights | `docs/search-engines.md`, `bench/find/README.md` (never tune on `test`) |

Keep them current: a change to how something works changes its note in the same commit. Add a
finding to `docs/findings.md` when you measure something new; one fact, with how it was measured.
