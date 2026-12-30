# Next

Known gaps, ready to be picked up. Take a line out in the commit that closes it.

- `ETag` on lists (the revision) and on messages.
- Folder roles from `.mboxCache.plist` (`IMAPMailboxAttributes`) instead of folder names; needs
  a binary property list reader.
- Changing the ranked index in place: today one new message means building all of it again.
- Text that HTML hides (`display:none`) is still in `text` and in the search index.
- A stdio MCP command for clients that cannot speak MCP over HTTP.
- A failing indexer is not in `/v1/health`: it is a process of its own, and its exit code and
  message go nowhere when the server starts it.
- Draft attachments, display names with addresses (`Name <a@example.com>`), and HTML bodies:
  today plain addresses and a plain-text body.
- Mail turns the text of a scripted mail into a quotation (`docs/findings.md`): the plain-text
  part has `> ` before every line. Only sending without AppleScript would cure it, and that is a
  decision about what applemaild may do, not a fix.
- Archive on Gmail, and a move out of Gmail's Trash straight into a mailbox: Mail's scripting
  cannot do them (`not_possible`). Gmail's own API could, with a permission that can change mail.
- Moves on an account with plain folders (Exchange, other IMAP) were never run against a live
  account: only the unit tests of `plan_action` cover them.
- Actions on several messages in one request (`ids`), and a record of who asked for which change.
- A token made while the server runs (`applemaild token --scope actions`) is only known to the
  server after a restart.
