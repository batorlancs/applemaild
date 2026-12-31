# API

`http://127.0.0.1:8025`, this Mac only. JSON, UTF-8. Reads are `GET`. The routes that change
something are named below: reversible actions, drafts, sending, and the two older `POST`s
(`/v1/refresh`, `/mcp`). An error is `{"error": {"code", "message"}}` with status 400, 401, 403,
404, 409, 500 or 503. Dates are Unix seconds.

## Who may ask

Every request, `/mcp` and `/v1/health` too, needs `Authorization: Bearer <token>`. There are
three levels, strongest last; a stronger token may do everything a weaker one may:

| Scope | Token file | May |
| --- | --- | --- |
| `read` (default) | `token` | every GET route, events, MCP read tools |
| `actions` | `token-actions` | read, plus reversible actions and drafts (REST and MCP) |
| `send` | `token-send` | actions, plus sending a draft |

They live in applemaild's folder (`~/Library/Application Support/applemaild`, for this user
only). The server makes the read token at its first start. `applemaild token` prints it;
`--scope actions` or `--scope send` makes that token at the first ask. `--header` writes a JSON
object of headers instead. A running server reads the `actions` and `send` token files again
every two seconds: a stronger token works within seconds of being made, with no restart, and
one whose file is deleted stops working. The read token is read at the start only: to change
it, delete its file and start the server again.

```
curl -H "Authorization: Bearer $(applemaild token)" 127.0.0.1:8025/v1/health
```

| Answer | When |
| --- | --- |
| **401** `no_token` | the token is missing or wrong |
| **403** `token_scope` | the token is valid but not strong enough for this route |
| **403** `wrong_host` | `Host` is not `127.0.0.1` or `localhost` with the port |
| **403** `from_a_page` | the request has an `Origin`: it comes from a web page |

The token, the host name and the token's scope are checked on the head of a request, before
its body is read, and so is its length: at most 2 MiB, and 25 MB for the one route that takes
a file of a draft (**413**). A program without the right token cannot make the server hold a
request in memory.

This keeps out web pages, other users of the Mac and sandboxed apps. It does not stop a program
that runs as you and looks for the token: that program could read `store.db` beside it as well.
A token file itself is readable only by you.

## Ids

- **Message `id`**: 16 hex letters, made from the account and the Message-ID header. It stays the
  same when Mail renumbers its rows, moves the message or rebuilds its store. A second copy of a
  message in another folder of the same account has its own id. Mail's row number (`rowid`) also
  works wherever an id is asked for, and is only good until Mail renumbers.
- **Mailbox `id`**: 16 hex letters, made from the mailbox's address in Mail.
- **Account `id`**: Mail's own UUID for the account.
- **Conversation `id`**: Mail's number. It changes when Mail regroups; ask by message to be safe.

## Routes

