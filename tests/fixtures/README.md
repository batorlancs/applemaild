# Invented mail

A fake Apple Mail folder with the layout of the real one, so the server and its tests run with
no real mail. Every name, address and text is invented. Python 3.9 or later, standard library only.

```
python3 tests/fixtures/build.py --out tests/fixtures/out [--scale N] [--seed S]
python3 tests/fixtures/check.py [--root tests/fixtures/out] [--fresh] [--all]
python3 tests/fixtures/mutate.py --root tests/fixtures/out <action> ...
python3 tests/fixtures/selftest.py        # build, check, every action, check after each (1 minute)
```

| File | What |
| --- | --- |
| `build.py` | builds the folder; the same seed gives the same files and the same `expected.json` |
| `mutate.py` | changes a built folder the way Mail does while it runs, and keeps `expected.json` true |
| `check.py` | verifies a folder against `expected.json` with Python's `email` and `sqlite3`; shares no code with the builder |
| `storelib.py` | the layout rules the builder and `mutate.py` share |
| `selftest.py` | tests of these tools |
| `out/` | the default build (ignored by git). `just fixtures` makes it when it is missing or older than `build.py` or `storelib.py` |

Default build: 300 messages, 0.2 s. `--scale 100000`: 16 s, 660 MB. `--scale 200000`: 30 s, 1.3 GB.

## What is in `out/`

```
V10/MailData/Envelope Index (+ -wal, -shm)   Mail's index: the 10 tables the server reads, same columns and indexes
V10/<account uuid>/.mboxCache.plist          folder tree with IMAPMailboxAttributes (the role of a Gmail folder)
V10/<account uuid>/<A>.mbox/<B>.mbox/Info.plist
        .../<store uuid>/Data/<d>/<d>/Messages/<rowid>.emlx | <rowid>.partial.emlx
        .../<store uuid>/Data/<d>/<d>/Attachments/<rowid>/<part>/<file>
Accounts4.sqlite     ZACCOUNT and ZACCOUNTTYPE
expected.json        the ground truth
filler.jsonl         with --scale: one line per filler message, same shape as a message in expected.json
stash/               whole copies of messages that had parts cut out; only mutate.py reads it
```

Five accounts: two Gmail (one with Hungarian folder names), two Exchange, and the local
"On My Mac" account that every real store has (`local://` urls, no messages, one file without a row).

Open the index **read-only**, as Mail's must be. The last three `ordinary-plain` messages
(`wal_rowids`) and every later change exist only in `Envelope Index-wal`: a reader that copies
the main file alone misses them.

## Covered by the default build

Each message has a `case`; `expected.json` → `cases` maps a case to its rowids. 97 special
messages, the rest `ordinary-*` (plain, alternative, html, attach, cut, cut-inline).

- **Text**: `plain-ascii-7bit`; `plain-{utf8,latin2,cp1250}-{8bit,qp,base64}` with encoded-word
  subjects (B and Q); `raw8bit-headers-{utf8,latin2,cp1250}` (Subject and From as raw bytes);
  `long-subject-folded`, `many-recipients`, `empty-body`, `no-subject`, `no-message-id`, `no-from`,
  `uppercase-accents`, `unaccented-spelling`.
- **HTML**: `html-only`, `html-only-entities` (named and numeric entities, `<style>`, `<script>`,
  comment), `html-only-latin2-base64`, `alternative`, `alternative-cp1250`,
  `alternative-related-inline-image`.
- **Attachments in the file**: `attachment-in-file` (no row in `attachments`, as in most real
  whole files), `-indexed`, `-and-beside`, `attachment-text-file`, `large-5mb`.
- **Partial files**: `partial-nothing-cut`, `partial-cut-on-disk`, `partial-cut-not-on-disk`,
  `partial-cut-some-on-disk`, `nested-dotted-parts` (1.2, 1.3, 2), `nested-gmail-inline-images`
  (2.2, 2.3), `inline-image-name-without-extension`, `inline-image-without-name`.
- **Forwarded**: `forwarded-message-in-file` (attachment at 2.2), `forwarded-message-cut` (saved as
  `Mail Attachment.eml`).
- **File names**: `filenames-in-file`, `filenames-cut`: RFC 2231, RFC 2231 in pieces, ISO-8859-2
  RFC 2231, encoded word, `name=` only, a `/` in the name.
