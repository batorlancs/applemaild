#!/usr/bin/env python3
"""Build an invented Apple Mail folder with the layout of the real one.

    python3 tests/fixtures/build.py --out tests/fixtures/out [--scale N] [--seed S]

Writes V10/ (index and message files), Accounts4.sqlite, expected.json and, with
--scale, filler.jsonl. The same seed gives the same messages. Every name, address and
text is invented. See README.md in this folder.
"""

import argparse
import base64
import datetime
import hashlib
import json
import os
import plistlib
import quopri
import random
import re
import shutil
import sqlite3
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storelib as S  # noqa: E402

T0 = 1798000000             # 23 December 2026: the newest invented message is a little older
CORE_TOTAL = 300            # messages of the default build
FILLER_FIRST_ROWID = 200000
WAL_TAIL = 3                # this many messages exist only in "Envelope Index-wal"

# ---------------------------------------------------------------------------------------
# Words. A probe is a word the tests search for: its answers are computed over every
# message at the end, so a probe may appear anywhere in a subject or a body.

EN = ('meeting report update project schedule budget invoice delivery contract review draft notes summary '
      'agenda proposal feedback deadline release version client partner office travel ticket hotel booking '
      'payment receipt order shipment warehouse garden kitchen window bridge river mountain forest winter '
      'summer morning evening coffee bread apple orange train station airport library museum concert '
      'festival weather bicycle camera battery charger cable printer paper folder archive backup server '
      'network router password account profile setting option feature test build deploy plan team member '
      'manager director customer support request answer question tomorrow yesterday monday friday weekend').split()
HU = ('szerződés határidő értekezlet jelentés tervezet ajánlat megrendelés szállítás fizetés ügyfél kérdés '
      'válasz holnap tegnap hétfő péntek reggel délután kávé kenyér alma körte vonat állomás repülőtér '
      'könyvtár múzeum időjárás kerékpár fényképezőgép nyomtató jelszó beállítás csapat vezető kérés '
      'gyümölcs ősz tél nyár tavasz őszibarack űrlap főnök hűtő üzenet levél munka terv').split()

PROBES = ['lighthouse', 'ighthous', 'quasar', 'zebrafish', 'árvíztűrő', 'arvizturo', 'tükörfúrógép', 'számla',
          'heliotrope', 'quarterly budget review', 'zzhiddenstyle', 'nosuchwordanywhere']
# probability of each probe in an ordinary core message: (subject, body)
CORE_PROBES = {'lighthouse': (.05, .15), 'quasar': (.03, .05), 'zebrafish': (0, .02), 'árvíztűrő': (.03, .08),
               'tükörfúrógép': (0, .04), 'számla': (.05, .10)}
FILLER_PROBES = {'lighthouse': (.02, .10), 'quasar': (.002, .01), 'zebrafish': (0, .0005), 'árvíztűrő': (.001, .01),
                 'számla': (.005, .02), 'quarterly budget review': (0, .001)}
HIDDEN = ['zzhiddenstyle', 'zzhiddenscript', 'zzhiddencomment']     # only ever inside HTML markup

FIRST = 'Anna Bence Csilla Dániel Emese Ferenc Gizella Hunor Ilona János Katalin László Nándor Orsolya Péter Réka Sándor Tímea Zoltán'.split()
LAST = 'Minta Próba Teszt Példa Kitalált Álnév Senki Akárki Bárki Valaki'.split()
EN_PEOPLE = ['Alex Sample', 'Robin Placeholder', 'Casey Example', 'Jordan Fixture', 'Taylor Mock', 'Morgan Dummy',
             'Riley Specimen', 'Stand-In, Sam (Sales)']
DOMAINS = ['example.com', 'example.org', 'example.net', 'posta.example', 'corp.example', 'hirek.example']

# IMAPMailboxAttributes in .mboxCache.plist, as measured: 64 plain, +1024 \All, +4096 \Drafts,
# +32768 \Sent, +16384 \Junk, +65536 \Trash, +131072 \Important, 8192+512 \Flagged, 34 no-select.
A_PLAIN, A_ALL, A_DRAFTS, A_SENT, A_JUNK, A_TRASH, A_IMPORTANT, A_STARRED, A_NOSELECT = 64, 1088, 4160, 32832, 16448, 65600, 131136, 8768, 34

ACCOUNTS = [
    dict(key='local', type='local', scheme='local', name='On My Mac', user=None, owner=None, mailboxes=[
        ('Outbox', None, 'store', 256), ('Deleted Messages', 'trash', 'store', 256)]),
    dict(key='e1', type='exchange', scheme='ews', name='Minta Kft. Exchange', user='marta.minta@corp.example',
         owner=('Minta Márta', 'marta.minta@corp.example'), mailboxes=[
        ('Archive', 'archive', 'store', 0), ('Conversation History', None, 'store', 0),
        ('Deleted Items', 'trash', 'store', 0), ('Drafts', 'drafts', 'store', 0), ('Inbox', 'inbox', 'store', 0),
        ('Inbox/Számlák 2026', None, 'store', 0), ('Junk Email', 'junk', 'store', 0), ('Notes', None, 'store', 512),
        ('Outbox', None, 'store', 0), ('Sent Items', 'sent', 'store', 0)]),
    dict(key='e2', type='exchange', scheme='ews', name='Sample Ltd Exchange', user='sam.sample@work.example',
         owner=('Sam Sample', 'sam.sample@work.example'), mailboxes=[
        ('Archive', 'archive', 'store', 0), ('Deleted Items', 'trash', 'store', 0), ('Drafts', 'drafts', 'store', 0),
        ('Inbox', 'inbox', 'store', 0), ('Junk Email', 'junk', 'store', 0), ('Outbox', None, 'store', 0),
        ('Sent Items', 'sent', 'store', 0)]),
    dict(key='g1', type='gmail', scheme='imap', name='Próba Gmail', user='bela.proba@example.com',
         owner=('Próba Béla', 'bela.proba@example.com'), mailboxes=[
        ('[Gmail]/Összes levél', 'all', 'store', A_ALL), ('INBOX', 'inbox', 'label', A_PLAIN),
        ('[Gmail]/Csillagozott', None, 'label', A_STARRED), ('[Gmail]/Elküldött levelek', 'sent', 'label', A_SENT),
        ('[Gmail]/Fontos', None, 'label', A_IMPORTANT), ('[Gmail]/Piszkozatok', 'drafts', 'store', A_DRAFTS),
        ('[Gmail]/Kuka', 'trash', 'store', A_TRASH), ('[Gmail]/Spam', 'junk', 'store', A_JUNK),
        ('Számlák', None, 'label', A_PLAIN), ('Munka', None, 'label', A_PLAIN), ('Munka/Projektek', None, 'label', A_PLAIN)]),
    dict(key='g2', type='gmail', scheme='imap', name='Tester Gmail', user='tessa.tester@example.org',
         owner=('Tessa Tester', 'tessa.tester@example.org'), mailboxes=[
        ('INBOX', 'inbox', 'label', A_PLAIN), ('[Gmail]/All Mail', 'all', 'store', A_ALL),
        ('Receipts', None, 'label', A_PLAIN), ('[Gmail]/Important', None, 'label', A_IMPORTANT),
        ('[Gmail]/Sent Mail', 'sent', 'label', A_SENT), ('[Gmail]/Starred', None, 'label', A_STARRED),
        ('[Gmail]/Drafts', 'drafts', 'store', A_DRAFTS), ('[Gmail]/Trash', 'trash', 'store', A_TRASH),
        ('[Gmail]/Spam', 'junk', 'store', A_JUNK)]),
]

KEYS = ['rowid', 'case', 'account', 'mailbox', 'mailbox_id', 'role', 'labels', 'roles', 'message_id', 'in_reply_to',
        'references', 'subject', 'from', 'to', 'cc', 'date', 'date_sent', 'read', 'flagged', 'deleted', 'answered',
        'forwarded', 'draft', 'junk', 'conversation', 'partial', 'file', 'file_missing', 'broken', 'body_text',
        'has_html', 'html_words', 'html_absent', 'calendar', 'attachments', 'summary', 'size']


def public(rec):
    return {k: rec[k] for k in KEYS}


# ---------------------------------------------------------------------------------------
# Small encoders


def ew_b(text, charset='utf-8'):
    """RFC 2047 encoded words (base64), split between characters, folded when long."""
    words, cur = [], ''
    for ch in text:
        if cur and len(base64.b64encode((cur + ch).encode(charset))) + len(charset) + 7 > 75:
            words.append(cur)
            cur = ch
        else:
            cur += ch
    words.append(cur)
    return '\n '.join('=?%s?B?%s?=' % (charset, base64.b64encode(w.encode(charset)).decode()) for w in words)


def ew_q(text, charset='utf-8'):
    """RFC 2047 encoded words (Q), split between characters, folded when long."""
    words, cur = [], ''
    for ch in text:
        if ch == ' ':
            e = '_'
        elif ch.isascii() and (ch.isalnum() or ch in '!*+-/'):
            e = ch
        else:
            e = ''.join('=%02X' % b for b in ch.encode(charset))
        if cur and len(cur) + len(e) + len(charset) + 7 > 75:
            words.append(cur)
            cur = e
        else:
            cur += e
    words.append(cur)
    return '\n '.join('=?%s?Q?%s?=' % (charset, w) for w in words)


def subject_header(subject, charset='utf-8', style='b'):
    if subject.isascii():
        return subject.encode()
    prefix, rest = S.split_subject(subject)
    enc = ew_b(rest, charset) if style == 'b' else ew_q(rest, charset)
    return ((prefix or '') + enc).encode()


def address_header(person, charset='utf-8', style='b'):
    name, addr = person
    if not name:
        return addr
    if name.isascii():
        if re.search(r'[^A-Za-z0-9 \-]', name):
            return '"%s" <%s>' % (name.replace('"', '\\"'), addr)
        return '%s <%s>' % (name, addr)
    return '%s <%s>' % (ew_b(name, charset) if style == 'b' else ew_q(name, charset), addr)


def address_list_header(people):
    return ',\n '.join(address_header(p) for p in people).encode()


def b64(data):
    return base64.encodebytes(data)       # 76 columns, every line ends with a line feed


def transfer(data, cte):
    if cte == 'base64':
        return b64(data)
    if cte == 'quoted-printable':
        return quopri.encodestring(data)
    return data


def imap_utf7(name):
    out, buf = [], ''

    def flush():
        nonlocal buf
        if buf:
            out.append('&' + base64.b64encode(buf.encode('utf-16-be')).decode().rstrip('=').replace('/', ',') + '-')
            buf = ''
    for ch in name:
        if 0x20 <= ord(ch) <= 0x7e:
            flush()
            out.append('&-' if ch == '&' else ch)
        else:
            buf += ch
    flush()
    return ''.join(out)


def date_header(ts, tz_hours=0):
    d = datetime.datetime.fromtimestamp(ts, datetime.timezone(datetime.timedelta(hours=tz_hours)))
    return d.strftime('%a, %d %b %Y %H:%M:%S ') + ('%+03d00' % tz_hours)