| Route | Gives |
| --- | --- |
| `/v1/health` | `status` (`ok`, `degraded`), `errors[]` when degraded: see "Health", `loaded, revision, messages, mailboxes, accounts, indexed, load_us, reloads, requests` |
| `/v1/accounts` | `accounts[]`: `id, kind (imap, ews, local), name, address, mailboxes, messages, unread` (unread of the inboxes) |
| `/v1/mailboxes?account=` | `mailboxes[]`: `id, rowid, account, name, path, role, messages, unread` |
| `/v1/messages?…` | `revision, messages[], next`: one page, newest first |
| `/v1/messages/{id}?html=1&max_chars=N` | one message with its text and files |
| `/v1/messages/{id}/raw` | the message as it is in Mail's file, `message/rfc822` |
| `/v1/messages/{id}/files/{part}` | the bytes of one file; with `?path=1`, JSON `path, name, type, size` of it on disk |
| `/v1/messages/{id}/conversation` | the conversation the message is in, oldest first |
| `/v1/conversations?…` | `revision, conversations[], next`: conversations that hold a matching message |
| `/v1/conversations/{id}` | one conversation with `messages[]`, oldest first |
| `/v1/search?q=…&in=…` | best match: `revision, order, messages[], next`, each message with `matched` and `snippet`; the other modes: `revision, total, messages[], next` |
| `/v1/changes?since=N` | `revision, reset, changes[]`: `revision, what (added, changed, removed), id` |
| `/v1/events?since=N` | the same as `/v1/changes`, as a stream that stays open: see "Live updates" |
| `POST /v1/refresh` | asks Mail to check for new mail now and loads its index again; `revision, asked_mail` |
| `POST /v1/actions` | queue one reversible action on a message; **202** `job` (scope `actions`) |
| `/v1/drafts` | `drafts[]` (scope `actions`) |
| `POST /v1/drafts` | create a draft in applemaild's store: a new message, a reply or a forward; **201** draft |
| `/v1/drafts/{id}` | one draft |
| `PATCH /v1/drafts/{id}?rev=N` | change a draft; `revision` goes up by one |
| `DELETE /v1/drafts/{id}` | delete a draft and its files; not one that is being sent right now |
| `POST /v1/drafts/{id}/files?name=…&rev=N` | add a file to a draft: the body is the file's bytes; **201** draft |
| `/v1/drafts/{id}/files/{file}` | the bytes of one file of a draft |
| `DELETE /v1/drafts/{id}/files/{file}?rev=N` | take a file off a draft; the draft |
| `POST /v1/drafts/{id}/send?confirm=N` | queue sending a draft through Mail; **202** `job` (scope `send`) |
| `/v1/jobs/{id}` | a queued Mail change: `id, kind, status, error`, and what it is about |
| `POST /mcp` | MCP (JSON-RPC 2.0): tools for agents, following the token's scope |

## Health

`status` is `ok`, or `degraded` while something keeps failing. The server then goes on answering
from what it last had and tries again by itself. `errors[]` holds `what` and SQLite's `message`:

| `what` | Means |
| --- | --- |
| `mail_index` | Mail's index cannot be loaded: lists stay as they were at `loaded` |
| `search_index` | the ranked search cannot be built: `in=best` answers from the last one |

`loaded` is when Mail's index was last loaded (Unix seconds). It is loaded only when Mail changed
something, so an old time alone is no fault.

## Query strings

**A query string is taken whole or refused**, on every route. A name the route does not take, one
given twice, or a value that makes no sense (`unread=maybe`, `since=2026-02-30`, `limit=501`) is
**400** `bad_request` with a message that names it; it is never left out. Switches are `1`, `0`,
`true` or `false`. An id that names nothing is **404**. The one value that is not refused is a
`since` of `/v1/changes` and `/v1/events` that is no revision: the answer is `reset: true`. The
MCP tools hold to the same for their arguments.

## Filters (`messages`, `conversations`, `search`)

`account=<id>` · `mailbox=<id or rowid>` · `role=inbox|sent|drafts|archive|all|trash|junk|outbox|flagged|important|other`
· `unread=1` · `flagged=1` · `attachments=1` · `since=` and `until=` (Unix seconds or `YYYY-MM-DD`)
· `limit=` (1 to 500, default 50) · `before=<next of the page before>` · `brief=1` (few fields, for agents).

A Gmail message is in one mailbox (All Mail) and carries its other folders as `labels`; filtering
by a mailbox or a role finds it through either.

## Message

List entry: `id, rowid, account, mailbox, role, subject, from {name, address}, to[], cc[], bcc[],
date, sent (Unix seconds), read, flagged, answered, forwarded, size, attachments, conversation,
labels[]`.

One message adds: `body` (`full`, `partial`: Mail holds the text and has cut files out, or
`missing`: no file on this Mac), `message_id, in_reply_to, references[], reply_to[]`, `text`,
`text_from` (`plain`, `html`: made from the HTML, `none`), `html` when asked, `truncated`, and
`files[]`: `part, name, type, size, inline, content_id, state`, and `inside` (the part number of
the forwarded message a file is in). A file's `state` is `in_message`, `saved` (Mail keeps it
beside the message) or `not_downloaded`.

