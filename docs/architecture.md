# Architecture

Two programs from one binary, and three places data lives.

```
Mail.app ──writes──▶ ~/Library/Mail/V10 (index + message files)      never written by us
   ▲                      │ read-only
   │ actions, send       ├─────────────────────────┐
   │ (real mailbox,      ▼                         ▼
   │  scoped tokens)  applemaild serve      applemaild index
   │                   picture in memory    reads message files, writes the index
   └────────────────── HTTP + MCP on 127.0.0.1  started by serve when mail changes, exits
                          │ reads/writes
                          ▼
                       store.db  (index + drafts)   ~/Library/Application Support/applemaild
```

## The files of `server/`

In reading order. From a feature to its files and tests: `.claude/skills/verify/features.md`.

| File | Holds |
| --- | --- |
| `main.blood` | arguments, `serve`, `index`, the threads |
| `snapshot.blood` | Mail's index loaded into memory, ids, mailbox roles |
| `state.blood` | what the server holds; when to load again, what changed (`diff`), what is asked of Mail unprompted |
| `door.blood` | who may ask: the three token levels (`read`, `actions`, `send`), the host name, no web pages |
| `api.blood` | the routes and what answers each, lists of messages and conversations |
| `filter.blood` | the query string: which messages match, what an id names, where a page starts |
| `render.blood`, `json.blood` | the JSON of a message, a conversation, a mailbox, changes, health; small JSON writers |
| `message.blood`, `paths.blood` | one message: its file, text, files |
| `live.blood` | `/v1/events`, and the tick that follows Mail and tells the listeners |
| `wal.blood` | tells Mail's own notes from a write that matters, by the pages in the write-ahead log |
| `store.blood` | the search index in applemaild's own store, and the indexer that fills it |
| `draftstore.blood` | drafts and their files in the same store, each function one statement or one transaction |
| `datadir.blood` | the rest of applemaild's own folder: the tokens, Google's permission, copies of files, the files of drafts |
| `find.blood`, `findserve.blood` | the ranked search: its index and matching; the worker that builds it, and its answer |
| `search.blood`, `text.blood` | exact search over the store, snippets; folding, hashing, query values |
| `jobs.blood` | the queue of changes and what became of each, the news for `/v1/events` |
| `actions.blood` | reversible actions: what Mail would be asked for each (`plan_action`), and their route |
| `query.blood` | the query string and the arguments of MCP tools, checked whole before any of it is used |
| `body.blood` | the JSON body of a change, checked whole before any of it is used |
| `drafts.blood`, `recipients.blood`, `answers.blood` | a draft's fields and JSON; who it goes to; what a reply or forward starts with |
| `draftroutes.blood` | the routes of drafts, their files and sending, one function each |
| `worker.blood` | the second thread, which takes the jobs one by one: the only code that needs `mailapp.Change` |
| `mcp.blood` | the same reads as MCP tools, plus action/draft tools for a stronger token, send only with the dangerous flag |
| `google.blood`, `googleallow.blood` | asks Google whether there is new Gmail, and the command that allows it (`google.md`) |
| `findlab.blood` | `try-find`: runs the ranked search for `bench/find` |

`lib/mailapp` is a package of its own, the only one that may start a program (`caps: [.Process]`), and
holds two services. `Ask` (`ask.blood`) changes nothing in Mail: is it running, check for new mail,
save an attachment. `Change` (`change.blood`) holds the two scripts that do. A function that can reach
either says so in its `needs`, up to `main.blood`, which puts the real ones in place; a test puts a
pretend Mail there (`server/send_tests.blood`).

## serve

- **The picture** (`server/snapshot.blood`): every row of Mail's index that a list needs, as
  parallel lists, newest first. Loading all of it takes about 65 ms for 63,000 messages, so a
  change is handled by loading again and comparing, not by patching.
- **One thread answers.** The HTTP server calls `State.refresh` five times a second. It looks at the size
  and time of Mail's index files; once they have been quiet for one look, or busy for 2 s, it
  loads a new picture, compares it with the old one (`diff`), and adds the differences to the
  change list under a new revision. A request waits at most one load.