- **Calendar**: `calendar-invitation-in-file`, `calendar-invitation-cut` (`Mail Attachment.ics`).
- **Threads**: `thread-two-accounts` (5 messages, each a row in a Gmail and in an Exchange account
  with one Message-ID: 10 rows, one conversation), `thread-one-account` (with a forward),
  `thread-gmail` (one message has References and no In-Reply-To).
- **Gmail labels**: `gmail-three-labels`, `gmail-two-labels`, `gmail-nested-label`,
  `gmail-archived-no-label`.
- **State**: `unread`, `flagged`, `deleted`, `unread-flagged`; `folder-{sent,drafts,trash,junk,archive,subfolder}`.
- **Damage**: `broken-truncated-base64`, `missing-file` (row, no file), `orphan_files` (file, no row).
- Rowids 950-1049, 20990-21089 and from 123990: no digit folder, then one, two and three.

`--scale N` adds N plain-text messages from rowid 200000, built from a vocabulary of about
150 words, so the probes below have exact answers at any size.

## Shape of `expected.json`

```
version, seed, scale, mutations            mutations: how many mutate.py actions ran since the build
paths      {mail_root, index, accounts_db}                      relative to the folder
accounts   [{uuid, type: gmail|exchange|local, scheme: imap|ews|local, name, user, dir, store_uuid}]
mailboxes  [{id, account, path, url, role, label, source, attributes, dir, total, unread, deleted}]
messages   [message]                       the 300; with --scale the filler ones are in filler.jsonl
cases      {case: [rowid]}
threads    [{conversation, message_ids, rowids, accounts}]      conversations of several Message-IDs
duplicates {message_id: [rowid]}           one Message-ID, several rows
search     {match, probes: [{word, subject: [rowid], body: [rowid], subject_folded, body_folded}]}
wal_rowids [rowid]      orphan_files [path]
filler     null | {count, first_rowid, last_rowid, file, removed: [rowid]}
counts     {messages, special, core}
```

- `mailboxes.role`: `inbox sent drafts trash junk archive all` or null. `label`: a Gmail label
  (rows in `labels`, `source` is the path of All Mail). `total` counts every row, `unread` is
  not read and not deleted, as Mail's own triggers count.
- A **message**:

```
rowid, case, account, mailbox, mailbox_id, role       where the row is; a Gmail message is in All Mail
labels [path], roles [role]                           roles: of the mailbox and of the labels
message_id, in_reply_to, references [id]              with angle brackets; message_id null when absent
subject                                               with its prefix ("Re: ")
from {name, address} | null, to [..], cc [..]
date (received), date_sent                            Unix seconds
read, flagged, deleted, answered, forwarded, draft, junk
conversation, partial, file | null, file_missing, broken: null | "truncated-base64"
body_text: exact text of the text/plain body | null   has_html, html_words [..], html_absent [..]
calendar: null | {method, uid, summary}
attachments [{part, mime, name | null, disk_name, inline, content_id, size, sha256,
              cut, in_file, on_disk, path | null, in_index, inside | null, truncated}]
summary: the row in `summaries` | null                size: messages.size
```

- `cut`: Mail cut it out of the file (headers, `X-Apple-Content-Length`, no body). `in_file`: its
  bytes are in the message file. `on_disk` and `path`: saved in `Attachments/`. `in_index`: has a
  row in `attachments`. `inside`: part number of the forwarded message that contains it.
  `disk_name`: the name Mail saves it under. `size` and `sha256` are of the decoded bytes, null
  when `truncated`. A `message/rfc822` part is listed, and so are the attachments inside it
  unless the whole part is cut out.
- Strings are NFC. `file`, `path` and `dir` are the exact names on disk, which are NFD.
- **Search**: `subject` and `body` are the rowids where the word is a case-insensitive substring
  (Unicode lower case) of the subject or of the body text (the text/plain body, else the visible
  text of the HTML). `_folded` also ignores accents. Rows marked deleted and both rows of a
  duplicate are included. Attachments, file names and forwarded messages never hold a probe
  word. `zzhiddenstyle` exists only in HTML markup and `nosuchwordanywhere` nowhere: both empty.