`attachments` in a list entry counts the files a reader would call attachments: not the pictures
the HTML shows (`inline`), not what is inside a forwarded message. It is exact once the message
is indexed; before that it is Mail's own count, which misses files inside whole messages.

### A file Mail has not downloaded

`GET /v1/messages/{id}/files/{part}` for a `not_downloaded` file asks Mail to download the
message's attachments and answers **202** `{"state": "downloading", "retry_ms": 500}`. Ask
again until it is 200: a small file takes about 3 s, longer while Mail is busy. Mail is asked
at most once a minute per message. With `--no-mail`, or on a folder given with `--mail`, the
answer is **409** `not_downloaded`.

A message file over 256 MB is not read whole: the message answers with `"too_large": true` and
what the first 32 MB hold, its `/raw` and the files inside it answer **413** `too_large`.
Files Mail keeps beside such a message are served as usual.

## Search

**Best match (`in=best`, the default)** answers `"order": "best"` and puts the likeliest message
first. A message does not need every word. Each word is also found in other forms and spellings
(`strasse`, `Straße`), inside longer words and numbers, and with a typing mistake. `|` asks in
several ways at once: `dentist invoice | zahnarzt rechnung`. `matched` lists the words of the
message that fitted. There is no `total`; `next` is a position, given back as `before`. It knows
words, not meaning: asking in several ways is how a synonym or another language is found.
Until the index is built (about 1 s after the start), and for a query with a quoted phrase, the
answer is that of `in=all`.

The other values of `in=` want every word there, and answer newest first:

| `in` | Looks in | Matches | Answered from |
| --- | --- | --- | --- |
| `any`, `subject`, `from`, `to` | subject, sender, recipients | any part of a word | memory |
| `body` | message text | whole words; `word*` for a start; `"a phrase"` | the store's full-text index |
| `all` | both of the above | as each does | both, joined |

Case and accents never matter (`szamla` finds `Számla`). `total` is the number of matches: these
modes are complete lists, best match is an order.
`in=body` answers 503 `index_not_ready` until `applemaild index` has run once; `in=all` then
still answers from memory.

## Changes

Keep the `revision` of any answer. `GET /v1/changes?since=<revision>` lists what happened after
it. `reset: true` means the server no longer has that far back (or was restarted): load again.
A revision from before a restart always gives `reset: true`: revisions go on from the clock.
A message is `changed` when anything a list shows of it is new (read, flagged, moved, labelled,
subject, sender, attachments, row number), and when its text arrives after it was listed.
`ETag` is planned; see `docs/architecture.md`.

## Live updates

`GET /v1/events?since=<revision>` stays open and sends what changes, as Server-Sent Events:

```
event: changes
id: 1798632000012
data: {"revision":1798632000012,"reset":false,"changes":[{"revision":1798632000012,"what":"added","id":"7f1c..."}]}
```

`data` is an answer of `/v1/changes`, so a client needs one piece of code for both:

1. Connect. The first event comes at once.
2. `reset: true` (always, when no `since` is given): load the lists again.
3. Else, for each change: `removed` drops the id, `added` and `changed` ask for
   `/v1/messages/{id}` again. A 404 means it is gone already.
4. Keep the `revision`. After a break connect with it as `since`, or as the `Last-Event-ID`
   header, and the first event holds what was missed.

One event per revision, about 0.3 s after Mail writes its index. An event lists at most 2,000
changes; more is a `reset`. A comment line comes every 15 s: a client that hears nothing for 30 s
should connect again. The token is needed as everywhere, so a browser's own `EventSource`, which
can send no headers, cannot be used; `fetch`, `URLSession` and `curl -N` can.

**Jobs and drafts.** A stream opened with an `actions` or `send` token also gets two more kinds
of event, within 0.2 s of what they tell:

```
event: job
data: {"id":12,"kind":"send","status":"done","error":"","draft":4}

event: draft
data: {"id":4,"revision":5,"state":"sent"}
```

