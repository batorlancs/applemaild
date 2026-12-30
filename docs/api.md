# API

`http://127.0.0.1:8025`, this Mac only. JSON, UTF-8. Everything is `GET` except the two `POST`
routes at the end, and nothing changes mail. An error is `{"error": {"code", "message"}}` with
status 400, 401, 403, 404, 409 or 503. Dates are Unix seconds.

## Who may ask

Every request, `/mcp` and `/v1/health` too, needs `Authorization: Bearer <token>`. The server
makes the token at its first start, in `token` in its own folder (`~/Library/Application
Support/applemaild`, for this user only). `applemaild token` prints it, `applemaild token
--header` as a JSON object of headers. To change it, delete the file and start the server again.

```
curl -H "Authorization: Bearer $(applemaild token)" 127.0.0.1:8025/v1/health
```

| Answer | When |
| --- | --- |
| **401** `no_token` | the token is missing or wrong |
| **403** `wrong_host` | `Host` is not `127.0.0.1` or `localhost` with the port |
| **403** `from_a_page` | the request has an `Origin`: it comes from a web page |

This keeps out web pages, other users of the Mac and sandboxed apps. It does not stop a program
that runs as you and looks for the token: that program could read `store.db` beside it as well.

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
| `POST /mcp` | MCP (JSON-RPC 2.0): the same reads as tools for agents |

## Health

`status` is `ok`, or `degraded` while something keeps failing. The server then goes on answering
from what it last had and tries again by itself. `errors[]` holds `what` and SQLite's `message`:

| `what` | Means |
| --- | --- |
| `mail_index` | Mail's index cannot be loaded: lists stay as they were at `loaded` |
| `search_index` | the ranked search cannot be built: `in=best` answers from the last one |

`loaded` is when Mail's index was last loaded (Unix seconds). It is loaded only when Mail changed
something, so an old time alone is no fault.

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

## MCP tools

`mail_search`, `mail_list`, `mail_read`, `mail_conversation`, `mail_folders`, `mail_file`,
`mail_status`. Lists come in the brief form. Connect a client that speaks MCP over HTTP to
`http://127.0.0.1:8025/mcp`.

The tools take the filters above as arguments. `mail_read` has `max_chars` (default 20,000);
`mail_search` answers best match first and tells the agent to ask in several ways with `|`;
`mail_file` answers with a path on disk, not bytes; `mail_folders` gives accounts and
mailboxes in one call. A brief list entry is `id, date (ISO 8601), from, subject, in (role)`
and `unread, flagged, files` only when set: about 200 bytes a message, a fifth of the full one.

## Starting it

```
applemaild                      serve the real mailbox on 127.0.0.1:8025
applemaild --port 9000 --data DIR --mail DIR --accounts FILE
applemaild --no-index           do not start the indexer when mail changes
applemaild --no-mail            never ask Mail.app for anything
applemaild --check-every 1800   ask Mail to check for new mail this often, in seconds (0 never)
applemaild --check-locked 1800  the same while the screen is locked
applemaild --keep-mail-running  start Mail without a window when it is not running
applemaild token [--header]     print the token a request must bring
applemaild index [--limit N]    bring the search store up to date and exit
```
