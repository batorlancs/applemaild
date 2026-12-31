# Mail's store, as applemaild reads it

Measured facts are in `docs/findings/store.md`. This is how the code uses them.

## Index (`MailData/Envelope Index`, SQLite, opened read-only)

| Read | From |
| --- | --- |
| Mailboxes and accounts | `mailboxes.url`: `imap://<account>/<path>`, `ews://<account>/<path>`; path is percent-encoded |
| Account names | `~/Library/Accounts/Accounts4.sqlite`, `ZACCOUNT.ZIDENTIFIER` = the account in the url |
| Messages | `messages` where `deleted = 0`, newest `date_received` first |
| Subject, sender | `messages.subject_prefix` + `messages.subject -> subjects`; `messages.sender -> addresses` |
| Recipients | `recipients (message, address, type 0 to, 1 cc, 2 bcc, position)` |
| Gmail labels | `labels (message_id, mailbox_id)` |
| Attachment count | `attachments (message)` until the message is indexed, then the exact count from applemaild's store |
| Message-ID header | `message_global_data.message_id_header` by `messages.global_message_id` |
| Flags | `read`, `flagged` columns; `flags & 4` answered, `flags & 256` forwarded |

## Files

```
<root>/<account>/<Part>.mbox/<Part>.mbox/<some uuid>/Data/<d>/<d>/Messages/<rowid>.emlx
                                                            .../Messages/<rowid>.partial.emlx
                                                            .../Attachments/<rowid>/<part>/<file>
```

- One `.mbox` folder per part of the mailbox path: `[Gmail]/All Mail` is `[Gmail].mbox/All Mail.mbox`.
- `<d>/<d>`: the digits of `rowid / 1000`, lowest first. Row 121965 is in `1/2/1`. Rows under 1000
  have no digit folders.
- `.emlx`: a line with a byte count, that many bytes of message, then a property list.
- A part Mail cut out keeps its headers, has an empty body and an `X-Apple-Content-Length` header.
  Its bytes are in `Attachments/<rowid>/<part>/`, where `<part>` is the MIME part number
  (`2`, `2.2`), or nowhere yet.

## Roles

`role_of` in `server/snapshot.blood` reads a folder's role from its name. Gmail folder names are
in the account's language and stored with accents apart from letters, so it matches plain
letters (`sszes lev` for `Összes levél`). Add a language there, with a test in
`server/text_tests.blood`.

## What changes under us

- Mail renames `N.partial.emlx` to `N.emlx` when the rest arrives: the indexer reads it again.
- Mail writes the index in bursts while it syncs: the server waits for a quiet moment.
- Mail renumbers conversations and, on a rebuild, rows: ids come from the Message-ID header.