`job` is the answer of `/v1/jobs/{id}`, sent each time the job's `status` changes (`queued`,
`running`, then how it ended), so no client has to ask again and again. `draft` says that a
draft was made, changed (its text, its recipients or its files), queued for sending, sent or
not, or deleted (`state: "deleted"`), whoever did it: this client, another one, or an agent
over MCP. It carries no text; read `/v1/drafts/{id}` for the draft. The `id` line of these
events is the current revision of the mail, like every other. They are not kept: after a break,
read `/v1/drafts` again. A stream opened with a `read` token never gets them. A stream that is
open stays as it was opened: deleting a token's file keeps out new requests, and a stream that
was opened with that token goes on until it is closed or the server starts again.

## Actions, drafts, jobs and sending

**A body is taken whole or refused.** A field that is misspelled, given twice, `null` or of the wrong
type is **400** `bad_request`, the message names it, and nothing is made or changed: it is never
treated as a field that was not given. `to`, `cc` and `bcc` are text, not lists. The MCP tools hold
to the same.

These change things, so they need a token of the right scope. Mail.app is single-threaded and
its AppleScript can wait; requests that ask it only queue work and answer **202** with a `job`
id. One worker thread asks Mail one thing at a time, in order.

### Reversible actions

`POST /v1/actions` with scope `actions`:

```json
{"id": "<message id or rowid>", "action": "flag"}
```

`action` is `read`, `unread`, `flag`, `unflag`, `move`, `archive` or `trash`. `move` also
needs `mailbox` (a mailbox `id` or `rowid` of the same account). `archive` and `trash` go to the
account's archive or Trash mailbox. **Nothing is ever permanently deleted**: `trash` is a move
to Trash, and there is no delete action.

What is wrong with a request is said at once, and nothing is queued:

| Answer | When |
| --- | --- |
| **400** `bad_request` | the body is not a JSON object or has a field it does not take, the action is not one of the seven, or `move` has no `mailbox` |
| **404** `not_found` | no such message, or no such mailbox |
| **400** `cross_account` | the mailbox is in another account |
| **409** `already_there` | the message is already in that mailbox, in Trash, or in the archive |
| **404** `no_destination` | the account has no Trash, or no archive mailbox |
| **409** `not_possible` | Mail cannot do this on a Gmail account: see below |
| **409** `too_soon` | the message came out of Gmail's Trash less than 3 minutes ago: see below; the message says how many seconds are left |
| **409** `not_real_mailbox` | the server runs on a folder given with `--mail`, or with `--no-mail`; Mail is never asked |
| **503** `busy` | 200 changes already wait for Mail |

Otherwise the answer is **202** `{"job": N}`. Mail does a change in about 0.2 s, and it shows in
the API about half a second after that, when Mail has written its index. A move gives the
message a new `rowid`; its `id` stays. Several changes to one message can be asked at once: they
run in order, and each looks the message up again when its turn comes. Mail must be running;
applemaild does not start it for a change.

**Gmail.** Gmail keeps every message in All Mail and files it under labels, which Mail shows as
mailboxes. Through Mail, measured on a Gmail account (`docs/findings/actions.md`):

- `read`, `unread`, `flag`, `unflag` and `trash` work as everywhere.
- `move` into a mailbox files the message under it, and it stays in the ones it was in: a
  message moved from All Mail to the inbox is in the inbox again.
- `archive` is refused with `not_possible`. Mail's scripting cannot take a message out of the
  inbox: Mail shows it gone, and at its next exchange with Gmail, up to minutes later, it is back.
- Out of Trash or Spam a message can be moved to All Mail only (`not_possible` otherwise), and
  from there into a mailbox, 3 minutes later (`too_soon` before). Gmail drops a label that is
  put on a message fresh out of Trash, a minute after Mail said it was done; after 3 minutes it
  keeps it. The server only knows of the restores it did itself.

Accounts with plain folders (Exchange, other IMAP) are moved the plain way. That path has unit
tests but was not run against a live account.

### Drafts

When applemaild's own store cannot be read or written, every draft route answers **500**
`store_error`: never an empty list or "no such draft".

Drafts live only in applemaild's own folder: the draft in `store.db`, its files beside it. They
are never put in Mail's Drafts, and nothing is sent until someone sends one. They are in tables
of their own, which a rebuild of the search index leaves alone.

