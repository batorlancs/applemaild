#!/usr/bin/env python3
"""Verify a built folder against its expected.json.

    python3 tests/fixtures/check.py [--root tests/fixtures/out] [--fresh] [--all]

Reads the folder the way a stranger would: the index with sqlite3 (read-only), every
message file with Python's own email package, every saved attachment by its hash. It
shares no code with build.py, so a mistake in the builder's idea of the layout or of
MIME shows up here. Exit status 0 when everything agrees.

--fresh  also require what holds right after build.py or mutate.py: changes sit in the WAL
--all    check every filler message (default: all up to 20,000, else a sample of 5,000)
"""

import argparse
import email
import email.utils
import hashlib
import json
import os
import plistlib
import random
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import unicodedata
import urllib.parse
from email.header import decode_header, make_header
from html.parser import HTMLParser

UUID = re.compile(r'^[0-9A-F]{8}-(?:[0-9A-F]{4}-){3}[0-9A-F]{12}$')

COLUMNS = {
    'messages': 'ROWID message_id global_message_id remote_id sender subject_prefix subject summary date_sent date_received '
                'mailbox flags read flagged deleted size conversation_id display_date',
    'subjects': 'ROWID subject', 'addresses': 'ROWID address comment', 'recipients': 'message address type position',
    'summaries': 'ROWID summary', 'mailboxes': 'ROWID url total_count unread_count deleted_count source',
    'labels': 'message_id mailbox_id', 'attachments': 'message attachment_id name',
    'message_global_data': 'ROWID message_id message_id_header', 'conversations': 'conversation_id flags',
}

# what the default build has to cover; a case is a label in expected.json
REQUIRED_CASES = '''plain-ascii-7bit plain-utf8-8bit plain-utf8-qp plain-utf8-base64 plain-latin2-qp plain-latin2-8bit
plain-latin2-base64 plain-cp1250-qp plain-cp1250-8bit plain-cp1250-base64 raw8bit-headers-utf8 raw8bit-headers-latin2
raw8bit-headers-cp1250 html-only html-only-entities alternative attachment-in-file partial-nothing-cut partial-cut-on-disk
partial-cut-not-on-disk partial-cut-some-on-disk nested-dotted-parts forwarded-message-in-file forwarded-message-cut
filenames-in-file filenames-cut calendar-invitation-in-file calendar-invitation-cut thread-two-accounts thread-one-account
thread-gmail gmail-three-labels gmail-two-labels unread flagged deleted large-5mb empty-body broken-truncated-base64
missing-file no-subject no-message-id'''.split()


