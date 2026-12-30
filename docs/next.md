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