A draft is:

`id, kind, message, from, to, cc, bcc, subject, body, files[], revision, state, error, created, updated`

- `kind` is `new`, `reply`, `reply_all` or `forward`. For the last three, `message` is the `id`
  of the message that is answered or passed on. Both are set when the draft is made and cannot
  be changed afterwards.
- `from` is one address, alone (`me@example.com`): the account to send from. Mail adds the name
  that account has in Mail.
- `to`, `cc` and `bcc` are recipients separated by commas. A recipient is an address
  (`ann@example.com`) or a name with its address in angle brackets (`Ann Lee <ann@example.com>`).
  A name with a comma in it goes in double quotes (`"Lee, Ann" <ann@example.com>`). The address
  is ASCII with one `@`; the name is up to 200 bytes without quotes, angle brackets, backslashes
  or line breaks. Anything else is refused with **400**, when the draft is made and not only
  when it is sent. The answer shows the lists tidied, in a form that can be sent back as it is.
- `subject` is one line of at most 4096 bytes, as is each list of recipients; `body` is plain
  text of at most 512 KiB.
- `files[]` are `id, name, size`: what goes out as attachments, in this order.
- A draft's `id` is never given to another draft, also not after it was deleted.

`GET /v1/drafts` lists newest first.

- `POST /v1/drafts` takes any of `kind, message, from, to, cc, bcc, subject, body` and makes a
  draft with `revision: 1`, `state: "draft"`.
- `PATCH /v1/drafts/{id}` changes the fields it is given and keeps the rest. With `?rev=N` it
  refuses with **409** `stale` unless the draft is still at revision N. `revision` goes up by one.
- `DELETE /v1/drafts/{id}` deletes it, and its files.

Only a draft in state `draft` or `failed` can be changed; a sending, sent or unknown one
refuses with **409** `not_editable`. Changing a `failed` draft makes it a `draft` again. Any
draft can be deleted except one that is being sent right now (**409** `not_deletable`):
deleting sends nothing, a sent draft is only the record of what went out, and one whose send
nobody knows the end of (`unknown`) is deleted once someone has looked in Mail's Sent.

**A reply or a forward** is made with `kind` and `message` (a message `id` or `rowid`; **404**
when there is no such message). The server then fills in what the request does not give:

| Field | A reply | A forward |
| --- | --- | --- |
| `from` | the address of the account the message is in | the same |
| `to` | the sender, or where the sender asks for replies (`Reply-To`); for a message you sent yourself, the people it went to | nothing |
| `cc` | nothing; for `reply_all` everyone else the message went to, without your own address (the first people only, when they are more than a list holds) | nothing |
| `subject` | `Re: ` and the subject, unless it starts with `Re:` | `Fwd: ` and the subject, unless it starts with `Fwd:` or `Fw:` |
| `body` | your `body`, then `On 2026-12-30, Ann Lee <ann@example.com> wrote:` and the message's text with `> ` before every line | your `body`, then `---------- Forwarded message ----------`, the message's From, Date, Subject, To and Cc, and its text |
| `files` | nothing | the message's attachments, copied into the draft |

Your own address is the one the account signs in with; a message in a Sent mailbox counts as
yours whatever address it was sent from. Where replies are asked for (`Reply-To`) is known
only for a message Mail has downloaded.

`"quote": false` leaves the message's text out of the body; at most 200,000 bytes of it are put
in. What is filled in is an ordinary start: every field can be changed afterwards, and what is
sent is the draft as it then stands, never more. A forward does not take along the pictures a
message shows inside its text, nor files Mail has not downloaded or that are over 25 MB
together; the answer of the `POST` names those in `not_copied` (ask for the file with
`/v1/messages/{id}/files/{part}` first, which makes Mail download it, and make the draft again).

