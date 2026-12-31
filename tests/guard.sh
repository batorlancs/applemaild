#!/bin/sh
# The safety check. The default server is read-only; the few routes that can change mail are
# named here one by one, and what can change mail lives in one marked block of one file.
#   1. Everything said to Mail.app is in server/mailapp.blood. Outside the `@writes` block it
#      holds none of the words that change mail; inside it never deletes mail (the two things
#      taken away are the recipients Mail itself put on a message it has not sent yet, and the
#      one signature the send script made itself to carry the text of that mail); and
#      only the write worker (server/writes.blood) uses what is inside.
#   2. Mail's own files are only ever opened for reading.
#   3. Only GET and HEAD routes, except refresh, MCP and the named write routes.
# Exit 1 with the offending lines when a rule is broken.
cd "$(dirname "$0")/.." || exit 1
bad=0
sources=$(find server lib -name '*.blood' ! -name '*_tests.blood')

# 1a. AppleScript and osascript only in mailapp.blood.
hits=$(grep -n -i -E 'osascript|tell application|open -g' $sources | grep -v '^server/mailapp.blood:')
if [ -n "$hits" ]; then echo "guard: Mail is spoken to outside server/mailapp.blood:"; echo "$hits"; bad=1; fi

# 1b. No verb that changes mail, except in the marked `@writes` block of mailapp.blood.
if [ -f server/mailapp.blood ]; then
    hits=$(awk '/@writes-begin/{skip=1;next} /@writes-end/{skip=0;next} !skip && $0 !~ /^[ \t]*\/\// {print NR ":" $0}' server/mailapp.blood | grep -i -E '\b(send|delete|move|duplicate|reply|forward|redirect|bounce)\b|outgoing message|make new|set (read|flagged|junk|deleted|mailbox|flag|background|subject|content|sender)|empty trash|erase|synchronize')
    if [ -n "$hits" ]; then echo "guard: a word that changes mail is outside the @writes block of server/mailapp.blood:"; echo "$hits"; bad=1; fi
fi

# 1c. Nothing in the `@writes` block may permanently delete a message.
if [ -f server/mailapp.blood ]; then
    hits=$(awk '/@writes-begin/{skip=1;next} /@writes-end/{skip=0;next} skip && $0 !~ /^[ \t]*\/\// {print NR ":" $0}' server/mailapp.blood | grep -i -E '\bdelete\b|empty trash|erase' | grep -v -E '^[0-9]+:(delete every (to|cc|bcc) recipient of outMsg|tell application "Mail" to delete \(every signature whose name is my textName\(\)\))$')
    if [ -n "$hits" ]; then echo "guard: a permanent delete is in server/mailapp.blood's @writes block:"; echo "$hits"; bad=1; fi
    # The recipients above may only be taken off `outMsg`, and that is never mail: only a
    # message Mail has just made and not sent.
    hits=$(grep -n -E 'set outMsg to|to outMsg[ \t]*$' server/mailapp.blood | grep -v -E '^[0-9]+:set outMsg to (make new outgoing message with properties \{[^}]*\}|reply orig opening window false|forward orig opening window false)$')
    if [ -n "$hits" ]; then echo "guard: outMsg in server/mailapp.blood is something other than a message Mail has not sent yet:"; echo "$hits"; bad=1; fi
    # The signature above is found by one fixed name that says whose it is, and no draft's text
    # may go out as `content`: Mail sends that as a quotation.
    if [ "$(grep -c -E '^return "applemaild: [a-z ]+"$' server/mailapp.blood)" != 1 ]; then echo "guard: textName in server/mailapp.blood is not one fixed name of applemaild's own"; bad=1; fi
    hits=$(grep -n -E 'content *: *bodyText|set content of outMsg to bodyText' server/mailapp.blood | grep -v -E '^[0-9]+:set theSig to make new signature with properties \{name:my textName\(\), content:bodyText\}$')
    if [ -n "$hits" ]; then echo "guard: the text of a mail is given as content in server/mailapp.blood (it would go out quoted):"; echo "$hits"; bad=1; fi
fi

# 1d. What is in the `@writes` block is used by the write worker and by nothing else.
hits=$(grep -n -E '\b(CHANGE_MAIL|SEND_MAIL|run_mail_script)\b' $sources | grep -v -E '^server/(mailapp|writes)\.blood:')
if [ -n "$hits" ]; then echo "guard: a script that changes mail is used outside server/writes.blood:"; echo "$hits"; bad=1; fi

# 2. Writable SQLite connections only in the code that owns applemaild's own store.
hits=$(grep -n 'open_write' $sources | grep -v -E '^lib/sqlite3/|^server/store.blood:')
if [ -n "$hits" ]; then echo "guard: a database is opened for writing outside server/store.blood:"; echo "$hits"; bad=1; fi
hits=$(grep -n -E 'open_write\(.*(index|accounts|Envelope|mail_root)' $sources)
if [ -n "$hits" ]; then echo "guard: one of Mail's databases is opened for writing:"; echo "$hits"; bad=1; fi

# 3. No file of Mail's is written, renamed or removed: those calls only with the store's paths.
hits=$(grep -n -E 'Fs\.(write|rename|remove|remove_tree|truncate|write_at|write_all)\b' $sources | grep -v -E '^server/datadir.blood:|^server/mailapp.blood:')
if [ -n "$hits" ]; then echo "guard: a file is changed outside server/datadir.blood and server/mailapp.blood:"; echo "$hits"; bad=1; fi

# 4. Only GET and HEAD routes, except the two that change nothing in mail.
hits=$(grep -n -E 'b\.add[a-z_]*\(\.(Post|Put|Patch|Delete)' $sources | grep -v -E '"/v1/refresh"|"/mcp"|"/v1/actions"|"/v1/drafts"|"/v1/drafts/\{id\}"|"/v1/drafts/\{id\}/send"|"/v1/drafts/\{id\}/files"|"/v1/drafts/\{id\}/files/\{file\}"')
if [ -n "$hits" ]; then echo "guard: a route that is not read-only:"; echo "$hits"; bad=1; fi

# 5. The network is Google's three addresses, with the permission that can read no text and change
#    nothing. Only two requests are not a GET: the key for that permission, and giving it back.
hits=$(grep -n -o -E 'https://[a-z0-9][a-z0-9.-]*[a-z0-9./_-]*' $sources | grep -v -E ':https://(accounts\.google\.com/o/oauth2/v2/auth|oauth2\.googleapis\.com|gmail\.googleapis\.com|www\.googleapis\.com/auth/gmail\.metadata|myaccount\.google\.com/connections|console\.cloud\.google\.com/apis/library/gmail\.googleapis\.com)$')
if [ -n "$hits" ]; then echo "guard: an address or a Google permission that is not agreed:"; echo "$hits"; bad=1; fi
hits=$(grep -n -E 'ClientRequest\.(post|put|patch|delete|new)\b' $sources | grep -v -F 'ClientRequest.post("${at.token}${path}")')
if [ -n "$hits" ]; then echo "guard: a request that could change something at Google:"; echo "$hits"; bad=1; fi

[ $bad -eq 0 ] && echo "guard: ok"
exit $bad