def esc(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


# ---------------------------------------------------------------------------------------
# MIME parts. A node is a dict: h (headers), and one of body / children / inner.


def H(name, value):
    return (name.encode(), value if isinstance(value, bytes) else value.encode('ascii'))


def text_plain(text, charset='utf-8', cte=None):
    data = text.encode(charset)
    if cte is None:
        cte = '7bit' if data.isascii() else '8bit'
    return dict(h=[H('Content-Type', 'text/plain; charset=%s' % charset), H('Content-Transfer-Encoding', cte)],
                body=transfer(data, cte), plain=text)


def text_html(html, visible, words, absent=(), charset='utf-8', cte='quoted-printable'):
    data = html.encode(charset)
    return dict(h=[H('Content-Type', 'text/html; charset=%s' % charset), H('Content-Transfer-Encoding', cte)],
                body=transfer(data, cte), html=dict(visible=visible, words=list(words), absent=list(absent)))


def multipart(subtype, children, boundary, preamble=False):
    return dict(h=[H('Content-Type', 'multipart/%s;\n\tboundary="%s"' % (subtype, boundary))], children=children,
                boundary=boundary, preamble=b'This is a multi-part message in MIME format.\n\n' if preamble else b'')


DEFAULT_EXT = {'image/png': '.png', 'image/jpeg': '.jpeg', 'image/gif': '.gif', 'text/calendar': '.ics',
               'message/rfc822': '.eml'}


def disk_name_for(name, ctype, inline):
    """The name Mail gives the file it saves: the header's name; 'Mail Attachment' with an
    extension from the type when the part has no name; and an extension is added to an
    inline image whose name has none."""
    if not name:
        return 'Mail Attachment' + DEFAULT_EXT.get(ctype, '')
    if inline and ctype.startswith('image/') and '.' not in name:
        return name + DEFAULT_EXT.get(ctype, '')
    return name.replace('/', '_').replace(':', '_')


def name_params(name, style):
    """-> (parameter text for Content-Type, parameter text for Content-Disposition)."""
    if name is None or style == 'none':
        return '', ''
    if style == 'plain':
        return '; name="%s"' % name, '; filename="%s"' % name
    if style == 'name-only':
        return '; name="%s"' % name, None
    if style == 'encoded-word':
        e = ew_b(name).replace('\n ', ' ')
        return ';\n\tname="%s"' % e, ';\n\tfilename="%s"' % e
    if style == 'rfc2231':
        return '', ";\n\tfilename*=UTF-8''" + _pct(name.encode('utf-8'))
    if style == 'rfc2231-latin2':
        return '', ";\n\tfilename*=iso-8859-2''" + _pct(name.encode('iso-8859-2'))
    if style == 'rfc2231-continued':
        enc = _pct(name.encode('utf-8'))
        chunks, cur = [], ''
        for tok in re.findall(r'%[0-9A-F]{2}|.', enc):
            if len(cur) + len(tok) > 40:
                chunks.append(cur)
                cur = tok
            else:
                cur += tok
        chunks.append(cur)
        out = ''
        for i, c in enumerate(chunks):
            out += ';\n\tfilename*%d*=%s%s' % (i, "UTF-8''" if i == 0 else '', c)
        return '', out
    raise ValueError(style)


def _pct(data):
    return ''.join(chr(b) if b < 128 and (chr(b).isalnum() or chr(b) in '.-_') else '%%%02X' % b for b in data)


def attachment(data, ctype, name=None, style='plain', disposition='attachment', cid=None, cut=False, on_disk=None,
               cte='base64', order='type-first', in_index=None, xacl_first=False, extra_type=''):
    """A part that is not the body. cut: Mail cut it out of the file (partial files only).
    on_disk: its bytes are in the Attachments folder (default: when cut)."""
    inline = disposition == 'inline' or (disposition is None and cid is not None)
    tparam, dparam = name_params(name, style)
    ct = H('Content-Type', ctype + extra_type + tparam)
    hs = [ct]
    cd = None
    if disposition is not None and dparam is not None:
        cd = H('Content-Disposition', disposition + dparam)
    te = H('Content-Transfer-Encoding', cte)
    hs = [te] + ([cd] if cd else []) + [ct] if order == 'encoding-first' else [ct] + ([cd] if cd else []) + [te]
    if cid:
        hs.append(H('Content-Id', '<%s>' % cid))
    body = transfer(data, cte)
    return dict(h=hs, body=body, cut=cut, xacl=len(body), xacl_first=xacl_first, att=dict(
        mime=ctype, name=name, disk_name=disk_name_for(name, ctype, inline), inline=inline, content_id=cid,
        size=len(data), sha256=hashlib.sha256(data).hexdigest(), data=data, cut=cut,
        on_disk=cut if on_disk is None else on_disk, in_index=cut if in_index is None else in_index))


def forwarded(inner_headers, inner_root, name=None, cut=False, on_disk=None):
    """A message/rfc822 part. Listed as an attachment; attachments inside it are listed too,
    with their dotted part numbers, unless the whole part is cut out."""
    inner = dict(inner_root, h=list(inner_headers) + inner_root['h'])
    data = render(inner, False)
    tparam, dparam = name_params(name, 'plain')
    hs = [H('Content-Type', 'message/rfc822' + tparam), H('Content-Disposition', 'attachment' + dparam),
          H('Content-Transfer-Encoding', '7bit')]
    return dict(h=hs, inner=inner, cut=cut, xacl=len(data), att=dict(
        mime='message/rfc822', name=name, disk_name=disk_name_for(name, 'message/rfc822', False), inline=False,
        content_id=None, size=len(data), sha256=hashlib.sha256(data).hexdigest(), data=data, cut=cut,
        on_disk=cut if on_disk is None else on_disk, in_index=cut))


def render(node, stored):
    """The bytes of a part. stored: as Mail keeps it, cut parts with headers only."""
    h = list(node['h'])
    cut = stored and node.get('cut')
    if cut:
        x = H('X-Apple-Content-Length', str(node['xacl']))
        if node.get('xacl_first'):
            h.insert(0, x)
        else:
            h.insert(1 + max(i for i, (n, _) in enumerate(h) if n == b'Content-Type'), x)
    out = [b''.join(n + b': ' + v + b'\n' for n, v in h), b'\n']
    if cut:
        pass
    elif node.get('children') is not None:
        b = node['boundary'].encode()
        out.append(node['preamble'])
        for ch in node['children']:
            out += [b'--', b, b'\n', render(ch, stored), b'\n']
        out += [b'--', b, b'--\n']
    elif node.get('inner') is not None:
        out.append(render(node['inner'], stored))
    else:
        out.append(node['body'])
    return b''.join(out)


def number_parts(node, prefix='', inside=None, out=None, whole=False):
    """IMAP part numbers, as Mail uses them for the Attachments folders: the children of a
    multipart are 1, 2, 3; nested ones 1.1, 1.2; a message that is one part is 1; the parts
    of a forwarded message at 2 are 2.1, 2.2. whole: as if nothing were cut out."""
    out = [] if out is None else out
    if node.get('children') is not None:
        for i, ch in enumerate(node['children'], 1):
            number_parts(ch, '%s.%d' % (prefix, i) if prefix else str(i), inside, out, whole)
    elif node.get('inner') is not None:
        num = prefix or '1'
        out.append((num, node, inside))
        if whole or not node.get('cut'):
            inner = node['inner']
            if inner.get('children') is not None:
                number_parts(inner, num, num, out, whole)
            else:
                out.append((num + '.1', inner, num))
    else:
        out.append((prefix or '1', node, inside))
    return out


# ---------------------------------------------------------------------------------------
# The index


class Index:
    MSG_SQL = 'INSERT INTO messages VALUES (' + ','.join('?' * 32) + ')'

    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(path, isolation_level=None)
        c = self.conn
        c.execute('PRAGMA page_size=4096')
        c.execute('PRAGMA auto_vacuum=1')
        c.execute('PRAGMA journal_mode=OFF')
        c.execute('PRAGMA synchronous=OFF')
        c.executescript(S.INDEX_TABLES)
        c.execute('BEGIN')
        self.subjects, self.addresses, self.summaries, self.gmd, self.convs = {}, {}, {}, {}, set()
        self.gmd_next = 1
        self.recipient_next = 1
        self.counts = {}
        self.buf = {k: [] for k in ('subjects', 'addresses', 'summaries', 'gmd', 'conversations', 'messages',
                                    'recipients', 'labels', 'attachments')}
        self.pending = 0

    def add_mailbox(self, rowid, url, source):
        self.conn.execute('INSERT INTO mailboxes (ROWID, url, source) VALUES (?,?,?)', (rowid, url, source))
        self.counts[rowid] = [0, 0, 0, 0]

    def _address(self, person):
        key = (person[1].lower(), person[0] or '')
        i = self.addresses.get(key)
        if i is None:
            i = self.addresses[key] = len(self.addresses) + 1
            self.buf['addresses'].append((i, key[0], key[1]))
        return i

    def add(self, r):
        buf = self.buf
        rowid = r['rowid']
        prefix, rest = S.split_subject(r['subject'])
        sid = self.subjects.get(rest)
        if sid is None:
            sid = self.subjects[rest] = len(self.subjects) + 1
            buf['subjects'].append((sid, rest))
        sender = self._address((r['from']['name'], r['from']['address'])) if r['from'] else None
        summ = None
        if r['summary'] is not None:
            summ = self.summaries.get(r['summary'])
            if summ is None:
                summ = self.summaries[r['summary']] = len(self.summaries) + 1
                buf['summaries'].append((summ, r['summary']))
        mid = r['message_id']
        if mid is None:
            gid, mhash = self.gmd_next, 0
            self.gmd_next += 1
            buf['gmd'].append((gid, None, None))
        else:
            mhash = int.from_bytes(hashlib.sha256(mid.encode()).digest()[:8], 'big', signed=True) or 1
            gid = self.gmd.get(mid)
            if gid is None:
                gid = self.gmd[mid] = self.gmd_next
                self.gmd_next += 1
                buf['gmd'].append((gid, mhash, mid))
        conv = r['conversation']
        if conv not in self.convs:
            self.convs.add(conv)
            buf['conversations'].append((conv,))
        mbox = r['mailbox_id']
        buf['messages'].append((
            rowid, mhash, gid, r['_remote_id'], None, sender, prefix, sid, summ, r['date_sent'], r['date'], mbox, mbox,
            r['_flags'], int(r['read']), int(r['flagged']), int(r['deleted']), r['size'], conv, r['_viewed'], 0, None,
            rowid, None, r['date'], 1 if r['flagged'] else 0, '000000', 0, -2, 2, 1 if prefix is None else 0, 0))
        pos = 0
        for kind, key in ((0, 'to'), (1, 'cc')):
            for p in r[key]:
                buf['recipients'].append((self.recipient_next, rowid, self._address((p['name'], p['address'])), kind, pos))
                self.recipient_next += 1
                pos += 1
        for lid in r['_label_ids']:
            buf['labels'].append((rowid, lid))
        for a in r['attachments']:
            if a['in_index']:
                buf['attachments'].append((rowid, a['part'], a['disk_name']))
        unread = not r['read']
        for m in [mbox] + r['_label_ids']:
            c = self.counts[m]
            c[0] += 1
            c[1] += unread and not r['deleted']
            c[2] += r['deleted']
            c[3] += unread
        self.pending += 1
        if self.pending >= 20000:
            self.flush()

    def flush(self):
        c, b = self.conn, self.buf
        c.executemany('INSERT INTO subjects VALUES (?,?)', b['subjects'])
        c.executemany('INSERT INTO addresses VALUES (?,?,?)', b['addresses'])
        c.executemany('INSERT INTO summaries VALUES (?,?)', b['summaries'])
        c.executemany('INSERT INTO message_global_data (ROWID, message_id, message_id_header) VALUES (?,?,?)', b['gmd'])
        c.executemany('INSERT INTO conversations (conversation_id) VALUES (?)', b['conversations'])
        c.executemany(self.MSG_SQL, b['messages'])
        c.executemany('INSERT INTO recipients VALUES (?,?,?,?,?)', b['recipients'])
        c.executemany('INSERT INTO labels VALUES (?,?)', b['labels'])
        c.executemany('INSERT INTO attachments (message, attachment_id, name) VALUES (?,?,?)', b['attachments'])
        for v in b.values():
            del v[:]
        self.pending = 0

    def write_counts(self):
        self.conn.executemany(
            'UPDATE mailboxes SET total_count=?, unread_count=?, deleted_count=?, unseen_count=?, '
            'unread_count_adjusted_for_duplicates=? WHERE ROWID=?',
            [(c[0], c[1], c[2], c[3], c[1], m) for m, c in self.counts.items()])

    def to_wal(self):
        """Everything so far goes into the main file with its indexes; what follows is
        committed into the WAL and left there, as Mail leaves its changes."""
        self.flush()
        self.write_counts()
        self.conn.execute('COMMIT')
        self.conn.executescript(S.INDEX_INDEXES)
        self.conn.close()
        self.conn = S.connect_wal(self.path)
        self.conn.execute('BEGIN')

    def close(self):
        self.flush()
        self.write_counts()
        self.conn.execute('COMMIT')
        S.close_wal(self.conn)


# ---------------------------------------------------------------------------------------
# The builder


class Mailbox:
    def __init__(self, rowid, account, path, role, kind, attrs):
        self.id, self.account, self.path, self.role, self.kind, self.attrs = rowid, account, path, role, kind, attrs
        self.url = S.mailbox_url(account['scheme'], account['uuid'], path)
        self.dir = S.mailbox_dir(account['uuid'], path)
        self.source = None
        self.uid = 0
        self.mailbox_uuid = None


class Builder:
    def __init__(self, out, seed):
        self.out = out
        self.rng = random.Random(seed)
        self.seed = seed
        self.made_dirs = set()
        self.records = []           # core messages
        self.conv_next = 300
        self.msgid_next = 1
        self.boundary_next = 1
        self.rowids = self._rowids()
        self.accounts = {}
        self.mailboxes = {}         # (account key, path) -> Mailbox
        self.by_id = {}
        rowid = 1
        for spec in ACCOUNTS:
            a = dict(spec)
            a['uuid'] = self.new_uuid()
            a['store_uuid'] = self.new_uuid()       # the one folder inside every .mbox of the account
            self.accounts[a['key']] = a
            for path, role, kind, attrs in spec['mailboxes']:
                m = Mailbox(rowid, a, path, role, kind, attrs)
                m.mailbox_uuid = self.new_uuid()
                self.mailboxes[(a['key'], path)] = self.by_id[rowid] = m
                rowid += 1 if rowid != 2 else 9        # Mail's own ids have gaps
            alls = [m for m in self.by_id.values() if m.account is a and m.role == 'all']
            for m in self.by_id.values():
                if m.account is a and m.kind == 'label':
                    m.source = alls[0]
        self.people = self._people()

    # -- ids -----------------------------------------------------------------------------

    def new_uuid(self):
        return str(uuid.UUID(int=self.rng.getrandbits(128), version=4)).upper()

    def _rowids(self):
        # below 1000: no digit folder; then one, two and three digit folders
        for start, n in ((950, 100), (20990, 100), (123990, 10 ** 9)):
            for i in range(start, start + n):
                yield i

    def _people(self):
        rng, people = self.rng, []
        for i, first in enumerate(FIRST):
            last = LAST[i % len(LAST)]
            addr = '%s.%s@%s' % (S.fold_accents(first), S.fold_accents(last), DOMAINS[i % len(DOMAINS)])
            people.append(('%s %s' % (last, first), addr))
        for i, name in enumerate(EN_PEOPLE):
            local = re.sub(r'[^a-z]+', '.', name.lower()).strip('.')
            people.append((name, '%s@%s' % (local, DOMAINS[(i + 2) % len(DOMAINS)])))
        people += [('', 'noreply@hirek.example'), ('', 'newsletter@shop.example'), ('Hírlevél', 'hirlevel@hirek.example')]
        rng.shuffle(people)
        return people

    def boundary(self):
        self.boundary_next += 1
        return '=_fixture_%04d_%08x' % (self.boundary_next, self.rng.getrandbits(32))

    def new_msgid(self, domain='mail.example.com'):
        self.msgid_next += 1
        return '<%08x.%d@%s>' % (self.rng.getrandbits(32), self.msgid_next, domain)

    def new_conv(self):
        self.conv_next += self.rng.choice((1, 1, 2, 5))
        return self.conv_next

    def remote_id(self, mbox):
        if mbox.account['scheme'] == 'imap':
            mbox.uid += self.rng.choice((1, 1, 1, 3))
            return mbox.uid
        if mbox.account['scheme'] == 'ews':
            return base64.b64encode(self.rng.getrandbits(114 * 8).to_bytes(114, 'big')).decode()
        return None

    def mb(self, key, path):
        return self.mailboxes[(key, path)]

    def blob(self, n, head=b''):
        return head + self.rng.getrandbits(8 * n).to_bytes(n, 'big') if n else head

    def pdf(self, n=1800):
        return self.blob(n, b'%PDF-1.4\n%invented fixture, not a real document\n') + b'\n%%EOF\n'

    def png(self, n=900):
        return self.blob(n, b'\x89PNG\r\n\x1a\n')

    def jpeg(self, n=1200):
        return self.blob(n, b'\xff\xd8\xff\xe0\x00\x10JFIF\x00')

    # -- text ----------------------------------------------------------------------------

    def sentence(self, vocab, probes=()):
        rng = self.rng
        words = [rng.choice(vocab) for _ in range(rng.randint(5, 10))]
        for p in probes:
            words.insert(rng.randint(0, len(words)), p)
        s = ' '.join(words)
        return s[0].upper() + s[1:] + '.'

    def body_text(self, hungarian, probes=(), to_name=None, from_name=None, lines=None):
        rng = self.rng
        vocab = HU + EN[:30] if hungarian else EN
        n = lines or rng.randint(2, 6)
        at = sorted(rng.randrange(n) for _ in probes)
        sentences = []
        for i in range(n):
            sentences.append(self.sentence(vocab, [p for p, j in zip(probes, at) if j == i]))
        hello = ('Kedves %s!' if hungarian else 'Hello %s,') % (to_name or ('Kolléga' if hungarian else 'there'))
        bye = ('Üdvözlettel:\n%s' if hungarian else 'Best regards,\n%s') % (from_name or 'A')
        cut = rng.randint(1, n)
        paras = [hello, '\n'.join(sentences[:cut])] + (['\n'.join(sentences[cut:])] if sentences[cut:] else []) + [bye]
        return paras

    def html_of(self, paras, charset='utf-8', heading=None):
        out = ['<html><head><meta http-equiv="Content-Type" content="text/html; charset=%s">' % charset,
               '<style type="text/css">.zzhiddenstyle { color: #336699; } p { margin: 0 0 1em 0; }</style></head>',
               '<body><div class="zzhiddenstyle">']
        if heading:
            out.append('<h1>%s</h1>' % esc(heading))
        for p in paras:
            out.append('<p>%s</p>' % esc(p).replace('\n', '<br>\n'))
        out.append('</div><!-- zzhiddencomment --><script type="text/javascript">var zzhiddenscript = 1;</script>')
        out.append('</body></html>')
        visible = '\n\n'.join(([heading] if heading else []) + paras) + '\n'
        return '\n'.join(out) + '\n', visible

    def pick_words(self, visible, n=3):
        words = sorted({w for w in re.findall(r'[^\W\d_]{5,}', visible)})
        self.rng.shuffle(words)
        return sorted(words[:n])

    # -- one message ---------------------------------------------------------------------

    def msg(self, case, mbox, root, subject, frm, to=(), cc=(), date=None, labels=(), read=True, flagged=False,
            deleted=False, answered=False, was_forwarded=False, draft=None, junk=None, partial=False, msgid='auto',
            in_reply_to=None, references=(), conversation=None, subject_hdr=None, from_hdr=None, missing=False,
            truncate=None, summary=None, tz=0, viewed=None, omit=(), calendar=None, beside=False):
        rng = self.rng
        rowid = next(self.rowids)
        acct = mbox.account
        if date is None:
            date = T0 - rng.randint(3600, 400 * 86400)
        if msgid == 'auto':
            msgid = self.new_msgid(frm[1].split('@')[1] if frm else 'mail.example.com')
        hs = []
        if 'received' not in omit:
            hs.append(H('Received', 'from mail.example.net (mail.example.net [192.0.2.%d])\n\tby mx.example.com with ESMTPS id %08x\n\tfor <%s>; %s'
                        % (rng.randint(1, 254), rng.getrandbits(32), acct['user'] or 'nobody@example.com', date_header(date + 2, tz))))
        if frm is not None:
            hs.append((b'From', from_hdr if from_hdr is not None else address_header(frm).encode()))
        if to:
            hs.append((b'To', address_list_header(to)))
        if cc:
            hs.append((b'Cc', address_list_header(cc)))
        if subject_hdr is not None:
            hs.append((b'Subject', subject_hdr))
        elif 'subject' not in omit:
            hs.append((b'Subject', subject_header(subject)))
        hs.append(H('Date', date_header(date, tz)))
        if msgid is not None:
            hs.append(H('Message-ID', msgid))
        if in_reply_to:
            hs.append(H('In-Reply-To', in_reply_to))
        if references:
            hs.append(H('References', '\n '.join(references)))
        hs.append(H('MIME-Version', '1.0'))
        top = dict(root, h=hs + root['h'])
        leaves = number_parts(top)
        full = render(top, False)
        stored = render(top, True)
        any_cut = any(n.get('cut') for _, n, _ in leaves)
        assert partial or not any_cut, 'only a partial file has parts cut out'
        broken = None
        if truncate is not None:
            stored = stored[:truncate(stored)]
            broken = 'truncated-base64'
        store_uuid = acct['store_uuid']
        body_text, html, attachments, files = None, None, [], []
        for num, node, inside in leaves:
            if 'plain' in node and inside is None and body_text is None:
                body_text = node['plain']
            elif 'html' in node and inside is None and html is None:
                html = node['html']
            elif 'att' in node:
                a = node['att']
                cut = bool(node.get('cut'))
                on_disk = a['on_disk'] or (beside and not cut and inside is None)
                path = S.attachment_file(mbox.dir, store_uuid, rowid, num, a['disk_name']) if on_disk else None
                truncated = broken is not None and not cut
                if on_disk:
                    files.append((path, a['data']))
                attachments.append(dict(
                    part=num, mime=a['mime'], name=a['name'], disk_name=a['disk_name'], inline=a['inline'],
                    content_id=a['content_id'], size=None if truncated else a['size'],
                    sha256=None if truncated else a['sha256'], cut=cut, in_file=not cut and not truncated,
                    on_disk=on_disk, path=path, in_index=a['in_index'] or (beside and not cut and inside is None),
                    inside=inside, truncated=truncated))
        if missing:
            body_text, html, attachments, files = None, None, [], []
        inner_attachments = []      # what `mutate.py complete` adds: attachments inside a forwarded message that was cut out
        if any_cut:
            have = {a['part'] for a in attachments}
            for num, node, inside in number_parts(top, whole=True):
                if 'att' in node and num not in have:
                    a = node['att']
                    inner_attachments.append(dict(
                        part=num, mime=a['mime'], name=a['name'], disk_name=a['disk_name'], inline=a['inline'],
                        content_id=a['content_id'], size=a['size'], sha256=a['sha256'], cut=False, in_file=True,
                        on_disk=False, path=None, in_index=False, inside=inside, truncated=False))
        draft = (mbox.role == 'drafts') if draft is None else draft
        junk = (mbox.role == 'junk') if junk is None else junk
        n_index = sum(1 for a in attachments if a['in_index'])
        flags = S.make_flags(read, deleted, answered, flagged, draft, was_forwarded, junk, partial, n_index)
        search_body = body_text if body_text is not None else (html['visible'] if html else '')
        if summary is None:
            summary = rng.random() < (0.6 if acct['scheme'] == 'ews' else 0.05)
        summary_text = ' '.join(search_body.split())[:1000] if summary and not missing and search_body.strip() else None
        file = None if missing else S.message_file(mbox.dir, store_uuid, rowid, partial)
        person = lambda p: {'name': p[0], 'address': p[1]}
        rec = dict(
            rowid=rowid, case=case, account=acct['uuid'], mailbox=mbox.path, mailbox_id=mbox.id, role=mbox.role,
            labels=[m.path for m in labels], roles=[r for r in [mbox.role] + [m.role for m in labels] if r],
            message_id=msgid, in_reply_to=in_reply_to, references=list(references), subject=subject,
            **{'from': person(frm) if frm else None}, to=[person(p) for p in to], cc=[person(p) for p in cc],
            date=date + rng.randint(1, 40), date_sent=date, read=read, flagged=flagged, deleted=deleted,
            answered=answered, forwarded=was_forwarded, draft=draft, junk=junk,
            conversation=conversation if conversation is not None else self.new_conv(), partial=partial, file=file,
            file_missing=missing, broken=broken, body_text=body_text, has_html=html is not None,
            html_words=html['words'] if html else [], html_absent=html['absent'] if html else [], calendar=calendar,
            attachments=attachments, summary=summary_text, size=len(full) + full.count(b'\n'),
            _flags=flags, _remote_id=self.remote_id(mbox), _label_ids=[m.id for m in labels],
            _viewed=viewed if viewed is not None else (date + 3600 if read and rng.random() < 0.06 else None),
            _stored=stored, _full=full if any_cut else None, _inner=inner_attachments, _files=files, _search_body=search_body,
            _is_label_account=acct['type'] == 'gmail')
        for m in labels:
            assert m.source is mbox, 'a label belongs to the All Mail folder of its account'
        self.records.append(rec)
        return rec

    def write(self, rec):
        """The files of one message: the emlx, saved attachments, the whole message for mutate.py."""
        if rec['file'] is not None:
            pl = S.plist_for(rec['_flags'], rec['conversation'], rec['date'], rec['_remote_id'],
                             rec['_label_ids'] if rec['_is_label_account'] and rec['role'] == 'all' else None,
                             rec['_viewed'])
            self.put(rec['file'], S.emlx_bytes(rec['_stored'], pl))
        for path, data in rec['_files']:
            self.put(path, data)
        if rec['_full'] is not None:
            self.put('%s/%d.eml' % (S.STASH_DIR, rec['rowid']), rec['_full'])
            if rec['_inner']:
                self.put('%s/%d.json' % (S.STASH_DIR, rec['rowid']), json.dumps(rec['_inner'], ensure_ascii=False).encode())

    def put(self, rel, data):
        path = os.path.join(self.out, rel)
        d = os.path.dirname(path)
        if d not in self.made_dirs:
            os.makedirs(d, exist_ok=True)
            self.made_dirs.add(d)
        with open(path, 'wb') as f:
            f.write(data)

    # -- the folders and plists around the messages ---------------------------------------

    def write_skeleton(self):
        for a in self.accounts.values():
            tree = {}
            imap = a['scheme'] == 'imap'
            paths = {m.path: m for m in self.by_id.values() if m.account is a}
            every = set()
            for p in paths:
                segs = p.split('/')
                for i in range(1, len(segs) + 1):
                    every.add('/'.join(segs[:i]))
            for p in sorted(every):
                m = paths.get(p)
                segs = p.split('/')
                node = tree
                for seg in segs[:-1]:
                    node = node[imap_utf7(seg) if imap else seg]['IMAPMailboxChildren']
                mid = m.mailbox_uuid if m else self.new_uuid()
                node[imap_utf7(segs[-1]) if imap else segs[-1]] = {
                    'IMAPMailboxAttributes': m.attrs if m else A_NOSELECT, 'IMAPMailboxChildren': {},
                    'MailboxID': mid, 'MailboxIsManuallySorted': False, 'MailboxPathComponent': S.nfd(segs[-1]),
                    'MailboxUnreadCount': 0}
                info = {'MailboxID': mid, 'MailboxName': imap_utf7(segs[-1]) if imap else segs[-1]}
                if imap and m and m.kind == 'store':
                    info.update(UIDVALIDITY=str(600000000 + (m.id * 7919) % 1000), UIDNEXT=str(m.uid + 1))
                if a['scheme'] == 'ews':
                    info['ExchangeFolderId'] = base64.b64encode(self.rng.getrandbits(90 * 8).to_bytes(90, 'big')).decode()
                self.put(S.mailbox_dir(a['uuid'], p) + '/Info.plist', plistlib.dumps(info, fmt=plistlib.FMT_XML))
            cache = {'mboxes': tree}
            if imap:
                cache.update(capabilities=['CHILDREN', 'ENABLE', 'X-GM-EXT-1', 'CONDSTORE', 'MOVE', 'IDLE', 'UIDPLUS',
                                           'LIST-STATUS', 'SPECIAL-USE', 'LIST-EXTENDED', 'XLIST'],
                             initialSyncCompleted=False, separator='/')
            self.put('%s/%s/.mboxCache.plist' % (S.MAIL_ROOT, a['uuid']), plistlib.dumps(cache, fmt=plistlib.FMT_XML))

    def write_accounts_db(self):
        path = os.path.join(self.out, S.ACCOUNTS_DB)
        conn = sqlite3.connect(path, isolation_level=None)
        conn.execute('PRAGMA journal_mode=WAL')
        conn.executescript(S.ACCOUNTS_SCHEMA)
        # the account types are Apple's own constants
        types = [(3, 'CalDAV', 'password', 'com.apple.account.CalDAV'), (9, 'Gmail', 'oauth2', 'com.apple.account.Google'),
                 (16, 'IMAP', 'password', 'com.apple.account.IMAP'), (33, 'SMTP', 'password', 'com.apple.account.SMTP'),
                 (34, 'CardDAV', 'password', 'com.apple.account.CardDAV'), (40, 'On My Device', None, 'com.apple.account.OnMyDevice'),
                 (55, 'Exchange', 'password', 'com.apple.account.Exchange')]
        conn.executemany('INSERT INTO ZACCOUNTTYPE VALUES (?,4,2,0,1,1,0,?,NULL,?,?,?)',
                         [(pk, d, c, i, 'com.apple.accountsd') for pk, d, c, i in types])
        rows, pk = [], [10]

        def add(type_pk, identifier, desc, user, parent=None, bundle='com.apple.mail', auth=None):
            pk[0] += self.rng.choice((1, 2, 4))
            rows.append((pk[0], 2, 3, 1, 1, 1, 1, 0, type_pk, parent, 780000000.0 + pk[0] * 1000.5, None, desc, auth,
                         None, identifier, self.new_uuid(), bundle, user, None))
            return pk[0]
        for a in self.accounts.values():
            if a['type'] == 'local':
                add(40, a['uuid'], a['name'], None)
            elif a['type'] == 'exchange':
                add(55, a['uuid'], a['name'], a['user'])
            else:
                # Mail's folder is named after the IMAP child; the name and the user are on its Google parent
                parent = add(9, self.new_uuid(), a['name'], a['user'], bundle='com.apple.accountsd')
                add(3, self.new_uuid(), None, None, parent, 'com.apple.accounts.accountsd', 'parent')
                add(16, a['uuid'], None, None, parent, 'com.apple.accounts.accountsd', 'parent')
                add(33, self.new_uuid(), None, None, parent, 'com.apple.accounts.accountsd', 'parent')
                add(34, self.new_uuid(), a['name'], a['user'], parent, 'com.apple.accounts.accountsd', 'parent')
        conn.executemany('INSERT INTO ZACCOUNT VALUES (' + ','.join('?' * 20) + ')', rows)
        conn.close()


# ---------------------------------------------------------------------------------------
# The messages of the default build


def core(b):
    rng = b.rng
    g1, g2, e1, e2 = (b.accounts[k] for k in ('g1', 'g2', 'e1', 'e2'))
    bela, tessa, marta, sam = g1['owner'], g2['owner'], e1['owner'], e2['owner']
    g1_all, g1_inbox, g1_sent = b.mb('g1', '[Gmail]/Összes levél'), b.mb('g1', 'INBOX'), b.mb('g1', '[Gmail]/Elküldött levelek')
    g1_fontos, g1_szamlak, g1_proj = b.mb('g1', '[Gmail]/Fontos'), b.mb('g1', 'Számlák'), b.mb('g1', 'Munka/Projektek')
    g2_all, g2_inbox, g2_sent = b.mb('g2', '[Gmail]/All Mail'), b.mb('g2', 'INBOX'), b.mb('g2', '[Gmail]/Sent Mail')
    g2_important, g2_receipts = b.mb('g2', '[Gmail]/Important'), b.mb('g2', 'Receipts')
    e1_inbox, e1_sent, e2_inbox, e2_sent = b.mb('e1', 'Inbox'), b.mb('e1', 'Sent Items'), b.mb('e2', 'Inbox'), b.mb('e2', 'Sent Items')
    P = b.people
    alt = lambda *ch: multipart('alternative', list(ch), b.boundary())
    mixed = lambda *ch: multipart('mixed', list(ch), b.boundary(), preamble=True)
    related = lambda *ch: multipart('related', list(ch), b.boundary())

    def both(paras, charset='utf-8', heading=None, html_cte='quoted-printable', plain_cte=None):
        """multipart/alternative with the same words in both parts."""
        html, visible = b.html_of(paras, charset, heading)
        return alt(text_plain('\n\n'.join(paras) + '\n', charset, plain_cte),
                   text_html(html, visible, b.pick_words(visible), HIDDEN, charset, html_cte))

    # --- character sets and transfer encodings, plain text --------------------------------
    utf8_body = ('Kedves Béla!\n\nAz árvíztűrő tükörfúrógép megérkezett – a számla mellékelve.\n'
                 'Őszintén remélem, hogy a hűtő is működik. Ünnepi nyitvatartás: 9–17 óráig.\n\nÜdvözlettel:\nMárta\n')
    latin2_body = ('Kedves Márta!\n\nAz árvíztűrő tükörfúrógép megérkezett, a számla mellékelve.\n'
                   'A Škoda szerviz jövő héten lesz, kérlek jelezz vissza.\nŐszintén remélem, hogy a hűtő is működik.\n\n'
                   'Üdvözlettel:\nBéla\n')
    cp1250_body = ('Szia Béla!\n\n„Árvíztűrő tükörfúrógép” – ez áll a dobozon…\nA Škoda kulcsa nálam maradt, holnap viszem.\n'
                   'Őrült jó hír: a főnök jóváhagyta a tervet.\n\nÜdv,\nMárta\n')
    ascii_body = 'Hello Tessa,\n\nThe lighthouse report is ready for review.\nPlease send feedback before friday.\n\nBest regards,\nAlex\n'
    b.msg('plain-ascii-7bit', g2_all, text_plain(ascii_body), 'Lighthouse report ready', P[0], [tessa], labels=[g2_inbox])
    b.msg('plain-utf8-8bit', e1_inbox, text_plain(utf8_body, 'utf-8', '8bit'), 'Árvíztűrő tükörfúrógép – UTF-8 tárgy',
          bela, [marta], subject_hdr=subject_header('Árvíztűrő tükörfúrógép – UTF-8 tárgy', 'utf-8', 'b'))
    b.msg('plain-utf8-qp', g1_all, text_plain(utf8_body, 'utf-8', 'quoted-printable'), 'Számla és őszi űrlap (UTF-8, Q)',
          marta, [bela], labels=[g1_inbox], subject_hdr=subject_header('Számla és őszi űrlap (UTF-8, Q)', 'utf-8', 'q'), read=False)
    b.msg('plain-utf8-base64', e2_inbox, text_plain(utf8_body, 'utf-8', 'base64'), 'Jelentés: tükörfúrógép állapota',
          P[1], [sam], partial=True)
    b.msg('plain-latin2-qp', g1_all, text_plain(latin2_body, 'iso-8859-2', 'quoted-printable'),
          'Árvíztűrő tükörfúrógép és Škoda (ISO-8859-2)', P[2], [bela], labels=[g1_inbox],
          subject_hdr=subject_header('Árvíztűrő tükörfúrógép és Škoda (ISO-8859-2)', 'iso-8859-2', 'q'), partial=True)
    b.msg('plain-latin2-8bit', e1_inbox, text_plain(latin2_body, 'iso-8859-2', '8bit'), 'Őszi űrlap és Škoda',
          bela, [marta], subject_hdr=subject_header('Őszi űrlap és Škoda', 'iso-8859-2', 'b'), flagged=True)
    b.msg('plain-latin2-base64', e2_inbox, text_plain(latin2_body, 'iso-8859-2', 'base64'), 'Kérdés a szállításról', P[3], [sam])
    b.msg('plain-cp1250-qp', g1_all, text_plain(cp1250_body, 'windows-1250', 'quoted-printable'),
          'Árvíztűrő „idézet” – Škoda (windows-1250)', marta, [bela], labels=[g1_inbox, g1_fontos],
          subject_hdr=subject_header('Árvíztűrő „idézet” – Škoda (windows-1250)', 'windows-1250', 'q'))
    b.msg('plain-cp1250-8bit', e1_inbox, text_plain(cp1250_body, 'windows-1250', '8bit'), 'Főnök jóváhagyta – „terv”',
          P[4], [marta], subject_hdr=subject_header('Főnök jóváhagyta – „terv”', 'windows-1250', 'b'), partial=True, read=False)
    b.msg('plain-cp1250-base64', e2_inbox, text_plain(cp1250_body, 'windows-1250', 'base64'), 'Hűtő és űrlap', P[5], [sam], partial=True)

    # --- headers as raw 8-bit bytes, not encoded ------------------------------------------
    for charset, tag in (('utf-8', 'utf8'), ('iso-8859-2', 'latin2'), ('windows-1250', 'cp1250')):
        subj = 'Nyers fejléc: árvíztűrő tükörfúrógép, őszi űrlap (%s)' % tag
        name = 'Kitalált Győző'
        body = 'Kedves Címzett!\n\nEz a levél kódolatlan fejlécekkel érkezett: őszi űrlap, hűtő, főnök.\n\nÜdv:\nGyőző\n'
        b.msg('raw8bit-headers-' + tag, e1_inbox if tag != 'utf8' else g1_all, text_plain(body, charset, '8bit'), subj,
              (name, 'gyozo.kitalalt@posta.example'), [marta if tag != 'utf8' else bela],
              labels=[] if tag != 'utf8' else [g1_inbox], subject_hdr=subj.encode(charset),
              from_hdr=('%s <gyozo.kitalalt@posta.example>' % name).encode(charset))

    # --- a long subject folded over several encoded words; many recipients ---------------
    long_subject = 'Hosszú tárgy: ' + ' '.join(rng.choice(HU) for _ in range(28)) + ' vége'
    b.msg('long-subject-folded', g1_all, text_plain('Rövid levél hosszú tárggyal.\n', 'utf-8', '8bit'), long_subject, P[6], [bela],
          labels=[g1_inbox])
    b.msg('many-recipients', e2_inbox, text_plain('Hello all,\n\nThis one went to a long list.\n\nRobin\n'), 'Team schedule for winter',
          P[7], [sam] + P[8:30], cc=P[0:7], partial=True)

    # --- HTML only -----------------------------------------------------------------------
    paras = b.body_text(False, ['heliotrope'], 'Tessa', 'Casey')
    html, visible = b.html_of(paras, 'utf-8', 'Heliotrope newsletter')
    b.msg('html-only', g2_all, text_html(html, visible, ['heliotrope', 'newsletter', 'regards'], HIDDEN), 'Monthly newsletter',
          ('', 'newsletter@shop.example'), [tessa], labels=[g2_inbox], read=False)
    ent_html = ('<html><head><title>Message</title><style>.zzhiddenstyle{display:none}</style></head><body>\n'
                '<table><tr><td><p>Caf&eacute; &amp; bisztr&oacute; &ndash; nyitva&nbsp;tart&aacute;s</p>\n'
                '<p>&Aacute;rv&iacute;zt&#369;r&#337; t&uuml;k&ouml;rf&uacute;r&oacute;g&eacute;p &lt;akci&oacute;&gt;: 1&#x202F;990 Ft</p>\n'
                '<ul><li>heliotrope sz&iacute;n</li><li>&#x151;szi k&iacute;n&aacute;lat</li></ul>\n'
                '<a href="https://shop.example/akcio">Tov&aacute;bb a boltba</a></td></tr></table>\n'
                '<script>var zzhiddenscript = "x";</script><!-- zzhiddencomment --></body></html>\n')
    ent_visible = ('Café & bisztró – nyitva\u00a0tartás\nÁrvíztűrő tükörfúrógép <akció>: 1\u202f990 Ft\nheliotrope szín\nőszi kínálat\n'
                   'Tovább a boltba\n')
    b.msg('html-only-entities', g1_all, text_html(ent_html, ent_visible, ['Café', 'bisztró', 'Árvíztűrő', 'tükörfúrógép', 'őszi', 'Tovább'],
                                                   HIDDEN, 'us-ascii', '7bit'),
          'Akció a boltban', ('Hírlevél', 'hirlevel@hirek.example'), [bela], labels=[g1_inbox], partial=True, read=False)
    paras = b.body_text(True, ['heliotrope', 'árvíztűrő'], 'Márta', 'Hírlevél')
    html, visible = b.html_of(paras, 'iso-8859-2', 'Heti hírek')
    b.msg('html-only-latin2-base64', e1_inbox, text_html(html, visible, b.pick_words(visible) + ['heliotrope'], HIDDEN, 'iso-8859-2', 'base64'),
          'Heti hírlevél', ('Hírlevél', 'hirlevel@hirek.example'), [marta], partial=True)

    # --- multipart/alternative --------------------------------------------------------------
    b.msg('alternative', e1_inbox, both(b.body_text(True, ['számla'], 'Márta', 'Ferenc')), 'Számla a megrendelésről', P[9], [marta])
    b.msg('alternative-cp1250', g1_all, both(b.body_text(True, ['árvíztűrő'], 'Béla', 'Ilona'), 'windows-1250'),
          'Ajánlat és határidő', P[10], [bela], labels=[g1_inbox], partial=True)
    png1 = b.png()
    b.msg('alternative-related-inline-image', e2_inbox, alt(
        text_plain('Hello Sam,\n\nThe picture is inline below.\n\nJordan\n'),
        related(text_html('<html><body><p>Hello Sam,</p><p>The picture is inline below.</p><img src="cid:img1@fixture.example"><p>Jordan</p></body></html>\n',
                          'Hello Sam,\n\nThe picture is inline below.\n\nJordan\n', ['picture', 'inline', 'Jordan']),
                attachment(png1, 'image/png', 'picture.png', disposition='inline', cid='img1@fixture.example'))),
          'Picture inside the message', P[11], [sam])

    # --- attachments inside the file ----------------------------------------------------------
    b.msg('attachment-in-file', e1_inbox, mixed(text_plain('Kedves Márta!\n\nMellékelem a szerződést.\n\nÜdv:\nJános\n', 'utf-8', '8bit'),
                                              attachment(b.pdf(), 'application/pdf', 'szerzodes-2026.pdf')),
          'Szerződés tervezet', P[12], [marta])
    b.msg('attachment-in-file-indexed', e2_inbox, mixed(text_plain('Hi Sam,\n\nTwo files attached.\n\nTaylor\n'),
                                                        attachment(b.pdf(), 'application/pdf', 'proposal.pdf', in_index=True),
                                                        attachment(b.blob(700, b'PK\x03\x04'), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                                                                   'notes.docx', in_index=True)),
          'Proposal and notes', P[13], [sam], read=False)
    b.msg('attachment-in-file-and-beside', e1_inbox, mixed(text_plain('Hello,\n\nThe booking is attached.\n\nMorgan\n'),
                                                           attachment(b.pdf(), 'application/pdf', 'booking.pdf')),
          'Hotel booking', P[14], [marta], beside=True)
    b.msg('attachment-text-file', g2_all, mixed(text_plain('Hello Tessa,\n\nThe log is attached as text.\n\nRiley\n'),
                                                attachment('build ok\ndeploy ok\nall tests passed\n'.encode(), 'text/plain', 'log.txt',
                                                           cte='7bit', extra_type='; charset=us-ascii')),
          'Build log', P[15], [tessa], labels=[g2_inbox])

    # --- partial files -------------------------------------------------------------------------
    b.msg('partial-nothing-cut', g1_all, both(b.body_text(True, [], 'Béla', 'Katalin')), 'Értekezlet holnap reggel', P[16], [bela],
          labels=[g1_inbox], partial=True)
    b.msg('partial-nothing-cut-plain', e2_inbox, text_plain('Hello Sam,\n\nNothing was cut out of this one.\n\nAlex\n'),
          'Short note', P[17], [sam], partial=True, read=False)
    b.msg('partial-cut-on-disk', e1_inbox, mixed(both(b.body_text(True, ['számla'], 'Márta', 'László')),
                                                 attachment(b.pdf(2400), 'application/pdf', 'szamla-2026-114.pdf', cut=True, order='encoding-first')),
          'Számla 2026/114', P[18], [marta], partial=True)
    b.msg('partial-cut-not-on-disk', g1_all, mixed(both(b.body_text(True, [], 'Béla', 'Nándor')),
                                                   attachment(b.pdf(3000), 'application/pdf', 'ajanlat.pdf', cut=True, on_disk=False)),
          'Ajánlat mellékelve', P[19], [bela], labels=[g1_inbox], partial=True)
    b.msg('partial-cut-some-on-disk', g2_all, mixed(text_plain('Hello Tessa,\n\nThree files, of which Mail has fetched one.\n\nCasey\n'),
                                                    attachment(b.pdf(), 'application/pdf', 'first.pdf', cut=True, on_disk=True),
                                                    attachment(b.jpeg(), 'image/jpeg', 'second.jpg', cut=True, on_disk=False),
                                                    attachment(b.blob(500, b'PK\x03\x04'), 'application/zip', 'third.zip', cut=True, on_disk=False)),
          'Three attachments', P[20], [tessa], labels=[g2_inbox, g2_important], partial=True, read=False)

    # --- nested multiparts: dotted part numbers ----------------------------------------------------
    b.msg('nested-dotted-parts', e1_inbox, mixed(
        related(both(b.body_text(False, ['lighthouse'], 'Márta', 'Robin')),
                attachment(b.png(), 'image/png', 'logo.png', disposition='inline', cid='logo@fixture.example', cut=True, order='encoding-first'),
                attachment(b.jpeg(), 'image/jpeg', 'photo.jpg', disposition='inline', cid='photo@fixture.example', cut=True, order='encoding-first')),
        attachment(b.pdf(), 'application/pdf', 'report.pdf', cut=True, order='encoding-first')),
          'Lighthouse report with pictures', P[21], [marta], partial=True)
    b.msg('nested-gmail-inline-images', g1_all, alt(
        text_plain('Szia Béla!\n\nKüldöm a képeket.\n\nRéka\n', 'utf-8', 'quoted-printable'),
        related(text_html('<div dir="ltr">Szia Béla!<br><br>Küldöm a képeket.<br><img src="cid:ii_1"><img src="cid:ii_2"><br>Réka</div>\n',
                          'Szia Béla!\n\nKüldöm a képeket.\nRéka\n', ['Küldöm', 'képeket']),
                attachment(b.png(), 'image/png', 'kep1.png', disposition='inline', cid='ii_1', cut=True),
                attachment(b.png(), 'image/png', 'kep2.png', disposition='inline', cid='ii_2', cut=True, on_disk=False))),
          'Képek a kirándulásról', P[22], [bela], labels=[g1_inbox], partial=True)
    b.msg('inline-image-name-without-extension', e2_inbox, related(
        text_html('<html><body><p>Signature below.</p><img src="cid:sig@fixture.example"></body></html>\n', 'Signature below.\n', ['Signature']),
        attachment(b.png(300), 'image/png', 'image001', disposition='inline', cid='sig@fixture.example', cut=True, order='encoding-first')),
          'Signature image', P[23], [sam], partial=True)
    b.msg('inline-image-without-name', e1_inbox, related(
        text_html('<html><body><p>Unnamed picture below.</p><img src="cid:anon@fixture.example"></body></html>\n', 'Unnamed picture below.\n', ['Unnamed', 'picture']),
        attachment(b.png(300), 'image/png', None, style='none', disposition=None, cid='anon@fixture.example', cut=True, xacl_first=True)),
          'Unnamed picture', P[24], [marta], partial=True)

    # --- a forwarded message with an attachment inside ----------------------------------------------
    inner_headers = [(b'From', address_header(P[25]).encode()), (b'To', address_header(P[26]).encode()),
                     H('Subject', 'Original contract'), H('Date', date_header(T0 - 90 * 86400)),
                     H('Message-ID', '<inner.1@fixture.example>'), H('MIME-Version', '1.0')]
    inner = lambda: multipart('mixed', [text_plain('Hello,\n\nThis is the original message that was forwarded.\n\nAlex\n'),
                                        attachment(b.pdf(), 'application/pdf', 'contract.pdf')], b.boundary())
    b.msg('forwarded-message-in-file', e2_inbox, mixed(text_plain('Hi Sam,\n\nForwarding the original as an attachment.\n\nRobin\n'),
                                                       forwarded(inner_headers, inner(), 'Original contract.eml')),
          'FW: Original contract', P[27], [sam])
    b.msg('forwarded-message-cut', e1_inbox, mixed(text_plain('Hello Márta,\n\nThe original is attached.\n\nRobin\n'),
                                                   forwarded(inner_headers, inner(), None, cut=True)),
          'Fwd: Original contract', P[27], [marta], partial=True)

    # --- file names ---------------------------------------------------------------------------------
    long_name = 'Őszi kirándulás részletes útiterve és jótállási jegy – végleges változat 2026.pdf'
    b.msg('filenames-in-file', g2_all, mixed(
        text_plain('Hello Tessa,\n\nFive files with awkward names.\n\nJordan\n'),
        attachment(b.pdf(400), 'application/pdf', 'Őszi jelentés.pdf', style='rfc2231'),
        attachment(b.pdf(400), 'application/pdf', long_name, style='rfc2231-continued'),
        attachment(b.pdf(400), 'application/pdf', 'Tükör űrlap.pdf', style='encoded-word'),
        attachment(b.pdf(400), 'application/pdf', 'name-param-only.pdf', style='name-only', disposition=None),
        attachment(b.pdf(400), 'application/pdf', 'Hűtő főnök.pdf', style='rfc2231-latin2')),
          'Files with awkward names', P[28], [tessa], labels=[g2_inbox])
    b.msg('filenames-cut', e1_inbox, mixed(
        text_plain('Kedves Márta!\n\nA fájlok nevei ékezetesek.\n\nÜdv:\nZoltán\n', 'utf-8', 'quoted-printable'),
        attachment(b.pdf(400), 'application/pdf', 'Őszi jelentés.pdf', style='rfc2231', cut=True),
        attachment(b.pdf(400), 'application/pdf', long_name, style='rfc2231-continued', cut=True),
        attachment(b.pdf(400), 'application/pdf', 'Tükör űrlap.pdf', style='encoded-word', cut=True),
        attachment(b.pdf(400), 'application/pdf', 'jelentés 2026/12.pdf', style='rfc2231', cut=True)),
          'Ékezetes fájlnevek', P[29], [marta], partial=True)

    # --- calendar invitations --------------------------------------------------------------------------
    def ics(uid, summary):
        return ('BEGIN:VCALENDAR\nPRODID:-//Fixture Corp//Invented//EN\nVERSION:2.0\nMETHOD:REQUEST\nBEGIN:VEVENT\n'
                'UID:%s\nDTSTAMP:20261201T080000Z\nDTSTART:20261215T090000Z\nDTEND:20261215T100000Z\nSUMMARY:%s\n'
                'ORGANIZER;CN=Robin Placeholder:mailto:robin.placeholder@example.net\n'
                'ATTENDEE;ROLE=REQ-PARTICIPANT;RSVP=TRUE:mailto:sam.sample@work.example\nLOCATION:Room 4\n'
                'END:VEVENT\nEND:VCALENDAR\n' % (uid, summary))
    cal1 = ics('fixture-event-1@example.net', 'Planning session')
    b.msg('calendar-invitation-in-file', e2_inbox, mixed(
        alt(text_plain('You are invited: Planning session, 15 December, Room 4.\n'),
            text_html('<html><body><p>You are invited: <b>Planning session</b>, 15 December, Room 4.</p></body></html>\n',
                      'You are invited: Planning session, 15 December, Room 4.\n', ['invited', 'Planning', 'December']),
            attachment(cal1.encode(), 'text/calendar', None, style='none', disposition=None, cte='7bit', extra_type='; charset="utf-8"; method=REQUEST')),
        attachment(cal1.replace('\n', '\r\n').encode(), 'application/ics', 'invite.ics')),
          'Invitation: Planning session', P[1], [sam], calendar=dict(method='REQUEST', uid='fixture-event-1@example.net', summary='Planning session'))
    cal2 = ics('fixture-event-2@example.net', 'Tervezés')
    b.msg('calendar-invitation-cut', e1_inbox, alt(
        text_plain('Meghívó: Tervezés, december 15., 4-es terem.\n', 'utf-8', '8bit'),
        text_html('<html><body><p>Meghívó: <b>Tervezés</b>, december 15., 4-es terem.</p></body></html>\n',
                  'Meghívó: Tervezés, december 15., 4-es terem.\n', ['Meghívó', 'Tervezés', 'december'], cte='8bit'),
        attachment(cal2.encode(), 'text/calendar', None, style='none', disposition=None, cte='8bit', extra_type='; charset="utf-8"; method=REQUEST',
                   cut=True, xacl_first=True)),
          'Meghívó: Tervezés', P[1], [marta], partial=True, read=False,
          calendar=dict(method='REQUEST', uid='fixture-event-2@example.net', summary='Tervezés'))

    # --- threads ---------------------------------------------------------------------------------------
    def quote(text, who, when):
        return 'On %s, %s wrote:\n' % (date_header(when), who) + ''.join('> ' + line + '\n' for line in text.rstrip('\n').split('\n'))
    # one conversation in two accounts: every message is a row in both, with one Message-ID
    conv = b.new_conv()
    t0 = T0 - 20 * 86400
    third = P[2]
    ids = [b.new_msgid('thread.example.com') for _ in range(5)]
    subj = 'Őszi tervezés: lighthouse projekt'
    t1 = 'Szia Márta!\n\nMikor beszéljünk a lighthouse projekt őszi tervéről?\n\nBéla\n'
    t2 = 'Szia Béla!\n\nCsütörtök délután jó lenne.\n\nMárta\n\n' + quote(t1, 'Próba Béla', t0)
    t3 = 'Rendben, csütörtökön 14:00. Tímeát is bevontam.\n\nBéla\n\n' + quote(t2, 'Minta Márta', t0 + 3600)
    t4 = 'Sziasztok!\n\nOtt leszek, hozom a quasar mérés eredményeit.\n\nTímea\n\n' + quote(t3, 'Próba Béla', t0 + 7200)
    t5 = 'Köszönöm, mellékelem a napirendet.\n\nMárta\n\n' + quote(t4, third[0], t0 + 10800)
    agenda = b.pdf(1500)
    steps = [
        (ids[0], subj, bela, [marta], [], t1, [], (g1_all, [g1_sent], dict(read=True)), (e1_inbox, [], dict(read=True, answered=True))),
        (ids[1], 'RE: ' + subj, marta, [bela], [], t2, ids[:1], (g1_all, [g1_inbox], dict(read=True, answered=True)), (e1_sent, [], dict(read=True))),
        (ids[2], 'Re: ' + subj, bela, [marta], [third], t3, ids[:2], (g1_all, [g1_sent], dict(read=True)), (e1_inbox, [], dict(read=True))),
        (ids[3], 'Re: ' + subj, third, [bela, marta], [], t4, ids[:3], (g1_all, [g1_inbox], dict(read=False)), (e1_inbox, [], dict(read=False, flagged=True))),
        (ids[4], 'RE: ' + subj, marta, [bela, third], [], t5, ids[:4], (g1_all, [g1_inbox, g1_fontos], dict(read=False, partial=True)), (e1_sent, [], dict(read=True))),
    ]
    for i, (mid, s, frm, to, cc, text, refs, copy_g, copy_e) in enumerate(steps):
        for mbox, labels, kw in (copy_g, copy_e):
            if i == 4:
                gmail = mbox is g1_all
                root = mixed(text_plain(text, 'utf-8', 'quoted-printable'),
                             attachment(agenda, 'application/pdf', 'napirend.pdf', cut=gmail, on_disk=False))
            else:
                root = text_plain(text, 'utf-8', '8bit')
            b.msg('thread-two-accounts', mbox, root, s, frm, to, cc, date=t0 + i * 3600, labels=labels, msgid=mid,
                  in_reply_to=refs[-1] if refs else None, references=refs, conversation=conv, **kw)
    # a conversation inside one Exchange account, with a forward
    conv, t0 = b.new_conv(), T0 - 9 * 86400
    ids = [b.new_msgid('thread.example.org') for _ in range(4)]
    q1 = 'Hi Sam,\n\nCan you send the quarterly budget review before friday?\n\nAlex\n'
    q2 = 'Hi Alex,\n\nYes, it is nearly done.\n\nSam\n\n' + quote(q1, P[0][0], t0)
    q3 = 'Thanks Sam, that works.\n\nAlex\n\n' + quote(q2, 'Sam Sample', t0 + 1800)
    q4 = 'Morgan, see below, can you help with the numbers?\n\nSam\n\n' + quote(q1, P[0][0], t0)
    b.msg('thread-one-account', e2_inbox, text_plain(q1), 'Budget numbers', P[0], [sam], date=t0, msgid=ids[0], conversation=conv,
          answered=True, was_forwarded=True)
    b.msg('thread-one-account', e2_sent, text_plain(q2), 'RE: Budget numbers', sam, [P[0]], date=t0 + 1800, msgid=ids[1],
          in_reply_to=ids[0], references=ids[:1], conversation=conv)
    b.msg('thread-one-account', e2_inbox, text_plain(q3), 'RE: Budget numbers', P[0], [sam], date=t0 + 5400, msgid=ids[2],
          in_reply_to=ids[1], references=ids[:2], conversation=conv, read=False)
    b.msg('thread-one-account', e2_sent, text_plain(q4), 'FW: Budget numbers', sam, [P[5]], date=t0 + 6000, msgid=ids[3],
          references=ids[:1], conversation=conv)
    # a conversation inside one Gmail account; the third message has References but no In-Reply-To
    conv, t0 = b.new_conv(), T0 - 40 * 86400
    ids = [b.new_msgid('thread.example.net') for _ in range(4)]
    for i, (frm, to, labels, text) in enumerate([
            (P[3], [tessa], [g2_inbox], 'Hello Tessa,\n\nIs the museum trip still on for the weekend?\n'),
            (tessa, [P[3]], [g2_sent], 'Yes, saturday morning at the station.\n'),
            (P[3], [tessa], [g2_inbox, g2_important], 'Great, I will bring the camera.\n'),
            (tessa, [P[3]], [g2_sent], 'See you there.\n')]):
        b.msg('thread-gmail', g2_all, text_plain(text), ('Re: ' if i else '') + 'Museum trip', frm, to, date=t0 + i * 900,
              labels=labels, msgid=ids[i], in_reply_to=ids[i - 1] if i in (1, 3) else None, references=ids[:i],
              conversation=conv, partial=i % 2 == 1)

    # --- Gmail labels -----------------------------------------------------------------------------------
    b.msg('gmail-three-labels', g1_all, both(b.body_text(True, ['számla'], 'Béla', 'Sándor')), 'Számla: december', P[4], [bela],
          labels=[g1_inbox, g1_fontos, g1_szamlak], read=False, flagged=True)
    b.msg('gmail-two-labels', g2_all, text_plain('Hello Tessa,\n\nYour receipt for the train ticket.\n\nSupport\n'), 'Receipt for your order',
          ('', 'noreply@hirek.example'), [tessa], labels=[g2_inbox, g2_receipts])
    b.msg('gmail-nested-label', g1_all, text_plain('Projekt terv a jövő hétre.\n', 'utf-8', '8bit'), 'Projekt terv', P[6], [bela],
          labels=[g1_proj], partial=True)
    b.msg('gmail-archived-no-label', g1_all, text_plain('Archivált levél, címke nélkül.\n', 'utf-8', 'quoted-printable'), 'Régi levél',
          P[7], [bela], date=T0 - 399 * 86400)
    b.msg('gmail-archived-no-label', g2_all, text_plain('An archived message with no label.\n'), 'Old message', P[8], [tessa], partial=True)

    # --- flags ---------------------------------------------------------------------------------------
    b.msg('unread', e1_inbox, text_plain('This one is unread.\n'), 'Unread message', P[9], [marta], read=False)
    b.msg('flagged', e2_inbox, text_plain('This one is flagged.\n'), 'Flagged message', P[10], [sam], flagged=True)
    b.msg('deleted', e1_inbox, text_plain('This one is marked as deleted.\n'), 'Deleted message', P[11], [marta], deleted=True)
    b.msg('deleted', g1_all, text_plain('Ez a levél töröltnek van jelölve.\n', 'utf-8', '8bit'), 'Törölt levél', P[12], [bela],
          labels=[g1_inbox], deleted=True, read=False)
    b.msg('unread-flagged', g2_all, text_plain('Unread and flagged.\n'), 'Unread and flagged', P[13], [tessa], labels=[g2_inbox],
          read=False, flagged=True, partial=True)

    # --- every kind of folder ------------------------------------------------------------------------
    for key, owner in (('e1', marta), ('e2', sam)):
        b.msg('folder-sent', b.mb(key, 'Sent Items'), text_plain('Sent from this account.\n'), 'Sent note', owner, [P[14]])
        b.msg('folder-drafts', b.mb(key, 'Drafts'), text_plain('An unfinished draft.\n'), 'Draft without recipients', owner, [], msgid=None,
              omit=('received',))
        b.msg('folder-trash', b.mb(key, 'Deleted Items'), text_plain('Moved to the trash.\n'), 'Trashed note', P[15], [owner], partial=True)
        b.msg('folder-junk', b.mb(key, 'Junk Email'), text_plain('You have won a prize. This is junk.\n'), 'You are a winner', P[16], [owner],
              read=False)
        b.msg('folder-archive', b.mb(key, 'Archive'), text_plain('Kept in the archive.\n'), 'Archived note', P[17], [owner])
    b.msg('folder-subfolder', b.mb('e1', 'Inbox/Számlák 2026'), text_plain('Számla az almappában.\n', 'utf-8', '8bit'), 'Számla az almappában',
          P[18], [marta], partial=True)
    b.msg('folder-drafts', b.mb('g1', '[Gmail]/Piszkozatok'), text_plain('Félkész piszkozat.\n', 'utf-8', '8bit'), 'Piszkozat', bela, [P[19]],
          msgid=None, omit=('received',))
    b.msg('folder-trash', b.mb('g1', '[Gmail]/Kuka'), text_plain('A kukába került.\n', 'utf-8', '8bit'), 'Kidobott levél', P[20], [bela])
    b.msg('folder-junk', b.mb('g1', '[Gmail]/Spam'), text_plain('Nyert! Ez levélszemét.\n', 'utf-8', '8bit'), 'Ön nyert', P[21], [bela], read=False)
    b.msg('folder-drafts', b.mb('g2', '[Gmail]/Drafts'), text_plain('Half a draft.\n'), 'Draft', tessa, [P[22]], msgid=None, omit=('received',))
    b.msg('folder-trash', b.mb('g2', '[Gmail]/Trash'), text_plain('In the trash.\n'), 'Thrown away', P[23], [tessa], partial=True)
    b.msg('folder-junk', b.mb('g2', '[Gmail]/Spam'), text_plain('Cheap watches. This is junk.\n'), 'Special offer', P[24], [tessa], read=False)
    b.msg('folder-sent', g1_all, text_plain('Elküldött levél.\n', 'utf-8', '8bit'), 'Elküldve', bela, [P[25]], labels=[g1_sent])
    b.msg('folder-sent', g2_all, text_plain('A sent message.\n'), 'Sent', tessa, [P[26]], labels=[g2_sent])

    # --- odd ones ------------------------------------------------------------------------------------
    b.msg('no-subject', e1_inbox, text_plain('This message has no Subject header.\n'), '', P[27], [marta], omit=('subject',))
    b.msg('no-message-id', e2_inbox, text_plain('This message has no Message-ID header.\n'), 'No message id', P[28], [sam], msgid=None)
    b.msg('no-from', b.mb('e1', 'Drafts'), text_plain('A draft with no From header.\n'), 'Draft without sender', None, [P[29]], msgid=None,
          omit=('received',))
    b.msg('empty-body', g1_all, text_plain(''), 'Üres levél', P[0], [bela], labels=[g1_inbox])
    b.msg('empty-body', e2_inbox, text_plain(''), 'Empty message', P[1], [sam], partial=True)
    b.msg('unaccented-spelling', g2_all, text_plain('Hello Tessa,\n\nWritten without accents: arvizturo tukorfurogep.\n\nAlex\n'),
          'Arvizturo without accents', P[2], [tessa], labels=[g2_inbox])
    b.msg('uppercase-accents', e1_inbox, text_plain('CSUPA NAGYBETŰ: ÁRVÍZTŰRŐ TÜKÖRFÚRÓGÉP.\n', 'utf-8', '8bit'),
          'ÁRVÍZTŰRŐ TÜKÖRFÚRÓGÉP', P[3], [marta])
    big = b.blob(5 * 1024 * 1024, b'%PDF-1.4\n%invented fixture, five megabytes\n')
    b.msg('large-5mb', e1_inbox, mixed(text_plain('Hello Márta,\n\nThe scan is large, about five megabytes.\n\nCasey\n', 'utf-8', '8bit'),
                                       attachment(big, 'application/pdf', 'scan-large.pdf')),
          'Large scan attached', P[4], [marta])

    def cut_in_base64(stored):
        start = stored.index(b'Content-Transfer-Encoding: base64')
        return stored.index(b'\n\n', start) + 2 + 77 * 9 + 41       # nine whole lines, then 41 characters
    b.msg('broken-truncated-base64', g2_all, mixed(text_plain('Hello Tessa,\n\nThis file stops in the middle of the attachment.\n\nJordan\n'),
                                                   attachment(b.pdf(4000), 'application/pdf', 'cut-short.pdf')),
          'Truncated message', P[5], [tessa], labels=[g2_inbox], truncate=cut_in_base64)
    b.msg('missing-file', e2_inbox, text_plain('The index has this message and the file is gone.\n'), 'File is missing', P[6], [sam],
          missing=True, summary=False)

    # --- ordinary messages up to the size of the default build -------------------------------------------
    special = len(b.records)
    while len(b.records) < CORE_TOTAL:
        ordinary(b)
    return special


def ordinary(b):
    rng = b.rng
    places = [('g1', '[Gmail]/Összes levél', 38), ('g2', '[Gmail]/All Mail', 20), ('e1', 'Inbox', 14), ('e1', 'Sent Items', 4),
              ('e1', 'Deleted Items', 3), ('e1', 'Archive', 2), ('e1', 'Inbox/Számlák 2026', 2), ('e2', 'Inbox', 9),
              ('e2', 'Sent Items', 2), ('e2', 'Deleted Items', 1), ('e2', 'Archive', 1), ('g1', '[Gmail]/Spam', 2),
              ('g2', '[Gmail]/Spam', 1), ('g1', '[Gmail]/Kuka', 1)]
    key, path, _ = rng.choices(places, [w for _, _, w in places])[0]
    mbox = b.mb(key, path)
    acct = mbox.account
    owner = acct['owner']
    other = rng.choice(b.people)
    labels, sent = [], mbox.role == 'sent'
    if mbox.role == 'all':
        mine = [m for m in b.by_id.values() if m.source is mbox]
        r = rng.random()
        if r < 0.72:
            labels = [m for m in mine if m.role == 'inbox']
            extra = [m for m in mine if m.role is None and m.attrs in (A_PLAIN, A_IMPORTANT) and m.path != 'Munka']
            if rng.random() < 0.25:
                labels.append(rng.choice(extra))
        elif r < 0.85:
            labels = [m for m in mine if m.role == 'sent']
            sent = True
    frm, to = (owner, [other]) if sent else (other, [owner])
    cc = [rng.choice(b.people)] if rng.random() < 0.15 else []
    hungarian = rng.random() < (0.6 if key in ('g1', 'e1') else 0.2)
    charset = rng.choices(['utf-8', 'iso-8859-2', 'windows-1250'], [70, 15, 15])[0]
    sp = [p for p, (ps, _) in CORE_PROBES.items() if rng.random() < ps]
    bp = [p for p, (_, pb) in CORE_PROBES.items() if rng.random() < pb]
    vocab = HU if hungarian else EN
    words = [rng.choice(vocab) for _ in range(rng.randint(2, 5))] + sp
    rng.shuffle(words)
    subject = ' '.join(words)
    subject = subject[0].upper() + subject[1:]
    if rng.random() < 0.12:
        subject = rng.choice(['Re: ', 'RE: ', 'Fwd: ', 'FW: ', 'Re: Fwd: ']) + subject
    paras = b.body_text(hungarian, bp, (to[0][0] or 'there').split()[-1], frm[0].split()[-1] if frm[0] else 'Support')
    text = '\n\n'.join(paras) + '\n'
    shape = rng.choices(['plain', 'alternative', 'html', 'attach', 'cut', 'cut-inline'], [35, 35, 15, 7, 5, 3])[0]
    partial = shape in ('cut', 'cut-inline') or (shape != 'attach' and rng.random() < 0.55)
    pick_cte = lambda: rng.choice(['8bit', 'quoted-printable', 'base64']) if not text.isascii() else rng.choice(['7bit', '7bit', 'quoted-printable'])
    alt = lambda: multipart('alternative', [text_plain(text, charset, pick_cte()), html_part()], b.boundary())

    def html_part():
        html, visible = b.html_of(paras, charset)
        return text_html(html, visible, b.pick_words(visible), HIDDEN, charset, rng.choice(['quoted-printable', 'quoted-printable', 'base64']))
    if shape == 'plain':
        root = text_plain(text, charset, pick_cte())
    elif shape == 'alternative':
        root = alt()
    elif shape == 'html':
        root = html_part()
    elif shape == 'attach':
        root = multipart('mixed', [alt(), attachment(b.pdf(rng.randint(300, 4000)), 'application/pdf', 'document-%d.pdf' % rng.randint(100, 999))],
                         b.boundary())
    elif shape == 'cut':
        on_disk = acct['scheme'] == 'ews' or rng.random() < 0.5     # only Gmail leaves attachments on the server
        root = multipart('mixed', [alt(), attachment(b.pdf(rng.randint(300, 4000)), 'application/pdf', 'document-%d.pdf' % rng.randint(100, 999),
                                                     cut=True, on_disk=on_disk, order=rng.choice(['type-first', 'encoding-first']))], b.boundary())
    else:
        on_disk = acct['scheme'] == 'ews' or rng.random() < 0.5
        cid = 'img%d@fixture.example' % rng.randint(1000, 9999)
        root = multipart('alternative', [text_plain(text, charset, pick_cte()), multipart('related', [
            html_part(), attachment(b.png(rng.randint(200, 1500)), 'image/png', 'image%03d.png' % rng.randint(1, 99), disposition='inline',
                                    cid=cid, cut=True, on_disk=on_disk)], b.boundary())], b.boundary())
    b.msg('ordinary-' + shape, mbox, root, subject, frm, to, cc, labels=labels, read=sent or rng.random() < 0.45,
          flagged=rng.random() < 0.06, deleted=rng.random() < 0.03, partial=partial, tz=rng.choice([0, 0, 1, 2]),
          subject_hdr=subject_header(subject, charset if rng.random() < 0.5 else 'utf-8', rng.choice('bq')))


# ---------------------------------------------------------------------------------------
# Filler messages for load tests: plain text from the small vocabulary, streamed.


def fillers(b, n, index, probes, jsonl):
    rng = b.rng
    places = [(b.mb('g1', '[Gmail]/Összes levél'), 35), (b.mb('g2', '[Gmail]/All Mail'), 35), (b.mb('e1', 'Inbox'), 13),
              (b.mb('e2', 'Inbox'), 9), (b.mb('e1', 'Sent Items'), 3), (b.mb('e2', 'Sent Items'), 2), (b.mb('e1', 'Archive'), 3)]
    cum, total = [], 0
    for m, w in places:
        total += w
        cum.append(total)
    info = []
    for m, _ in places:
        a = m.account
        inbox = [x for x in b.by_id.values() if x.source is m and x.role == 'inbox']
        sent = [x for x in b.by_id.values() if x.source is m and x.role == 'sent']
        info.append((m, a, inbox[0] if inbox else None, sent[0] if sent else None,
                     {'name': a['owner'][0], 'address': a['owner'][1]}, a['scheme']))
    people = [{'name': p[0], 'address': p[1]} for p in b.people]
    headers = {}
    for p in b.people + [a['owner'] for a in b.accounts.values() if a['owner']]:
        headers[p[1]] = address_header(p)
    vocab = EN + HU
    nv = len(vocab)
    sprobes = [(p, ps) for p, (ps, _) in FILLER_PROBES.items() if ps]
    bprobes = [(p, pb) for p, (_, pb) in FILLER_PROBES.items()]
    keys = [(p, S.probe_keys(p)) for p in PROBES]
    rnd, randrange, choice = rng.random, rng.randrange, rng.choice
    conv = max(b.conv_next, 1000)
    span = 3 * 365 * 86400
    made = b.made_dirs
    out = b.out
    plist_tail = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                  '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0">\n<dict>\n\t<key>color</key>\n\t<string>000000</string>\n'
                  '\t<key>conversation-id</key>\n\t<integer>%d</integer>\n\t<key>date-last-viewed</key>\n\t<integer>0</integer>\n'
                  '\t<key>date-received</key>\n\t<integer>%d</integer>\n\t<key>flags</key>\n\t<integer>%d</integer>\n%s'
                  '\t<key>remote-id</key>\n\t<string>%s</string>\n</dict>\n</plist>\n')
    for i in range(n):
        rowid = FILLER_FIRST_ROWID + i
        x = rnd() * total
        k = 0
        while cum[k] < x:
            k += 1
        mbox, acct, inbox, sentl, owner, scheme = info[k]
        other = choice(people)
        is_sent = mbox.role == 'sent'
        labels = []
        if inbox is not None:
            r = rnd()
            if r < 0.8:
                labels = [inbox]
            elif r < 0.9:
                labels, is_sent = [sentl], True
        frm, to = (owner, other) if is_sent else (other, owner)
        words = [vocab[randrange(nv)] for _ in range(randrange(3, 7))]
        for p, ps in sprobes:
            if rnd() < ps:
                words.insert(randrange(len(words) + 1), p)
        subject = ' '.join(words)
        lines = []
        for _ in range(randrange(3, 9)):
            lines.append(' '.join([vocab[randrange(nv)] for _ in range(randrange(6, 13))]))
        for p, pb in bprobes:
            if rnd() < pb:
                j = randrange(len(lines))
                lines[j] = lines[j] + ' ' + p
        body = '\n'.join(lines) + '\n'
        date = T0 - randrange(3600, span)
        received = date + randrange(1, 40)
        read = is_sent or rnd() < 0.3
        flagged = rnd() < 0.01
        partial = rnd() < 0.58
        conv += 1
        mid = '<f%d.%08x@filler.example>' % (rowid, randrange(1 << 32))
        flags = S.make_flags(read, False, False, flagged, False, False, False, partial, 0)
        if scheme == 'imap':
            mbox.uid += 1
            remote = mbox.uid
        else:
            remote = base64.b64encode(rng.getrandbits(912).to_bytes(114, 'big')).decode()
        subj_h = subject if subject.isascii() else ew_b(subject)
        ascii_body = body.isascii()
        raw = ('From: %s\nTo: %s\nSubject: %s\nDate: %s\nMessage-ID: %s\nMIME-Version: 1.0\nContent-Type: text/plain; charset=%s\n'
               'Content-Transfer-Encoding: %s\n\n%s' % (headers[frm['address']], headers[to['address']], subj_h, date_header(date), mid,
                                                        'us-ascii' if ascii_body else 'utf-8', '7bit' if ascii_body else '8bit', body)).encode('utf-8')
        label_ids = [m.id for m in labels]
        lab = ''
        if inbox is not None:
            lab = '\t<key>gmail-label-ids</key>\n\t<array>\n%s\t</array>\n' % ''.join('\t\t<integer>%d</integer>\n' % x for x in label_ids) \
                if label_ids else '\t<key>gmail-label-ids</key>\n\t<array/>\n'
        rel = S.message_file(mbox.dir, acct['store_uuid'], rowid, partial)
        path = os.path.join(out, rel)
        d = os.path.dirname(path)
        if d not in made:
            os.makedirs(d, exist_ok=True)
            made.add(d)
        with open(path, 'wb') as f:
            f.write(b'%-10d\n' % len(raw) + raw + (plist_tail % (conv, received, flags, lab, remote)).encode())
        summary = ' '.join(body.split())[:1000] if scheme == 'ews' and rnd() < 0.5 else None
        rec = dict(
            rowid=rowid, case='filler', account=acct['uuid'], mailbox=mbox.path, mailbox_id=mbox.id, role=mbox.role,
            labels=[m.path for m in labels], roles=[r for r in [mbox.role] + [m.role for m in labels] if r],
            message_id=mid, in_reply_to=None, references=[], subject=subject, **{'from': frm}, to=[to], cc=[], date=received,
            date_sent=date, read=read, flagged=flagged, deleted=False, answered=False, forwarded=False, draft=False,
            junk=False, conversation=conv, partial=partial, file=rel, file_missing=False, broken=None, body_text=body,
            has_html=False, html_words=[], html_absent=[], calendar=None, attachments=[], summary=summary,
            size=len(raw) + raw.count(b'\n'), _flags=flags, _remote_id=remote, _label_ids=label_ids, _viewed=None)
        index.add(rec)
        fs, fb = S.folded(subject), S.folded(body)
        for word, key in keys:
            hits = S.probe_hits(key, fs, fb)
            if hits[0] or hits[1] or hits[2] or hits[3]:
                ps = probes[word]
                for name, hit in zip(('subject', 'body', 'subject_folded', 'body_folded'), hits):
                    if hit:
                        ps[name].append(rowid)
        for k2 in ('_flags', '_remote_id', '_label_ids', '_viewed'):
            del rec[k2]
        jsonl.write(json.dumps(rec, ensure_ascii=False))
        jsonl.write('\n')
    b.conv_next = conv