**Files.** `POST /v1/drafts/{id}/files?name=report.pdf` with the file's bytes as the body adds
a file and answers **201** with the draft. `DELETE /v1/drafts/{id}/files/{file}` takes one off.
Both move the draft one `revision` on, so a send that was confirmed before no longer goes
through; both take `?rev=N` like `PATCH`. `GET /v1/drafts/{id}/files/{file}` gives the bytes
back. The name is one line of up to 200 bytes; `/` and `:` in it become `_`. A draft takes up
to 50 files of 25 MB together (**413** `too_large`). The bytes are kept in applemaild's own
folder, which only this user can read, and are removed when the draft is deleted or sent; a
sent draft still lists what went out. Files are added over REST only: an agent on MCP can read
a draft's file names and cannot attach a file.

### Sending

`POST /v1/drafts/{id}/send?confirm=N` needs scope `send`. What is refused, in this order:

| Answer | When |
| --- | --- |
| **400** `confirm_required` | there is no `confirm` |
| **409** `stale` | `confirm` is not the draft's current `revision`: its text, recipients or files changed since it was read |
| **409** `not_sendable` | the draft is already sending, sent or unknown |
| **400** `bad_request` | the query has anything but `confirm`; or the draft has no recipient in `to`, or no address in `from` |
| **409** `message_gone` | the message a reply or a forward is about is not in Mail any more |
| **409** `not_real_mailbox` | the server runs on a folder given with `--mail`, or with `--no-mail` |
| **503** `busy` | 200 changes already wait for Mail |

`from` is needed, and it must be an address of an account that is switched on in Mail. Mail
would otherwise send from its default account without saying so; here the job fails instead and
nothing is sent.

An `Idempotency-Key` header names one send. The same key again, while the draft is sending or
after it, answers **200** `{"duplicate": true, "draft": ...}` and sends nothing; so a client that
did not hear the first answer can ask again.

A queued send is **202** `{"job": N}` and the draft's state becomes `sending`. The worker asks
Mail.app to send it through your own account (AppleScript, not SMTP). When Mail takes it, the job
is `done` and the draft is `sent`: handed to Mail, which sends it and keeps the copy in Sent
(about 1 s for Mail to take it, 10 to 150 s until Gmail has filed the copy). Whether it is
delivered is Mail's and the mail server's matter. A job that `failed` sent nothing, and its
draft can be changed and sent again.

**What goes out is the draft, and only the draft.** The mail has the draft's recipients, with
their names, its subject, its text and its files. A reply or a forward is Mail's own reply to
or forward of the message, so it carries the headers that keep the conversation together, and
Mail marks the message as answered or forwarded. But the recipients Mail would pick for it and
the text Mail would put in it are taken out before the draft's are put in, and the recipients
are counted before sending: a mail never goes to someone the draft does not name. The files are
checked to be there, as they were added, before Mail is asked; Mail attaches a file it cannot
read as nothing, without a word.

No answer within 30 s, or a server that stops during a send, leaves the job and the draft
`unknown`: Mail may or may not have sent it. Nothing is tried again by itself; look in Mail's
Sent before sending again. Mail must be running: applemaild does not start it for a send
(`--keep-mail-running` keeps it running). When Mail fails after it made the message (it has not
been seen to), the unsent message is left in Mail's own Drafts, and the job says `failed`.

**A window in Mail.** A Mail that applemaild started itself (`--keep-mail-running`) and that
nobody has opened since sends with no window on the screen. Once Mail's own window has been
opened, Mail has a window of each mail on the screen from when the message is made until it
is sent, about half a second, until Mail is quit and started hidden again. Mail is not
brought to the front for it: the window is behind the window of the program you are working
in, and seen only where that leaves Mail uncovered. Nothing in Mail's scripting sends
without it then, also not a reply "without a window" or hiding Mail afterwards
(`docs/findings/sending.md`). Someone typing in Mail at that moment could type into it.

**Mail can send 30 to 60 mails by script, then it has to be started again.** Each message made
by script holds on to a little of Mail for good (`docs/findings/sending.md`); after 30 to 60 of them
since Mail was opened, Mail answers no script any more, also none for an action or for
downloading a file. applemaild cannot cure that and never quits Mail itself. A job then ends
`failed` with "Mail does not answer scripts; quit Mail and open it again", and nothing was
sent or changed: both scripts first ask Mail something small and wait 8 s for it. The one job
that meets the worn-out Mail first may still end `unknown`, after 30 s. On a Mac where the
owner has turned off the system feature flag `Mail/Linwood` no such limit was seen
(`docs/findings/sending.md` has the command and how to undo it).

