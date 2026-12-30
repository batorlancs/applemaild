# Testing

Each layer answers a different question. `just check-all` runs the first three, which need no real
mail; `just all` adds the fourth.

| Layer | Command | Runs on | Answers |
| --- | --- | --- | --- |
| Unit tests | `just test` | invented strings | does this function do what it says, and never trap on garbage |
| Guard | `just guard` | the source | can anything here change mail |
| End to end | `just e2e` | an invented Mail folder | is every answer of every route right |
| Real mailbox | `just e2e-real` | your mail, read-only | do the rules hold on real data, and is it fast |
| Benchmarks | `just bench` | your mail | how fast, and against the other servers |
| Search quality | `just find` | invented mail | does the search find the right message |

## Unit tests

`*_tests.blood` beside the code. `lib/mime` and `lib/htmltext` also have fuzz tests: random
and damaged input must never trap, because a trap ends the process.

## End to end on invented mail

`just e2e` runs four scripts beside each other, each on free ports: `e2e-routes` (`run.py`),
`e2e-sync`, `e2e-live` and `e2e-google`. Each is a recipe of its own. The invented mail is built
again when `build.py` or `storelib.py` is newer than it.

`tests/fixtures/build.py` writes a folder with the layout of `~/Library/Mail/V10` (index,
message files, attachment folders, the account store) and `expected.json`, the truth about every
message in it. Each hard case is a named `case` there: charsets, cut-out attachments on and off
disk, forwarded messages, Gmail labels, copies in two accounts, a deleted row, a missing file,
a broken file. `tests/e2e/run.py` starts the server on that folder and compares every field of
every message, every file's bytes (SHA-256), lists, filters, paging, conversations, the door, search and
the MCP tools with `expected.json`: about 7,500 checks in a few seconds.

To fix a wrong answer: add or find the case in `build.py`, run `just e2e`, read the `FAIL`
lines (they print both values; the data is invented), change the code, run again.
`python3 tests/e2e/run.py -k <case>` runs the checks of one case.

`tests/fixtures/mutate.py` changes the invented folder the way Mail does (new message, read
flag, move, partial file becoming whole): see `tests/fixtures/README.md`.

## Live updates

`tests/e2e/live.py` changes a copy of the invented mail under the running server and listens on
`/v1/events`. Its main check is a client that knows the mailbox only from events: after 60 random
changes, dropped connections and a restart, its copy must equal the truth. `--seed N` gives
another sequence, `--steps N` a longer one. It also adds hundreds of messages a second while the
server reads, and checks that none is ever shown without its subject or sender. That bug was found
with the first real mails, not with the invented ones.

## The ping from Google

`tests/e2e/google.py` runs a pretend Google that is slow, busy, forgetful or hostile on demand. It
never talks to the real one. `--google-test URL` works only with a test folder of mail.

## The real mailbox

`tests/e2e/real.py` cannot know the right answers, so it checks rules: counts equal Mail's own
index (read directly, read-only), paging covers every message once, ids are unique, subject
search equals a plain scan, a sample of messages opens, every file that is on this Mac can be
fetched with the size that was listed, body-search results hold the word, the
ranked search has nearly all that the exact one has, and each route is
within its time budget. It prints counts and timings only. It runs the server with `--no-mail`.

## Real new mail

`python3 tests/watch.py` listens to the running service while someone sends mails with
`applemaild-test <name>` in the subject. It times each one (listed, text there, found by the
search), fetches its files and prints size and SHA-256, and shows later changes. Of any other mail
it prints only how many arrived.

## What tests must not do

- Print or store anything from real mail: no subject, address, name or text.
- Talk to Mail.app, other than by hand for the attachment download (see `docs/findings.md`).
- Write under `~/Library/Mail`.

## Benchmarks

`bench/README.md`. Same method as the published numbers we compare with: 5 warm-up calls,
then 10 or more timed, median. Other servers are started as their authors document and asked
over MCP for the same thing.

`python3 docs/report/build.py bench/results/<file>.json` puts a run's figures into the results
page (`docs/report/index.html`). The figures it cannot take from a run are constants at the
top of that script.

## Search quality

`bench/find/` holds 261 invented mails and 240 questions with known answers, half for tuning
(`dev`) and half for the final figures (`test`). `just find` runs them on the invented mails
alone, which is easy. The published figures hide those mails among a real mailbox: give
`make_db.py --store <store.db>` and write the result to a scratch folder, since it holds real
mail. Delete it afterwards. `bench/find/results/` keeps scores only.
