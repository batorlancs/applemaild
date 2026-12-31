# Testing

Each layer answers a different question. `just check-all` runs all that need no real mail; `just all`
adds the real mailbox. The live one changes mail and is run by hand. `just quick` leaves out `e2e-live`
and `e2e-google`, which wait for real timers: for use while working, not before a pull request.

`check-all` notes in `out/checked` which files it passed on (`tests/tree.sh`), and a hook refuses
`gh pr create` for a commit with other files. Two more hooks run the guard and `blood check` after
each edit, and with the lint and the notes check before an agent stops (`.claude/hooks/`).

| Layer | Command | Runs on | Answers |
| --- | --- | --- | --- |
| Unit tests | `just test` | invented strings | does this function do what it says, and never trap on garbage |
| Lint | `just lint` | the source | is a failure dropped without naming it |
| Guard | `just guard` | the source | can anything here change mail outside the named places; does the guard still catch it |
| Notes | `just docs` | the notes | do they name what is there |
| End to end | `just e2e` | an invented Mail folder | is every answer of every route right |
| Real mailbox | `just e2e-real` | your mail, read-only | do the rules hold on real data, and is it fast |
| Changes, live | `just e2e-writes-live ADDRESS` | one account of yours, by hand | does Mail really do it: marks, Trash, sending |
| Benchmarks | `just bench` | your mail | how fast, and against the other servers |
| Search quality | `just find` | invented mail | does the search find the right message |

## Unit tests

`*_tests.blood` beside the code. `lib/mime` and `lib/htmltext` also have fuzz tests: random
and damaged input must never trap, because a trap ends the process.

`server/send_tests.blood` runs the real worker with a pretend Mail that fails, gives no answer or
forgets a row, in random orders of sending, sending again, editing and restarting, and checks that no
draft goes out twice. A longer run: `blood test -k "whatever happens" --seeds 0:200` (50 s).

## The guard

`tests/guard.py` works from lists of what is allowed: a call, a route or an address that is not on
them is refused, and the message says what to do instead. `tests/guard_selftest.py` breaks each rule
once in a copy and expects to be caught. A new rule comes with a case there.

## End to end on invented mail

`just e2e` runs five scripts beside each other, each on free ports: `e2e-routes` (`run.py`),
`e2e-sync`, `e2e-live`, `e2e-google` and `e2e-writes`. Each is a recipe of its own. The invented
mail is built again when `build.py` or `storelib.py` is newer than it.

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
another sequence, `--steps N` a longer one. It runs as five parts beside each other, each with a
server and a copy of the mail of its own; `--part NAME` runs one. `google.py` does the same. It also adds hundreds of messages a second while the
server reads, and checks that none is ever shown without its subject or sender. That bug was found
with the first real mails, not with the invented ones.

## Tokens, actions, drafts and sending

Three layers, because the last step, Mail doing it, cannot run on invented mail.

- **Unit tests** (`server/actions_tests.blood`, `jobs_`, `drafts_`, `answers_`, `recipients_`, `worker_`,
  `door_`, and `lib/mailapp/change_tests.blood` for the scripts): what Mail would be
  asked for every action on a Gmail-shaped and a folder-shaped account (`plan_action`), that
  nothing but the five harmless verbs can come out of it, the order and the limits of the job
  queue, what counts as an address and as a recipient with a name, who a reply goes to, the
  subject and the quoted text of an answer, the name of a file, what the send script is given,
  the news for the event stream, what is kept of an AppleScript error, the three token levels.
- **`just e2e-writes`** (`tests/e2e/writes.py`) starts the server on the invented folder with
  three tokens. Each level reaches only its routes; drafts are made, changed and deleted with
  revision checks and stay over a restart; every refusal of an action or a send comes in its
  order, and the last one is `not_real_mailbox`, so no job is ever queued and Mail is never
  asked; a reply and a forward are filled in from the invented message (recipients, subject,
  quoted text, the message's files byte for byte, and the names of files that are not
  downloaded); files are added, read back, limited and removed, stay inside applemaild's
  folder whatever their name, and move the draft's revision; the event stream tells a client
  that may read drafts of every change and a read token of none; a store from before replies
  keeps its drafts; a token made or removed while the server runs is picked up; a request
  without the right token, or one that is too long, is refused on its head alone, with the
  body never sent; an interrupted
  send is `unknown` after a restart and cannot be sent twice; MCP lists
  action and draft tools only for an actions token, and the send tool only with
  `--dangerously-allow-mcp-send` and a send token.
- **`just e2e-writes-live ADDRESS`** (`tests/e2e/writes_live.py`) is the only test in which Mail
  changes anything, and so it is **not part of `just all`**. It needs the address of one account
  that is yours to test with, and touches nothing else: it marks, flags and trashes the oldest
  message of that account's inbox and puts it back, checks that a sender Mail does not have
  sends nothing, and sends three mails from the account to itself, which it then reads back: a
  new one to a recipient with a name and with two files, a reply to it (which must answer it
  by its headers and mark it answered) and a forward of it (which must carry the files, byte
  for byte). It checks each draft to go to that address only before it sends, follows the jobs
  on the event stream, and checks that nothing is left in Mail's Drafts. It runs a server of
  its own with a folder of its own, and takes 5 to 10 minutes on Gmail. Each run costs Mail
  three of the 30 to 60 messages it can make by script before it has to be started again
  (`docs/findings/sending.md`): do not run it in a loop. Run it after a change to
  `server/worker.blood` or `lib/mailapp/change.blood`, and after a macOS update.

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
- Talk to Mail.app. Every test in `just all` uses `--mail` or `--no-mail` and never reaches
  Mail. The one exception is `just e2e-writes-live`, by hand, on the one account it is given.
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