**How the text arrives.** As it was written, in the plain-text part line for line and in the
HTML part Mail makes from it. Mail would send text that a script gives it as a quotation
(`> ` before every line), so applemaild gives the text as a signature that it makes in Mail
for that one mail and deletes again; for about a second during a send Mail's list of
signatures has one called "applemaild: the text of one mail" (`docs/findings/sending.md`). A file of
the draft comes before the text in the mail, and where it stands the plain-text part has a
line with one placeholder character. The text is plain: there is no HTML body of your own.

### Jobs

`GET /v1/jobs/{id}` gives `id, kind (action or send), status, error`, and what the job is
about: `draft` for a send, `message` and `action` for an action. `status` is `queued`,
`running`, `done`, `failed` or `unknown`. Every change of it is also an event on `/v1/events`
("Live updates"), so a client that listens there need not ask. `error` says why in words of applemaild's own; it
never has anything from a message, a mailbox name or an address in it. Jobs run one at a time,
in the order they were asked. They live in memory only: the last 500 are kept, and after a
restart their ids start again.

## MCP tools

Read tools, for every token: `mail_search`, `mail_list`, `mail_read`, `mail_conversation`,
`mail_folders`, `mail_file`, `mail_status`. Lists come in the brief form. Connect a client that
speaks MCP over HTTP to `http://127.0.0.1:8025/mcp`.

The tools take the filters above as arguments. `mail_read` has `max_chars` (default 20,000);
`mail_search` answers best match first and tells the agent to ask in several ways with `|`;
`mail_file` answers with a path on disk, not bytes; `mail_folders` gives accounts and
mailboxes in one call. A brief list entry is `id, date (ISO 8601), from, subject, in (role)`
and `unread, flagged, files` only when set: about 200 bytes a message, a fifth of the full one.

With an `actions` token, MCP also lists `mail_action`, `mail_drafts`, `mail_draft`,
`mail_draft_new`, `mail_draft_edit`, `mail_draft_delete` and `mail_job`. They call the same
paths as the REST routes and follow the same rules; a call that is refused comes back as a tool
result with `isError: true`. `mail_draft_new` makes replies and forwards too (`kind`, `message`,
`quote`), and recipients may have names. There is no tool that attaches a file: a forward takes
the message's own files along, and anything else a person adds over REST. A `read` token sees only the read tools, and its instructions say
read-only.

`mail_send_draft` (id, `confirm`, optional `key`) sends immediately. It is listed and callable
only when **both** the token has scope `send` **and** the server was started with
`--dangerously-allow-mcp-send`. That flag is off by default and prints a warning at start. It
lets an MCP client send mail to real people without a person in between; agents must never turn
it on themselves. Even then, sending on a test folder or with the wrong `confirm` is refused.
Without the flag, no MCP token, not even a send one, can send; only REST can.

## Starting it

```
applemaild                      serve the real mailbox on 127.0.0.1:8025
applemaild --port 9000 --data DIR --mail DIR --accounts FILE
applemaild --no-index           do not start the indexer when mail changes
applemaild --no-mail            never ask Mail.app for anything
applemaild --check-every 1800   ask Mail to check for new mail this often, in seconds (0 never)
applemaild --check-locked 1800  the same while the screen is locked
applemaild --keep-mail-running  start Mail without a window when it is not running
applemaild --dangerously-allow-mcp-send
                                DANGER: let MCP clients with a send token send drafts without a
                                person; off by default, prints a warning, agents must never set it
applemaild token [--scope read|actions|send] [--header]
                                print a token (default read); make it on first ask; restart the
                                server after making a stronger one
applemaild index [--limit N]    bring the search store up to date and exit
```

Actions and sending are only for the real mailbox, never for `--mail DIR` or `--no-mail`.
