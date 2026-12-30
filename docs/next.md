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
- HTML bodies for drafts: today the text is plain.
- The text of a mail as a one-time signature instead of `content`, as quiet-mail does it: it
  arrives as written, without `> ` in the plain part (`docs/findings.md`). To settle first:
  it makes and deletes a signature in Mail for each send, and a reply would have to lose
  Mail's own quotation, since the draft's text already has the message quoted.
- A way to send that shows no window and does not wear Mail out: none exists in Mail's
  scripting, and the Shortcuts action "Send Email" is that same scripting
  (`docs/findings.md`). A Mail started hidden shows no window (4 of 4); to find out is how
  long that lasts once the user opens Mail, and whether a desktop (Space) of its own does
  the same for an opened Mail. The lost thread is gone on a Mac where the system feature
  flag `Mail/Linwood` is off (6 of 6 sends, after a restart of the Mac); that is a change
  to the system the owner makes, not applemaild, and a system update may undo it. Untried: Mail's Siri action `SendMail` from a shortcut, which makes no
  window but may be refused, and chooses a reply's recipients by itself.
- A file for a draft over MCP, and a file of another message as a draft's file without the
  client fetching it first.
- Drafts are applemaild's own: they are not in Mail's Drafts, so not on other devices, and
  Mail's own drafts cannot be changed or sent from here.
- A sender name per draft: Mail uses the name the account has.
- The other addresses of an account (aliases, or a login that is not the address): a reply
  fills `from` and leaves "yourself" out only for the address the account signs in with.
- Mail turns the text of a scripted mail into a quotation (`docs/findings.md`): the plain-text
  part has `> ` before every line. Only sending without AppleScript would cure it, and that is a
  decision about what applemaild may do, not a fix.
- Archive on Gmail, and a move out of Gmail's Trash straight into a mailbox: Mail's scripting
  cannot do them (`not_possible`). Gmail's own API could, with a permission that can change mail.
- Moves on an account with plain folders (Exchange, other IMAP) were never run against a live
  account: only the unit tests of `plan_action` cover them.
- Actions on several messages in one request (`ids`), and a record of who asked for which change.
- No limit on how many drafts there are, or on how much their files take together: a token
  that may write drafts can fill the disk, 25 MB a draft.
- A send that fails after Mail made the message leaves that message in Mail's Drafts
  (`docs/findings.md`); nothing tidies it away.
- **Sending by script wears Mail out** (`docs/findings.md`): each message made by script
  costs Mail one or two threads, and after 30 to 60 since Mail was opened it answers no script. Today a
  job then says so (`askFirst`). Open: count the messages made since Mail
  started (Mail's process id and start time tell a new Mail) and say in `/v1/health` how many
  are left; report it to Apple; and decide whether sending should stay with Mail's scripting
  at all, which is a decision about what applemaild may do.