class Text(HTMLParser):
    BLOCK = {'p', 'div', 'br', 'li', 'tr', 'h1', 'h2', 'h3', 'table', 'ul', 'ol', 'td'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append('\n')

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_text(html):
    p = Text()
    p.feed(html)
    p.close()
    return ''.join(p.out)


def nfc(s):
    return unicodedata.normalize('NFC', s) if s is not None else None


def nfd(s):
    return unicodedata.normalize('NFD', s)


def strip_accents(s):
    return ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')


def digits(rowid):
    q = rowid // 1000
    return list(reversed(str(q))) if q else []


def leaves(msg, prefix='', inside=None):
    """(part number, part, number of the forwarded message it is inside)"""
    out = []
    if msg.get_content_maintype() == 'multipart' and msg.is_multipart():
        for i, p in enumerate(msg.get_payload(), 1):
            out += leaves(p, '%s.%d' % (prefix, i) if prefix else str(i), inside)
    elif msg.get_content_type() == 'message/rfc822' and isinstance(msg.get_payload(), list):
        num = prefix or '1'
        out.append((num, msg, inside))
        inner = msg.get_payload()[0]
        if inner.get_content_maintype() == 'multipart':
            out += leaves(inner, num, num)
        else:
            out.append((num + '.1', inner, num))
    else:
        out.append((prefix or '1', msg, inside))
    return out


def decoded(value):
    return str(make_header(decode_header(value)))


def raw_header(msg, name, charset):
    """A header that holds undeclared 8-bit bytes, read with the character set of the body."""
    value = next(v for k, v in msg.raw_items() if k.lower() == name.lower())
    return value.encode('ascii', 'surrogateescape').decode(charset)


def file_name(part):
    name = part.get_filename()
    return nfc(decoded(name)) if name is not None else None


def text_of(part):
    return part.get_payload(decode=True).decode(part.get_content_charset() or 'us-ascii')


def is_body(part, kind):
    return part.get_content_type() == kind and part.get_filename() is None and part.get_content_disposition() != 'attachment'


class Check:
    def __init__(self, root, fresh=False, every=False):
        self.root = root
        self.fresh = fresh
        self.every = every
        self.failures = []
        self.checked = {}
        with open(os.path.join(root, 'expected.json'), encoding='utf-8') as f:
            self.E = json.load(f)
        index = os.path.join(root, self.E['paths']['index'])
        self.db = sqlite3.connect('file:%s?mode=ro' % urllib.parse.quote(index), uri=True)

    def fail(self, where, what):
        self.failures.append('%s: %s' % (where, what))

    def eq(self, where, name, got, want):
        if got != want:
            self.fail(where, '%s is %r, expected %r' % (name, got, want))
            return False
        return True

    def count(self, name, n=1):
        self.checked[name] = self.checked.get(name, 0) + n

    def q(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    # -------------------------------------------------------------------------------------

    def structure(self):
        self.eq('index', 'journal mode', self.q('PRAGMA journal_mode')[0][0], 'wal')
        for table, cols in COLUMNS.items():
            have = {r[1] for r in self.q('PRAGMA table_info(%s)' % table)}
            if table != 'labels':
                have.add('ROWID')
            missing = set(cols.split()) - have
            if missing:
                self.fail('index', 'table %s lacks %s' % (table, sorted(missing)))
            self.count('tables')
        n_index = self.q("SELECT count(*) FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'")[0][0]
        self.eq('index', 'number of indexes, as the real index has on these tables', n_index, 49)
        wal = os.path.join(self.root, self.E['paths']['index'] + '-wal')
        in_wal = os.path.exists(wal) and os.path.getsize(wal) > 0
        self.wal_note = 'changes are in the WAL (%d bytes)' % os.path.getsize(wal) if in_wal else 'the WAL is empty: something checkpointed the index'
        if self.fresh:
            if not in_wal:
                self.fail('index', 'no WAL with content beside the index')
            elif os.path.getsize(os.path.join(self.root, self.E['paths']['index'])) < 300e6:
                # the main file alone must be out of date: copy it without its WAL and compare
                with tempfile.TemporaryDirectory() as tmp:
                    alone = os.path.join(tmp, 'index')
                    shutil.copyfile(os.path.join(self.root, self.E['paths']['index']), alone)
                    c = sqlite3.connect(alone)
                    try:
                        same = c.execute('SELECT count(*), coalesce(sum(flags),0), coalesce(sum(mailbox),0) FROM messages').fetchone() == \
                            self.q('SELECT count(*), coalesce(sum(flags),0), coalesce(sum(mailbox),0) FROM messages')[0]
                    except sqlite3.DatabaseError:
                        same = False
                    c.close()
                    if same:
                        self.fail('index', 'the main file alone already holds every change: nothing is only in the WAL')

    def accounts(self):
        path = os.path.join(self.root, self.E['paths']['accounts_db'])
        db = sqlite3.connect('file:%s?mode=ro' % urllib.parse.quote(path), uri=True)
        kinds = {'com.apple.account.Google': 'gmail', 'com.apple.account.Exchange': 'exchange', 'com.apple.account.OnMyDevice': 'local'}
        for a in self.E['accounts']:
            where = 'account ' + a['uuid']
            rows = db.execute('SELECT a.ZACCOUNTDESCRIPTION, a.ZUSERNAME, t.ZIDENTIFIER, a.ZPARENTACCOUNT FROM ZACCOUNT a '
                              'JOIN ZACCOUNTTYPE t ON t.Z_PK=a.ZACCOUNTTYPE WHERE a.ZIDENTIFIER=?', (a['uuid'],)).fetchall()
            if len(rows) != 1:
                self.fail(where, '%d rows in ZACCOUNT' % len(rows))
                continue
            desc, user, kind, parent = rows[0]
            if parent is not None:      # a Gmail account: Mail's folder is the IMAP child, the name is on the parent
                desc, user, kind = db.execute('SELECT a.ZACCOUNTDESCRIPTION, a.ZUSERNAME, t.ZIDENTIFIER FROM ZACCOUNT a JOIN ZACCOUNTTYPE t '
                                              'ON t.Z_PK=a.ZACCOUNTTYPE WHERE a.Z_PK=?', (parent,)).fetchone()
            self.eq(where, 'type', kinds.get(kind), a['type'])
            self.eq(where, 'name', desc, a['name'])
            self.eq(where, 'user', user, a['user'])
            if not os.path.isdir(os.path.join(self.root, a['dir'])):
                self.fail(where, 'no folder ' + a['dir'])
            self.count('accounts')
        db.close()

    def mailboxes(self):
        E = self.E
        self.box = {}
        scheme = {a['uuid']: a['scheme'] for a in E['accounts']}
        rows = {r[1]: r for r in self.q('SELECT ROWID, url, total_count, unread_count, deleted_count, source FROM mailboxes')}
        self.eq('index', 'number of mailboxes', len(rows), len(E['mailboxes']))
        by_path = {(m['account'], m['path']): m for m in E['mailboxes']}
        for m in E['mailboxes']:
            where = 'mailbox %s' % m['path']
            self.box[m['id']] = m
            u = urllib.parse.urlsplit(m['url'])
            self.eq(where, 'url scheme', u.scheme, scheme[m['account']])
            self.eq(where, 'url account', u.netloc, m['account'])
            self.eq(where, 'url path', nfc(urllib.parse.unquote(u.path[1:])), m['path'])
            row = rows.get(m['url'])
            if row is None:
                self.fail(where, 'no row with url ' + m['url'])
                continue
            self.eq(where, 'id', row[0], m['id'])
            self.eq(where, 'counts in the index', row[2:5], (m['total'], m['unread'], m['deleted']))
            src = by_path[(m['account'], m['source'])]['id'] if m['source'] else None
            self.eq(where, 'source', row[5], src)
            self.eq(where, 'label', m['label'], src is not None)
            if src is None:
                got = self.q('SELECT count(*), coalesce(sum(read=0 AND deleted=0),0), coalesce(sum(deleted),0) FROM messages WHERE mailbox=?', m['id'])[0]
            else:
                got = self.q('SELECT count(*), coalesce(sum(x.read=0 AND x.deleted=0),0), coalesce(sum(x.deleted),0) FROM labels l '
                             'JOIN messages x ON x.ROWID=l.message_id WHERE l.mailbox_id=?', m['id'])[0]
            self.eq(where, 'counts recounted', got, (m['total'], m['unread'], m['deleted']))
            want_dir = '/'.join([E['paths']['mail_root'], m['account']] + [nfd(s) + '.mbox' for s in m['path'].split('/')])
            self.eq(where, 'dir', m['dir'], want_dir)
            if not os.path.isfile(os.path.join(self.root, m['dir'], 'Info.plist')):
                self.fail(where, 'no Info.plist in ' + m['dir'])
            self.count('mailboxes')
        # the role of a Gmail folder is readable from .mboxCache.plist
        bits = {1024: 'all', 4096: 'drafts', 32768: 'sent', 16384: 'junk', 65536: 'trash'}
        for a in E['accounts']:
            if a['type'] != 'gmail':
                continue
            with open(os.path.join(self.root, a['dir'], '.mboxCache.plist'), 'rb') as f:
                cache = plistlib.load(f)

            def walk(nodes, prefix):
                for node in nodes.values():
                    path = prefix + nfc(node['MailboxPathComponent'])
                    m = by_path.get((a['uuid'], path))
                    if m is not None:
                        role = next((r for b, r in bits.items() if node['IMAPMailboxAttributes'] & b), None)
                        if role is None and path == 'INBOX':
                            role = 'inbox'
                        self.eq('mailbox ' + path, 'role from .mboxCache.plist', role, m['role'])
                        self.count('roles from the mailbox cache')
                    walk(node['IMAPMailboxChildren'], path + '/')
            walk(cache['mboxes'], '')

    def expected_messages(self):
        E = self.E
        core = E['messages']
        mine = {m['rowid'] for m in core}
        for m in core:
            yield m
        f = E.get('filler')
        self.filler_total = 0
        self.sampled = False
        if not f:
            return
        gone = set(f.get('removed', [])) | mine
        self.filler_total = f['count'] - len([r for r in gone if f['first_rowid'] <= r <= f['last_rowid']])
        keep = None
        if not self.every and f['count'] > 20000:
            rng = random.Random(1)
            keep = set(rng.sample(range(f['first_rowid'], f['last_rowid'] + 1), 5000))
            self.sampled = True
        with open(os.path.join(self.root, f['file']), encoding='utf-8') as fh:
            for line in fh:
                if keep is not None:
                    # the rowid is the first field of the line
                    rowid = int(line[10:line.index(',')])
                    if rowid not in keep:
                        continue
                m = json.loads(line)
                if m['rowid'] not in gone:
                    yield m

    def messages(self):
        E = self.E
        rows = {}
        for r in self.db.execute(
                'SELECT m.ROWID, m.mailbox, m.subject_prefix, s.subject, a.address, a.comment, m.date_sent, m.date_received, m.read, '
                'm.flagged, m.deleted, m.flags, m.conversation_id, g.message_id_header, m.size, su.summary, m.remote_id, m.display_date, '
                'm.global_message_id FROM messages m JOIN subjects s ON s.ROWID=m.subject LEFT JOIN addresses a ON a.ROWID=m.sender '
                'JOIN message_global_data g ON g.ROWID=m.global_message_id LEFT JOIN summaries su ON su.ROWID=m.summary'):
            rows[r[0]] = r
        recipients, labels, attachments = {}, {}, {}
        for msg, kind, addr, name in self.db.execute('SELECT r.message, r.type, a.address, a.comment FROM recipients r JOIN addresses a '
                                                     'ON a.ROWID=r.address ORDER BY r.message, r.position'):
            recipients.setdefault(msg, []).append((kind, addr, name))
        for msg, box in self.db.execute('SELECT message_id, mailbox_id FROM labels'):
            labels.setdefault(msg, set()).add(box)
        for msg, part, name in self.db.execute('SELECT message, attachment_id, name FROM attachments'):
            attachments.setdefault(msg, {})[part] = name
        self.rows = rows
        store = {}
        expected_files, expected_saved = set(E.get('orphan_files', [])), set()
        path_id = {(m['account'], m['path']): m['id'] for m in E['mailboxes']}
        seen = 0
        subjects, bodies = {}, {}
        for m in self.expected_messages():
            seen += 1
            rowid = m['rowid']
            where = 'message %d (%s)' % (rowid, m['case'])
            r = rows.get(rowid)
            if r is None:
                self.fail(where, 'no row in the index')
                continue
            box = self.box[m['mailbox_id']]
            self.eq(where, 'mailbox', (r[1], box['path'], box['account'], box['role']), (m['mailbox_id'], m['mailbox'], m['account'], m['role']))
            subject = (r[2] or '') + r[3]
            self.eq(where, 'subject', subject, m['subject'])
            self.eq(where, 'sender', {'name': r[5], 'address': r[4]} if r[4] is not None else None, m['from'])
            got = recipients.get(rowid, [])
            self.eq(where, 'to', [{'name': n, 'address': a} for k, a, n in got if k == 0], m['to'])
            self.eq(where, 'cc', [{'name': n, 'address': a} for k, a, n in got if k == 1], m['cc'])
            self.eq(where, 'dates', (r[6], r[7], r[17]), (m['date_sent'], m['date'], m['date']))
            self.eq(where, 'read, flagged, deleted', (r[8], r[9], r[10]), (int(m['read']), int(m['flagged']), int(m['deleted'])))
            flags = r[11]
            n_index = sum(1 for a in m['attachments'] if a['in_index'])
            self.eq(where, 'flag bits', (flags & 1, flags >> 1 & 1, flags >> 2 & 1, flags >> 4 & 1, flags >> 6 & 1, flags >> 8 & 1, flags >> 24 & 1,
                                         flags >> 34 & 1, flags >> 10 & 63),
                    (int(m['read']), int(m['deleted']), int(m['answered']), int(m['flagged']), int(m['draft']), int(m['forwarded']),
                     int(m['junk']), int(m['partial']), n_index or 63))
            self.eq(where, 'conversation', r[12], m['conversation'])
            self.eq(where, 'Message-ID in the index', r[13], m['message_id'])
            self.eq(where, 'summary', r[15], m['summary'])
            self.eq(where, 'size', r[14], m['size'])
            self.eq(where, 'labels', labels.get(rowid, set()), {path_id[(m['account'], p)] for p in m['labels']})
            self.eq(where, 'roles', m['roles'], [x for x in [box['role']] + [self.box[path_id[(m['account'], p)]]['role'] for p in m['labels']] if x])
            self.eq(where, 'attachments in the index', attachments.get(rowid, {}), {a['part']: a['disk_name'] for a in m['attachments'] if a['in_index']})
            subjects[rowid] = subject
            bodies[rowid] = ''
            # the file
            if m['file_missing']:
                self.eq(where, 'file', m['file'], None)
                self.count('messages without a file')
                self.count('messages')
                continue
            mdir = os.path.join(self.root, box['dir'])
            if box['dir'] not in store:
                store[box['dir']] = [d for d in os.listdir(mdir) if UUID.match(d)]
            if len(store[box['dir']]) != 1:
                self.fail(where, 'expected one uuid folder in %s, found %d' % (box['dir'], len(store[box['dir']])))
                continue
            data = '/'.join([box['dir'], store[box['dir']][0], 'Data'] + digits(rowid))
            want = '%s/Messages/%d%s.emlx' % (data, rowid, '.partial' if m['partial'] else '')
            self.eq(where, 'file', m['file'], want)
            other = '%s/Messages/%d%s.emlx' % (data, rowid, '' if m['partial'] else '.partial')
            if os.path.exists(os.path.join(self.root, other)):
                self.fail(where, 'both a partial and a whole file exist')
            expected_files.add(want)
            try:
                with open(os.path.join(self.root, want), 'rb') as f:
                    raw = f.read()
            except OSError as e:
                self.fail(where, 'cannot read the file: %s' % e)
                continue
            nl = raw.find(b'\n')
            if nl != 10 or not raw[:nl].rstrip(b' ').isdigit():
                self.fail(where, 'first line is not a byte count padded to 10 characters')
                continue
            n = int(raw[:nl])
            body, tail = raw[nl + 1:nl + 1 + n], raw[nl + 1 + n:]
            try:
                pl = plistlib.loads(tail)
            except Exception as e:
                self.fail(where, 'the plist after the message does not parse: %s' % e)
                continue
            self.eq(where, 'plist flags', pl.get('flags'), flags)
            self.eq(where, 'plist conversation-id', pl.get('conversation-id'), m['conversation'])
            self.eq(where, 'plist date-received', pl.get('date-received'), m['date'])
            self.eq(where, 'plist remote-id', pl.get('remote-id'), str(r[16]))
            if 'gmail-label-ids' in pl:
                self.eq(where, 'plist gmail-label-ids', set(pl['gmail-label-ids']), labels.get(rowid, set()))
            if r[14] < n:
                self.fail(where, 'size in the index is smaller than the file')
            if b'\r' in body and m['case'] != 'calendar-invitation-in-file' and not m['attachments']:
                self.fail(where, 'carriage return in a stored message')
            msg = email.message_from_bytes(body)
            if msg.defects and not m['broken']:
                self.fail(where, 'parser defects: %s' % msg.defects)
            self.eq(where, 'Message-ID header', msg['Message-ID'], m['message_id'])
            self.eq(where, 'In-Reply-To', msg['In-Reply-To'], m['in_reply_to'])
            self.eq(where, 'References', (msg['References'] or '').split(), m['references'])
            parts = leaves(msg)
            plain = next((p for num, p, inside in parts if inside is None and is_body(p, 'text/plain')), None)
            html = next((p for num, p, inside in parts if inside is None and is_body(p, 'text/html')), None)
            raw8 = m['case'].startswith('raw8bit-headers')
            if raw8:
                charset = plain.get_content_charset()
                self.eq(where, 'Subject header read as ' + charset, raw_header(msg, 'Subject', charset), m['subject'])
                name, addr = email.utils.parseaddr(raw_header(msg, 'From', charset))
                self.eq(where, 'From header read as ' + charset, {'name': name, 'address': addr}, m['from'])
            else:
                self.eq(where, 'Subject header', decoded(msg['Subject']) if msg['Subject'] is not None else '', m['subject'])
                for header, key in (('From', 'from'), ('To', 'to'), ('Cc', 'cc')):
                    got = [{'name': decoded(nm), 'address': ad} for nm, ad in email.utils.getaddresses(msg.get_all(header, []))]
                    want_list = ([m['from']] if m['from'] else []) if key == 'from' else m[key]
                    self.eq(where, header + ' header', got, want_list)
            self.eq(where, 'Date header', int(email.utils.parsedate_to_datetime(msg['Date']).timestamp()), m['date_sent'])
            # the body
            if m['body_text'] is None:
                self.eq(where, 'has a text/plain body', plain is not None, False)
            elif plain is None:
                self.fail(where, 'no text/plain body')
            else:
                self.eq(where, 'body text', text_of(plain), m['body_text'])
                bodies[rowid] = m['body_text']
            self.eq(where, 'has html', html is not None, m['has_html'])
            if html is not None:
                text = html_text(text_of(html))
                for w in m['html_words']:
                    if w not in text:
                        self.fail(where, 'word %r is not in the text of the HTML' % w)
                for w in m['html_absent']:
                    if w in text:
                        self.fail(where, 'word %r is in the text of the HTML and must not be' % w)
                if plain is None:
                    bodies[rowid] = text
            # the attachments
            by_num = {num: (p, inside) for num, p, inside in parts}
            listed = {a['part'] for a in m['attachments']}
            unlisted = {num for num, p, inside in parts if p is not plain and p is not html and num not in listed
                        and not (inside is not None and p.get_content_maintype() == 'text' and p.get_filename() is None)}
            if unlisted:
                self.fail(where, 'parts %s are attachments and are not in expected.json' % sorted(unlisted))
            for a in m['attachments']:
                aw = '%s part %s' % (where, a['part'])
                if a['part'] not in by_num:
                    self.fail(aw, 'no such part in the file')
                    continue
                part, inside = by_num[a['part']]
                self.eq(aw, 'type', part.get_content_type(), a['mime'])
                self.eq(aw, 'file name', file_name(part), a['name'])
                self.eq(aw, 'inside', inside, a['inside'])
                self.eq(aw, 'content id', part['Content-Id'], '<%s>' % a['content_id'] if a['content_id'] else None)
                self.eq(aw, 'cut xor in file xor truncated', int(a['cut']) + int(a['in_file']) + int(a['truncated']), 1)
                content = None
                if a['cut']:
                    if part['X-Apple-Content-Length'] is None:
                        self.fail(aw, 'cut out and no X-Apple-Content-Length')
                    body_left = part.get_payload()
                    if isinstance(body_left, list):         # an empty message/rfc822 parses as one empty message
                        body_left = '' if len(body_left) == 1 and not body_left[0].keys() and not body_left[0].get_payload() else body_left
                    if body_left != '':
                        self.fail(aw, 'cut out and still has a body')
                    if not m['partial']:
                        self.fail(aw, 'cut out of a file that is not partial')
                elif a['in_file']:
                    if part['X-Apple-Content-Length'] is not None:
                        self.fail(aw, 'in the file and has X-Apple-Content-Length')
                    if a['mime'] == 'message/rfc822':
                        content = part.get_payload(0).as_bytes()
                    else:
                        content = part.get_payload(decode=True)
                    self.eq(aw, 'size in the file', len(content), a['size'])
                    self.eq(aw, 'sha256 in the file', hashlib.sha256(content).hexdigest(), a['sha256'])
                    self.count('attachments read from the file')
                if a['on_disk']:
                    saved = '%s/Attachments/%d/%s/%s' % (data, rowid, a['part'], nfd(a['disk_name']))
                    self.eq(aw, 'path', a['path'], saved)
                    expected_saved.add(saved)
                    full = os.path.join(self.root, saved)
                    if not os.path.isfile(full):
                        self.fail(aw, 'not saved at ' + saved)
                    else:
                        on_disk = os.listdir(os.path.dirname(full))
                        self.eq(aw, 'name on disk (NFD)', on_disk, [nfd(a['disk_name'])])
                        with open(full, 'rb') as f:
                            content = f.read()
                        self.eq(aw, 'size on disk', len(content), a['size'])
                        self.eq(aw, 'sha256 on disk', hashlib.sha256(content).hexdigest(), a['sha256'])
                        self.count('attachments read from the Attachments folder')
                else:
                    self.eq(aw, 'path', a['path'], None)
                    if os.path.exists(os.path.join(self.root, '%s/Attachments/%d/%s' % (data, rowid, a['part']))):
                        self.fail(aw, 'a folder exists for a part that is not on disk')
                    if a['cut']:
                        self.count('attachments cut out and not on disk')
                if a['cut'] and content is not None:
                    cte = (part['Content-Transfer-Encoding'] or '7bit').lower()
                    want_len = len(email.base64mime.body_encode(content, 76, '\n')) if cte == 'base64' else len(content)
                    self.eq(aw, 'X-Apple-Content-Length', int(part['X-Apple-Content-Length']), want_len)
                self.count('attachments')
            self.count('messages')
            self.count('partial files' if m['partial'] else 'whole files')
        self.eq('index', 'number of messages', len(rows), len(E['messages']) + self.filler_total)
        if not self.sampled:
            self.eq('expected.json', 'messages listed', seen, len(rows))
            # nothing on disk that expected.json does not know
            top = os.path.join(self.root, E['paths']['mail_root'])
            for dp, dns, fns in os.walk(top):
                rel = os.path.relpath(dp, self.root).replace(os.sep, '/')
                if rel.endswith('/Messages'):
                    for f in fns:
                        if rel + '/' + f not in expected_files:
                            self.fail('disk', 'unexpected message file %s/%s' % (rel, f))
                elif '/Attachments/' in rel:
                    for f in fns:
                        if rel + '/' + f not in expected_saved:
                            self.fail('disk', 'unexpected saved attachment %s/%s' % (rel, f))
        for f in E.get('orphan_files', []):
            if not os.path.isfile(os.path.join(self.root, f)):
                self.fail('disk', 'orphan file %s is missing' % f)
            if int(re.search(r'/(\d+)\.emlx$', f).group(1)) in rows:
                self.fail('disk', 'orphan file %s has a row in the index' % f)
        self.subjects, self.bodies = subjects, bodies

    def groups(self):
        for mid, rowids in self.E['duplicates'].items():
            got = {self.rows[r][18] for r in rowids if r in self.rows}
            if len(got) != 1:
                self.fail('duplicate ' + mid, 'rows %s do not share one row of message_global_data' % rowids)
            self.count('Message-IDs with several rows')
        for t in self.E['threads']:
            got = {self.rows[r][12] for r in t['rowids'] if r in self.rows}
            self.eq('thread %d' % t['conversation'], 'conversation ids of its rows', got, {t['conversation']})
            self.count('threads')

    def search(self):
        """Recompute every probe from the index's subjects and the bodies read from the files."""
        have = set(self.subjects)
        sub_l = {r: s.lower() for r, s in self.subjects.items()}
        body_l = {r: s.lower() for r, s in self.bodies.items()}
        sub_f = {r: strip_accents(s) for r, s in sub_l.items()}
        body_f = {r: strip_accents(s) for r, s in body_l.items()}
        for p in self.E['search']['probes']:
            w = p['word'].lower()
            wf = strip_accents(w)
            for name, texts, key in (('subject', sub_l, w), ('body', body_l, w), ('subject_folded', sub_f, wf), ('body_folded', body_f, wf)):
                got = sorted(r for r, t in texts.items() if key in t)
                want = [r for r in p[name] if r in have] if self.sampled else p[name]
                if got != want:
                    extra, lack = sorted(set(got) - set(want))[:5], sorted(set(want) - set(got))[:5]
                    self.fail('search %r' % p['word'], '%s: found %d, expected %d (not expected: %s, not found: %s)'
                              % (name, len(got), len(want), extra, lack))
                self.count('search lists')

    def cases(self):
        if self.E['mutations']:
            return          # mutate.py may have removed a case
        for c in REQUIRED_CASES:
            if not self.E['cases'].get(c):
                self.fail('coverage', 'no message of case %s' % c)
        self.count('cases', len(self.E['cases']))

    def run(self):
        for step in (self.structure, self.accounts, self.mailboxes, self.messages, self.groups, self.search, self.cases):
            step()
        return self.failures


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', default=os.path.join(here, 'out'))
    ap.add_argument('--fresh', action='store_true')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--quiet', action='store_true')
    args = ap.parse_args()
    t = time.time()
    c = Check(os.path.abspath(args.root), args.fresh, args.all)
    failures = c.run()
    if not args.quiet:
        for k, v in c.checked.items():
            print('%8d %s' % (v, k))
        print('         ' + c.wal_note)
        if c.sampled:
            print('         filler messages were sampled; --all checks every one')
    for f in failures[:60]:
        print('FAIL ' + f)
    if len(failures) > 60:
        print('... and %d more' % (len(failures) - 60))
    print('%s in %.1f s: %s' % ('ok' if not failures else '%d failures' % len(failures), time.time() - t, args.root))
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