- With `--scale`, `expected.json` wins over `filler.jsonl`: a filler message that `mutate.py`
  touched is in `messages`, one it removed is in `filler.removed`.

## mutate.py

`add [--account A] [--mailbox P] [--subject S] [--body B] [--from F] [--partial] [--read]
[--reply-to ROWID [--renumber]]`, `read`, `unread`, `flag`, `unflag`, `delete`, `undelete`,
`move ROWID MAILBOX [--renumber]`, `complete ROWID`, `fetch-attachment ROWID [--part P]`,
`expunge ROWID`. Each writes the files, commits to the index on a connection of its own without
a checkpoint, updates `expected.json`, and prints one line of JSON (`rowid`, `new_rowid`, `file`).
`delete` sets the deleted flag; `expunge` removes the row and the file. `--renumber` gives the
message a new rowid (move) or the conversation a new id (reply), as Mail does.

## Layout rules, measured on the real store (December 2026, macOS 27.2)

Counts only were read from real mail. These are the rules the builder follows.

- Digit folders are the digits of `rowid / 1000`, last digit first; `Attachments` sits beside
  `Messages` in the same digit folder (63,186 of 63,186 files).
- The uuid folder inside `.mbox` is one uuid per account, the same in every mailbox, and is
  not the account's uuid. Folder names on disk are NFD; mailbox urls percent-encode the NFD form.
- emlx: byte count left-aligned in 10 characters, LF line ends, then an XML plist with
  `conversation-id`, `date-last-viewed`, `date-received`, `flags` (equal to `messages.flags`),
  `remote-id` (string), often `color`, and for Gmail `gmail-label-ids` (rowids of the label mailboxes).
- `messages.flags`: bit 0 read, 1 deleted, 2 answered, 4 flagged, 6 draft, 8 forwarded, 24 junk,
  34 partial file; bits 10-15 hold the number of rows in `attachments`, 63 when none.
- `attachments` has a row for each cut-out part (584 of 588 partial messages) and usually none
  for an attachment inside a whole file (7 of 10): it cannot be used to list or count attachments.
- `X-Apple-Content-Length` is the length of the encoded body (base64 in 76 columns with LF),
  or of the bytes when 7bit or 8bit. The part is headers, an empty line, an empty line, the boundary.
- Saved name: the header's file name; `Mail Attachment` plus `.png .jpeg .gif .ics .eml` when
  there is none; an extension is added to an inline image named without one. `text/calendar`
  parts are cut out too.
- Gmail: Drafts, Trash and Spam are real mailboxes with rows and files; INBOX, Sent, Important,
  Starred and user labels are label mailboxes (`source` = All Mail).
- `.mboxCache.plist`: `IMAPMailboxAttributes` has 1024 All, 4096 Drafts, 32768 Sent, 16384 Junk,
  65536 Trash, 131072 Important, 8192 Starred: the role of a Gmail folder in any language. Keys
  are modified UTF-7, `MailboxPathComponent` is the name. Exchange folders have 0.
- Accounts: a Gmail account's folder is named after its **IMAP child** row in `ZACCOUNT`, whose
  description and user name are null: they are on the parent (`com.apple.account.Google`).
  Exchange rows carry both. "On My Mac" is `com.apple.account.OnMyDevice`.
- `subject_prefix` holds "Re: " and `subjects` the rest. `recipients.position` runs on from To
  into Cc. One Message-ID in two accounts is two rows of `messages` and one of `message_global_data`.
- 58% of Exchange messages and 2% of Gmail messages have a row in `summaries`.

## Not like the real store

- `messages.message_id` is a hash of the Message-ID header that Apple computes in a way that was
  not found: here it is the first 8 bytes of SHA-256. `document_id`, `list_id_hash`, `type`,
  `fuzzy_ancestor` and the like hold the most common real value.
- Only the 10 tables above exist (the real index has 54), with no triggers.
- No real row has `deleted = 1`: the `deleted` cases and `mutate.py delete` exercise the column,
  not something Mail was seen to do. What Mail does to the index on a move, on completing a
  partial file and on fetching an attachment was not observed: `mutate.py` does the plausible thing.
- Info.plist has a few of the real keys. `ZDATACLASSPROPERTIES` is null. The character that
  replaces `/` in a saved file name (`_`) is a guess.