# ---------------------------------------------------------------------------------------


def build(out, scale=0, seed=1, quiet=False):
    t_start = time.time()
    if os.path.exists(out) and os.listdir(out):
        ours = {'expected.json', 'expected.json.tmp', S.MAIL_ROOT, S.ACCOUNTS_DB, S.ACCOUNTS_DB + '-wal', S.ACCOUNTS_DB + '-shm',
                S.STASH_DIR, S.FILLER_FILE}
        if not set(os.listdir(out)) <= ours:
            raise SystemExit('%s holds files that build.py did not make: not touching it' % out)
        shutil.rmtree(out)
    os.makedirs(out, exist_ok=True)
    b = Builder(out, seed)
    special = core(b)
    index = Index(os.path.join(out, S.INDEX_PATH))
    for m in b.by_id.values():
        index.add_mailbox(m.id, m.url, m.source.id if m.source else None)
    probes = {p: dict(word=p, subject=[], body=[], subject_folded=[], body_folded=[]) for p in PROBES}
    tail = [r for r in b.records if r['case'].startswith('ordinary-plain')][-WAL_TAIL:]
    tail_ids = {r['rowid'] for r in tail}
    for r in b.records:
        b.write(r)
        if r['rowid'] not in tail_ids:
            index.add(r)
    if scale:
        with open(os.path.join(out, S.FILLER_FILE), 'w', encoding='utf-8') as jsonl:
            fillers(b, scale, index, probes, jsonl)
    index.to_wal()
    for r in tail:
        index.add(r)
    index.close()
    b.write_skeleton()
    b.write_accounts_db()
    # a message file that the index does not know, as the real Outbox has them
    local = b.accounts['local']
    orphan = S.message_file(b.mb('local', 'Outbox').dir, local['store_uuid'], 17, False)
    raw = b'From: nobody@example.com\nSubject: Left behind\nMessage-ID: <orphan.1@fixture.example>\n\nA file without a row in the index.\n'
    b.put(orphan, S.emlx_bytes(raw, S.plist_for(S.make_flags(read=True), 1, T0 - 86400, '')))

    # ground truth
    texts = [(r['rowid'], S.folded(r['subject']), S.folded(r['_search_body'])) for r in b.records]
    for word in PROBES:
        key = S.probe_keys(word)
        for rowid, fs, fb in texts:
            for name, hit in zip(('subject', 'body', 'subject_folded', 'body_folded'), S.probe_hits(key, fs, fb)):
                if hit:
                    probes[word][name].append(rowid)
        for name in ('subject', 'body', 'subject_folded', 'body_folded'):
            probes[word][name].sort()
    cases, by_mid, by_conv = {}, {}, {}
    for r in b.records:
        cases.setdefault(r['case'], []).append(r['rowid'])
        if r['message_id']:
            by_mid.setdefault(r['message_id'], []).append(r['rowid'])
        by_conv.setdefault(r['conversation'], []).append(r)
    threads = []
    for conv, rs in sorted(by_conv.items()):
        mids = []
        for r in sorted(rs, key=lambda r: (r['date_sent'], r['rowid'])):
            if r['message_id'] not in mids:
                mids.append(r['message_id'])
        if len(mids) > 1:
            threads.append(dict(conversation=conv, message_ids=mids, rowids=sorted(r['rowid'] for r in rs),
                                accounts=sorted({r['account'] for r in rs})))
    expected = dict(
        version=1, seed=seed, scale=scale, mutations=0,
        paths=dict(mail_root=S.MAIL_ROOT, index=S.INDEX_PATH, accounts_db=S.ACCOUNTS_DB),
        accounts=[dict(uuid=a['uuid'], type=a['type'], scheme=a['scheme'], name=a['name'], user=a['user'],
                       dir='%s/%s' % (S.MAIL_ROOT, a['uuid']), store_uuid=a['store_uuid']) for a in b.accounts.values()],
        mailboxes=[dict(id=m.id, account=m.account['uuid'], path=m.path, url=m.url, role=m.role, label=m.kind == 'label',
                        source=m.source.path if m.source else None, attributes=m.attrs, dir=m.dir,
                        total=index.counts[m.id][0], unread=index.counts[m.id][1], deleted=index.counts[m.id][2])
                   for m in b.by_id.values()],
        messages=[public(r) for r in b.records],
        cases=cases,
        threads=threads,
        duplicates={mid: rows for mid, rows in by_mid.items() if len(rows) > 1},
        search=dict(match='case-insensitive substring of the subject (with its prefix) and of the body text; the '
                          '_folded lists also ignore accents', probes=[probes[p] for p in PROBES]),
        wal_rowids=sorted(tail_ids),
        orphan_files=[orphan],
        filler=dict(count=scale, first_rowid=FILLER_FIRST_ROWID, last_rowid=FILLER_FIRST_ROWID + scale - 1, file=S.FILLER_FILE) if scale else None,
        counts=dict(messages=len(b.records) + scale, special=special, core=len(b.records)),
    )
    S.save_expected(out, expected)
    if not quiet:
        print('built %d messages (%d special cases, %d ordinary, %d filler) in %.1f s: %s'
              % (len(b.records) + scale, special, len(b.records) - special, scale, time.time() - t_start, out))
    return expected


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', required=True, help='folder to build into; an earlier build in it is replaced')
    ap.add_argument('--scale', type=int, default=0, help='add this many plain filler messages (up to 200000)')
    ap.add_argument('--seed', type=int, default=1)
    args = ap.parse_args()
    if not 0 <= args.scale <= 700000:
        ap.error('--scale must be between 0 and 700000')
    build(os.path.abspath(args.out), args.scale, args.seed)
    S.finish(0)


if __name__ == '__main__':
    main()