- **The door is asked twice.** `Live.check_head` asks it on the head of a request, before the
  body is read (token, host, no web page, and the token's scope for the route), and each route
  has its own limit for a body (`Api.routes`). `Api.handle` asks again for the level.
- **The door** (`server/door.blood`) is asked before the router: a request without the token, under
  another host name or from a web page learns nothing, not even which routes there are.
- **Lists and subject search** never touch a disk: they walk the lists in memory. A search word
  is checked once against each distinct subject and address, then messages are filtered by number.
- **One message** (`server/message.blood`): the file is found from the mailbox and the row number
  (`server/paths.blood`), read, parsed by `lib/mime`, and its HTML turned to text by `lib/htmltext`.
- **Ranked search** (`server/find.blood`, `server/findserve.blood`): an index in memory over
  subject, people, file names and text. A second thread builds it on all cores (0.8 s for 63,000
  messages) and hands it over; requests use the old one until then. It is built again when mail
  or the store changes, for at most a fifth of the time. See `docs/search-engines.md`.
- **Exact search** (`server/search.blood`): SQLite FTS5 in the store gives row numbers; the picture
  filters and orders them; snippets are cut from the stored text.
- **Live updates** (`server/live.blood`): the tick that follows Mail also tells the listeners of
  `/v1/events`. Requests and ticks share one thread, so a client that connects cannot miss a
  change between its first event and the next. A client that does not read is cut off at 1 MB.
- **Mail.app** (`lib/mailapp`): the only package that talks to it. Start hidden, check for
  new mail, save one attachment. Only for the real mailbox, never for a folder given with `--mail`.
- **Changes** (`server/jobs.blood`, `server/worker.blood`): actions, drafts and sending. A route checks the request
  (`plan_action` for an action), queues a job under the state mutex and answers 202. A second
  thread (`run_writes`) takes the jobs in the order they came and asks Mail one thing at a time,
  with `osascript` and a 30 s limit, outside the mutex. An action is queued by the message's
  lasting id and planned again when its turn comes, because a move gives the message a new row in
  Mail; when Mail does not know the row yet, nothing was changed and the job asks again, for up
  to 4 s. No answer in time is `unknown` and is never asked twice. A job's error is one of
  applemaild's own sentences, picked by AppleScript's error number: never Mail's words, which
  can name a mailbox or an address. Drafts are the `drafts` table of `store.db`, opened by
  `open_drafts`, which never empties the index; a send that the server did not see end becomes
  `unknown` at the next start. A draft goes to Mail only while it is `sending`, and only a draft that is
  `sending` can be noted as ended, so work that is in the queue twice cannot send it twice. A store that
  cannot be read or written answers **500** `store_error`, never "no such draft". A draft's files are rows of `draft_files` and bytes under
  `drafts/<draft>/<file>/` in applemaild's folder; adding or removing one moves the draft a
  revision on, like any other change to what would go out. A reply or a forward is Mail's own
  (`reply`, `forward`), for the headers and the answered mark, with Mail's recipients and text
  taken out and the draft's put in; what the server fills in when such a draft is made
  (`fill_from_message`) is only a start that the client can change. The worker reads the draft
  and looks the message up when the send's turn comes. Every step of a job and every change of
  a draft is put in `WriteState.news`, and the tick sends it to the listeners whose token may
  read drafts. Trash and archive are moves, never `delete`. What Mail's scripting
  cannot really do on Gmail is refused and not tried: `plan_action` and the rest after a restore
  (`rest_left`) hold what was measured. MCP shows actions
  and drafts only to an `actions` token, and sending only to a `send` token when the server has
  `--dangerously-allow-mcp-send`.

## index

`index_once` in `server/store.blood`. Loads the picture, asks the store what it has read, and
reads what is new or changed: a message with no row, a partial file that became whole, a file
that arrived. Files are read and parsed on all cores (`par_map`), written in one thread. The
text is stored as it is; the full-text index gets the folded text (lower case, no accents), so
it matches the way subject search does. Before a batch the row numbers are written to `meta`;
a run that dies leaves them there and the next run reads them one at a time and marks the one
that kills it, so one bad message cannot stop the index for good.

## Why it is built this way

- **System SQLite, not Blood's `bsqlite`**: 10 times faster on Mail's index and it has FTS5.
  And only one engine should ever touch Mail's live files.
- **A second process for indexing**: parsing mail is the risky part, and a trap in Blood ends the
  process. The server stays up; the indexer is restarted by the next change.
- **Ids from the Message-ID header**: Mail's row numbers are not stable, and its Exchange store
  will be rebuilt when Microsoft retires EWS in 2027.
- **The store is an index, not a copy**: Mail stays the one place mail lives. Delete `store.db`
  and the index is rebuilt in about 15 s. Drafts are the one thing kept only there, so deleting
  `store.db` deletes them too; they are never written to Mail's Drafts.

## Staying in step with Mail

- **Mail's index changed** (size or time of the file or its `-wal`): load again once it is
  quiet for one tick, or after 2 s of writing, and never more often than ten times the cost of
  a load. A change is in the API about 0.3 s after Mail commits it.
- **The store changed** (the indexer wrote): take the attachment counts from it again.
- **Mail wrote, but nothing is new**: it does so about once a second while it checks for mail.
  `server/wal.blood` reads in SQLite's write-ahead log which pages were written. Only Mail's own
  notes (`properties`, counters in `mailboxes`): nothing to do. Anything else, or not certain:
  `index_print` looks at every message in 25 ms, and only when that differs the index is loaded.
  This took the server from 5.5% to 0.4% of one core with a check every 5 s.
- **Loading** reads the whole index in one transaction. Mail writes while the server reads; with
  one transaction per query a new message came without its subject, or crashed the load.
- **A new message has no file yet, or a partial one**: look once a second for up to 10 minutes,
  and record a change when it comes. Mail often lists a message before its text is there.
- **Every `--check-every` seconds** (1800): ask Mail to check for new mail in every account, when
  Mail runs. Only a safety net: Mail hears of new mail by itself (IMAP IDLE, Exchange's own
  push). Do not make this short. At every check Mail reads the state of every message of a Gmail
  account again: 3.6 MB and 4 s of processor time for 47,000 messages. Every 5 s passes Google's
  2,500 MB a day in a few hours, and even every 2 minutes comes to 2,600 MB; Google then locks
  the account out for 1 to 24 hours. `POST /v1/refresh` does it now.
- **How fast new mail comes** (measured 2026-12-30): Gmail tells Mail 19 to 35 s after it has the
  mail, and Mail has it within 1 s after that. A restart of Mail changes nothing. A check finds a
  mail in 4 to 7 s in a small account. `docs/google.md` is the way around it.
- **A file Mail has not downloaded is asked for**: Mail is told to save the message's
  attachments, which downloads them into Mail's own store; the server then serves from there.
