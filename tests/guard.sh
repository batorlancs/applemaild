#!/bin/sh
# The read-only check. This phase of applemaild may not change mail in any way, so:
#   1. Everything said to Mail.app is in one file, server/mailapp.blood, and holds none of the
#      words that change mail.
#   2. Mail's own files are only ever opened for reading.
# Exit 1 with the offending lines when a rule is broken.
cd "$(dirname "$0")/.." || exit 1
bad=0
sources=$(find server lib -name '*.blood' ! -name '*_tests.blood')

# 1a. AppleScript and osascript only in mailapp.blood.
hits=$(grep -n -i -E 'osascript|tell application|open -g' $sources | grep -v '^server/mailapp.blood:')
if [ -n "$hits" ]; then echo "guard: Mail is spoken to outside server/mailapp.blood:"; echo "$hits"; bad=1; fi

# 1b. No verb that changes mail, anywhere a script could be built.
if [ -f server/mailapp.blood ]; then
    hits=$(grep -n -i -E '\b(send|delete|move|duplicate|reply|forward|redirect|bounce)\b|outgoing message|make new|set (read|flagged|junk|deleted|mailbox|flag|background|subject|content|sender)|empty trash|erase|synchronize' server/mailapp.blood | grep -v '^\s*[0-9]*:\s*//')
    if [ -n "$hits" ]; then echo "guard: a word that changes mail is in server/mailapp.blood:"; echo "$hits"; bad=1; fi
fi

# 2. Writable SQLite connections only in the code that owns applemaild's own store.
hits=$(grep -n 'open_write' $sources | grep -v -E '^lib/sqlite3/|^server/store.blood:')
if [ -n "$hits" ]; then echo "guard: a database is opened for writing outside server/store.blood:"; echo "$hits"; bad=1; fi
hits=$(grep -n -E 'open_write\(.*(index|accounts|Envelope|mail_root)' $sources)
if [ -n "$hits" ]; then echo "guard: one of Mail's databases is opened for writing:"; echo "$hits"; bad=1; fi

# 3. No file of Mail's is written, renamed or removed: those calls only with the store's paths.
hits=$(grep -n -E 'Fs\.(write|rename|remove|remove_tree|truncate|write_at|write_all)\b' $sources | grep -v -E '^server/datadir.blood:|^server/mailapp.blood:')
if [ -n "$hits" ]; then echo "guard: a file is changed outside server/datadir.blood and server/mailapp.blood:"; echo "$hits"; bad=1; fi

# 4. Only GET and HEAD routes, except the two that change nothing in mail.
hits=$(grep -n -E 'b\.add\(\.(Post|Put|Patch|Delete)' $sources | grep -v -E '"/v1/refresh"|"/mcp"')
if [ -n "$hits" ]; then echo "guard: a route that is not read-only:"; echo "$hits"; bad=1; fi

# 5. The network is Google's three addresses, with the permission that can read no text and change
#    nothing. Only two requests are not a GET: the key for that permission, and giving it back.
hits=$(grep -n -o -E 'https://[a-z0-9][a-z0-9.-]*[a-z0-9./_-]*' $sources | grep -v -E ':https://(accounts\.google\.com/o/oauth2/v2/auth|oauth2\.googleapis\.com|gmail\.googleapis\.com|www\.googleapis\.com/auth/gmail\.metadata|myaccount\.google\.com/connections|console\.cloud\.google\.com/apis/library/gmail\.googleapis\.com)$')
if [ -n "$hits" ]; then echo "guard: an address or a Google permission that is not agreed:"; echo "$hits"; bad=1; fi
hits=$(grep -n -E 'ClientRequest\.(post|put|patch|delete|new)\b' $sources | grep -v -F 'ClientRequest.post("${at.token}${path}")')
if [ -n "$hits" ]; then echo "guard: a request that could change something at Google:"; echo "$hits"; bad=1; fi

[ $bad -eq 0 ] && echo "guard: ok (read-only)"
exit $bad
