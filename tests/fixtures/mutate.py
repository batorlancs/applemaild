#!/usr/bin/env python3
"""Change a built folder the way Mail changes its store while it runs.

    python3 tests/fixtures/mutate.py --root tests/fixtures/out <action> ...

    add [--account A] [--mailbox PATH] [--subject S] [--body B] [--from 'Name <a@b>']
        [--partial] [--read] [--reply-to ROWID [--renumber]]     a new message arrives
    read ROWID | unread ROWID | flag ROWID | unflag ROWID | delete ROWID | undelete ROWID
    move ROWID MAILBOX [--renumber]      MAILBOX is a path in the message's account
    complete ROWID                       N.partial.emlx becomes N.emlx, attachments inside
    fetch-attachment ROWID [--part P]    a cut-out attachment appears in Attachments/
    expunge ROWID                        the row and the file go away

Every action writes the files first, then commits to the index through a connection of its
own and leaves the change in the WAL (no checkpoint), then brings expected.json up to date.
It prints one line of JSON saying what it did. check.py passes after every action.
"""

import argparse
import base64
import bisect
import email
import email.utils
import hashlib
import json
import os
import random
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storelib as S  # noqa: E402
import build as B  # noqa: E402

LISTS = ('subject', 'body', 'subject_folded', 'body_folded')


class Store:
    def __init__(self, root):
        self.root = root
        self.E = S.load_expected(root)
        self.conn = S.connect_wal(os.path.join(root, S.INDEX_PATH))
        self.conn.execute('BEGIN IMMEDIATE')
        self.accounts = {a['uuid']: a for a in self.E['accounts']}
        self.boxes = {m['id']: m for m in self.E['mailboxes']}
        self.touched = set()

    def done(self, result):
        for box_id in sorted(self.touched):
            total, unread, deleted = S.recount_mailbox(self.conn, box_id)
            self.boxes[box_id].update(total=total, unread=unread, deleted=deleted)
        self.conn.execute('COMMIT')
        S.close_wal(self.conn)
        self.E['mutations'] += 1
        S.save_expected(self.root, self.E)
        print(json.dumps(result, ensure_ascii=False))

    # -- lookups ---------------------------------------------------------------------------

    def message(self, rowid):
        for m in self.E['messages']:
            if m['rowid'] == rowid:
                return m
        f = self.E.get('filler')
        if f and f['first_rowid'] <= rowid <= f['last_rowid'] and rowid not in f.get('removed', []):
            with open(os.path.join(self.root, f['file']), encoding='utf-8') as fh:
                for line in fh:
                    if int(line[10:line.index(',')]) == rowid:
                        m = json.loads(line)
                        self.E['messages'].append(m)        # from now on expected.json holds this one
                        return m
        raise SystemExit('no message with rowid %d' % rowid)

    def account(self, name):
        for a in self.E['accounts']:
            if name in (a['uuid'], a['user'], a['name'], a['type']):
                return a
        raise SystemExit('no account %r (give a uuid, a user, a name or a type)' % name)

    def box(self, account, path):
        for m in self.E['mailboxes']:
            if m['account'] == account and m['path'] == S.nfc(path):
                return m
        raise SystemExit('no mailbox %r in account %s' % (path, account))

    def label_boxes(self, m):
        return [self.box(m['account'], p) for p in m['labels']]

    def touch(self, m):
        self.touched.add(m['mailbox_id'])
        self.touched.update(b['id'] for b in self.label_boxes(m))

    def flags(self, rowid):
        return self.conn.execute('SELECT flags FROM messages WHERE ROWID=?', (rowid,)).fetchone()[0]

    # -- files ------------------------------------------------------------------------------

    def path(self, rel):
        return os.path.join(self.root, rel)

    def rewrite_plist(self, m, remove=(), **changes):
        """Mail keeps the plist at the end of the file in step with the index."""
        if m['file'] is None:
            return
        raw, pl = S.read_emlx(self.path(m['file']))
        pl.update(changes)
        for key in remove:
            pl.pop(key, None)
        S.write_file(self.root, m['file'], S.emlx_bytes(raw, pl))

    def roles(self, m):
        m['role'] = self.boxes[m['mailbox_id']]['role']
        m['roles'] = [r for r in [m['role']] + [b['role'] for b in self.label_boxes(m)] if r]

    def set_flag_bits(self, m, flags):
        self.conn.execute('UPDATE messages SET flags=?, read=?, flagged=?, deleted=?, flag_color=? WHERE ROWID=?',
                          (flags, int(m['read']), int(m['flagged']), int(m['deleted']), int(m['flagged']), m['rowid']))
        self.rewrite_plist(m, flags=flags)
        self.touch(m)

    # -- actions ------------------------------------------------------------------------------

    def mark(self, action, rowid, key, value, bit):
        m = self.message(rowid)
        flags = self.flags(rowid)
        m[key] = value
        flags = flags | bit if value else flags & ~bit      # bit 7 is left alone, as on real rows that were read later
        self.set_flag_bits(m, flags)
        self.done({'action': action, 'rowid': rowid, key: value, 'flags': flags})

    def add(self, args):
        E = self.E
        a = self.account(args.account) if args.account else next(x for x in E['accounts'] if x['type'] == 'gmail')
        target = self.box(a['uuid'], args.mailbox or ('INBOX' if a['type'] == 'gmail' else 'Inbox'))
        store = self.box(a['uuid'], target['source']) if target['label'] else target
        labels = [target] if target['label'] else []
        rowid = self.conn.execute('SELECT coalesce(max(ROWID),0)+1 FROM messages').fetchone()[0]
        rng = random.Random(rowid)
        owner = {'name': '', 'address': a['user'] or 'nobody@example.com'}
        frm = {'name': 'Riley Arrival', 'address': 'riley.arrival@example.net'}
        if args.sender:
            name, addr = email.utils.parseaddr(args.sender)
            frm = {'name': name, 'address': addr}
        subject = args.subject if args.subject is not None else 'New message %d' % rowid
        body = args.body if args.body is not None else 'This message arrived while the server was running.\nIt mentions the lighthouse.\n'
        if body and not body.endswith('\n'):
            body += '\n'
        date = self.conn.execute('SELECT max(date_received) FROM messages').fetchone()[0] + 60
        mid = args.message_id or '<added.%d.%08x@arrival.example>' % (rowid, rng.getrandbits(32))
        conv = self.conn.execute('SELECT max(conversation_id)+1 FROM conversations').fetchone()[0]
        in_reply_to, references, renumbered = None, [], None
        if args.reply_to:
            parent = self.message(args.reply_to)
            in_reply_to = parent['message_id']
            references = parent['references'] + ([parent['message_id']] if parent['message_id'] else [])
            if args.subject is None:
                subject = 'Re: ' + S.split_subject(parent['subject'])[1]
            old = parent['conversation']
            if args.renumber:
                # Mail gives the whole conversation a new number when it files a reply
                renumbered = [r[0] for r in self.conn.execute('SELECT ROWID FROM messages WHERE conversation_id=?', (old,))]
                self.conn.execute('UPDATE messages SET conversation_id=? WHERE conversation_id=?', (conv, old))
                for r in renumbered:
                    x = self.message(r)
                    x['conversation'] = conv
                    self.rewrite_plist(x, **{'conversation-id': conv})
                for t in E['threads']:
                    if t['conversation'] == old:
                        t['conversation'] = conv
            else:
                conv = old
        hs = [(b'From', B.address_header((frm['name'], frm['address'])).encode()), (b'To', owner['address'].encode()),
              (b'Subject', B.subject_header(subject)), B.H('Date', B.date_header(date - 5)), B.H('Message-ID', mid)]
        if in_reply_to:
            hs.append(B.H('In-Reply-To', in_reply_to))
        if references:
            hs.append(B.H('References', '\n '.join(references)))
        hs.append(B.H('MIME-Version', '1.0'))
        part = B.text_plain(body, 'utf-8')
        raw = B.render(dict(part, h=hs + part['h']), True)
        if a['scheme'] == 'imap':
            remote = self.conn.execute("SELECT coalesce(max(remote_id),0)+1 FROM messages WHERE mailbox=? AND typeof(remote_id)='integer'",
                                       (store['id'],)).fetchone()[0]
        elif a['scheme'] == 'ews':
            remote = base64.b64encode(rng.getrandbits(912).to_bytes(114, 'big')).decode()
        else:
            remote = None
        flags = S.make_flags(read=args.read, partial=args.partial, junk=store['role'] == 'junk', draft=store['role'] == 'drafts')
        file = S.message_file(store['dir'], a['store_uuid'], rowid, args.partial)
        S.write_file(self.root, file, S.emlx_bytes(raw, S.plist_for(
            flags, conv, date, remote, [b['id'] for b in labels] if store['role'] == 'all' else None)))
        if args.late:
            os.rename(self.path(file), self.path(file) + '.late')
        c = self.conn
        prefix, rest = S.split_subject(subject)
        sid = self.find_or_add('subjects', 'subject', rest)
        gid = c.execute('INSERT INTO message_global_data (message_id, message_id_header) VALUES (?,?)',
                        (int.from_bytes(hashlib.sha256(mid.encode()).digest()[:8], 'big', signed=True), mid)).lastrowid
        if not c.execute('SELECT 1 FROM conversations WHERE conversation_id=?', (conv,)).fetchone():
            c.execute('INSERT INTO conversations (conversation_id) VALUES (?)', (conv,))
        c.execute(B.Index.MSG_SQL, (
            rowid, int.from_bytes(hashlib.sha256(mid.encode()).digest()[:8], 'big', signed=True), gid, remote, None,
            self.address(frm), prefix, sid, None, date - 5, date, store['id'], store['id'], flags, int(args.read), 0, 0,
            len(raw) + raw.count(b'\n'), conv, None, 0, None, rowid, None, date, 0, '000000', 0, -2, 2, 1 if prefix is None else 0, 0))
        c.execute('INSERT INTO recipients (message, address, type, position) VALUES (?,?,0,0)', (rowid, self.address(owner)))
        for b in labels:
            c.execute('INSERT INTO labels VALUES (?,?)', (rowid, b['id']))
        m = dict(
            rowid=rowid, case='added', account=a['uuid'], mailbox=store['path'], mailbox_id=store['id'], role=store['role'],
            labels=[b['path'] for b in labels], roles=[], message_id=mid, in_reply_to=in_reply_to, references=references,
            subject=subject, **{'from': frm}, to=[owner], cc=[], date=date, date_sent=date - 5, read=args.read, flagged=False,
            deleted=False, answered=False, forwarded=False, draft=store['role'] == 'drafts', junk=store['role'] == 'junk', conversation=conv,
            partial=args.partial,
            file=file, file_missing=False, broken=None, body_text=body, has_html=False, html_words=[], html_absent=[],
            calendar=None, attachments=[], summary=None, size=len(raw) + raw.count(b'\n'))
        self.roles(m)
        E['messages'].append(m)
        E['cases'].setdefault('added', []).append(rowid)
        E['counts']['messages'] += 1
        fs, fb = S.folded(subject), S.folded(body)
        for p in E['search']['probes']:
            for name, hit in zip(LISTS, S.probe_hits(S.probe_keys(p['word']), fs, fb)):
                if hit:
                    bisect.insort(p[name], rowid)
        if args.reply_to:
            self.rethread(conv)
        self.touch(m)
        self.done({'action': 'add', 'rowid': rowid, 'message_id': mid, 'mailbox': store['path'], 'labels': m['labels'],
                   'conversation': conv, 'renumbered': renumbered, 'file': file})

    def find_or_add(self, table, column, value):
        row = self.conn.execute('SELECT ROWID FROM %s WHERE %s=?' % (table, column), (value,)).fetchone()
        return row[0] if row else self.conn.execute('INSERT INTO %s (%s) VALUES (?)' % (table, column), (value,)).lastrowid

    def address(self, person):
        row = self.conn.execute('SELECT ROWID FROM addresses WHERE address=? AND comment=?', (person['address'], person['name'])).fetchone()
        return row[0] if row else self.conn.execute('INSERT INTO addresses (address, comment) VALUES (?,?)',
                                                    (person['address'].lower(), person['name'])).lastrowid

    def rethread(self, conv):
        """The entry of one conversation in expected.json's threads, from its messages."""
        E = self.E
        rows = [r[0] for r in self.conn.execute('SELECT ROWID FROM messages WHERE conversation_id=? ORDER BY ROWID', (conv,))]
        ms = sorted((self.message(r) for r in rows), key=lambda m: (m['date_sent'], m['rowid']))
        mids = []
        for m in ms:
            if m['message_id'] not in mids:
                mids.append(m['message_id'])
        E['threads'] = [t for t in E['threads'] if t['conversation'] != conv]
        if len(mids) > 1:
            E['threads'].append(dict(conversation=conv, message_ids=mids, rowids=rows, accounts=sorted({m['account'] for m in ms})))
            E['threads'].sort(key=lambda t: t['conversation'])

    def relocate(self, m, store, rowid):
        """Move the files of a message to another folder and, when rowid differs, another number."""
        a = self.accounts[m['account']]
        old_rowid = m['rowid']
        if m['file'] is not None:
            new = S.message_file(store['dir'], a['store_uuid'], rowid, m['partial'])
            os.makedirs(os.path.dirname(self.path(new)), exist_ok=True)
            os.rename(self.path(m['file']), self.path(new))
            m['file'] = new
        old_dir = S.data_dir(self.boxes[m['mailbox_id']]['dir'], a['store_uuid'], old_rowid) + '/Attachments/%d' % old_rowid
        if os.path.isdir(self.path(old_dir)):
            new_dir = S.data_dir(store['dir'], a['store_uuid'], rowid) + '/Attachments/%d' % rowid
            os.makedirs(os.path.dirname(self.path(new_dir)), exist_ok=True)
            os.rename(self.path(old_dir), self.path(new_dir))
        for att in m['attachments']:
            if att['on_disk']:
                att['path'] = S.attachment_file(store['dir'], a['store_uuid'], rowid, att['part'], att['disk_name'])
        for ext in ('eml', 'json'):
            stash = self.path('%s/%d.%s' % (S.STASH_DIR, old_rowid, ext))
            if rowid != old_rowid and os.path.exists(stash):
                os.rename(stash, self.path('%s/%d.%s' % (S.STASH_DIR, rowid, ext)))

    def renumber(self, m, rowid):
        """The message becomes a new row, as when Mail sees a move that another client made."""
        E, c, old = self.E, self.conn, m['rowid']
        cols = [r[1] for r in c.execute('PRAGMA table_info(messages)')]
        row = dict(zip(cols, c.execute('SELECT * FROM messages WHERE ROWID=?', (old,)).fetchone()))
        row.update(ROWID=rowid, searchable_message=rowid)
        c.execute('DELETE FROM messages WHERE ROWID=?', (old,))
        c.execute('INSERT INTO messages (%s) VALUES (%s)' % (','.join(cols), ','.join('?' * len(cols))), [row[k] for k in cols])
        c.execute('UPDATE recipients SET message=? WHERE message=?', (rowid, old))
        c.execute('UPDATE labels SET message_id=? WHERE message_id=?', (rowid, old))
        c.execute('UPDATE attachments SET message=? WHERE message=?', (rowid, old))
        m['rowid'] = rowid
        swap = lambda xs: sorted(rowid if x == old else x for x in xs)
        for k, v in E['cases'].items():
            if old in v:
                E['cases'][k] = swap(v)
        for t in E['threads']:
            if old in t['rowids']:
                t['rowids'] = swap(t['rowids'])
        for k, v in E['duplicates'].items():
            if old in v:
                E['duplicates'][k] = swap(v)
        for p in E['search']['probes']:
            for name in LISTS:
                i = bisect.bisect_left(p[name], old)
                if i < len(p[name]) and p[name][i] == old:
                    p[name] = swap(p[name])
        E['wal_rowids'] = swap(E['wal_rowids'])
        self.forget_filler(old)

    def forget_filler(self, rowid):
        f = self.E.get('filler')
        if f and f['first_rowid'] <= rowid <= f['last_rowid']:
            f.setdefault('removed', []).append(rowid)
            f['removed'].sort()

    def move(self, rowid, path, renumber):
        m = self.message(rowid)
        a = self.accounts[m['account']]
        target = self.box(m['account'], path)
        store = self.box(m['account'], target['source']) if target['label'] else target
        self.touch(m)
        new_rowid = self.conn.execute('SELECT max(ROWID)+1 FROM messages').fetchone()[0] if renumber else rowid
        remote = None
        if store['id'] != m['mailbox_id'] or renumber:
            self.relocate(m, store, new_rowid)
        if renumber:
            self.renumber(m, new_rowid)
        if store['id'] != m['mailbox_id']:
            if a['scheme'] == 'imap':
                remote = self.conn.execute("SELECT coalesce(max(remote_id),0)+1 FROM messages WHERE mailbox=? AND typeof(remote_id)='integer'",
                                           (store['id'],)).fetchone()[0]
                self.conn.execute('UPDATE messages SET remote_id=? WHERE ROWID=?', (remote, new_rowid))
            self.conn.execute('UPDATE messages SET mailbox=?, remote_mailbox=? WHERE ROWID=?', (store['id'], store['id'], new_rowid))
            m['mailbox'], m['mailbox_id'] = store['path'], store['id']
        # a Gmail message is under the label it was moved to and no other; in a real folder it has no labels
        self.conn.execute('DELETE FROM labels WHERE message_id=?', (new_rowid,))
        m['labels'] = [target['path']] if target['label'] else []
        if target['label']:
            self.conn.execute('INSERT INTO labels VALUES (?,?)', (new_rowid, target['id']))
        self.roles(m)
        junk = store['role'] == 'junk'
        flags = self.flags(new_rowid)
        flags = flags | S.F_JUNK if junk else flags & ~S.F_JUNK
        m['junk'] = junk
        self.conn.execute('UPDATE messages SET flags=? WHERE ROWID=?', (flags, new_rowid))
        changes = {'flags': flags}
        if remote is not None:
            changes['remote-id'] = str(remote)
        if a['type'] == 'gmail' and store['role'] == 'all':
            changes['gmail-label-ids'] = [target['id']] if target['label'] else []
        self.rewrite_plist(m, remove=() if store['role'] == 'all' else ('gmail-label-ids',), **changes)
        self.touch(m)
        self.done({'action': 'move', 'rowid': rowid, 'new_rowid': new_rowid, 'mailbox': m['mailbox'], 'labels': m['labels'], 'file': m['file']})

    def complete(self, rowid):
        m = self.message(rowid)
        if not m['partial'] or m['file'] is None:
            raise SystemExit('message %d is not a partial file' % rowid)
        a = self.accounts[m['account']]
        old = m['file']
        new = S.message_file(self.boxes[m['mailbox_id']]['dir'], a['store_uuid'], rowid, False)
        flags = self.flags(rowid) & ~S.F_PARTIAL
        raw, pl = S.read_emlx(self.path(old))
        pl['flags'] = flags
        stash = self.path('%s/%d.eml' % (S.STASH_DIR, rowid))
        if os.path.exists(stash):           # parts were cut out: the whole message replaces the stored one
            with open(stash, 'rb') as f:
                raw = f.read()
        S.write_file(self.root, new, S.emlx_bytes(raw, pl))
        os.remove(self.path(old))
        self.conn.execute('UPDATE messages SET flags=? WHERE ROWID=?', (flags, rowid))
        m['partial'], m['file'] = False, new
        for att in m['attachments']:
            if att['cut']:
                att.update(cut=False, in_file=True)
        inner = self.path('%s/%d.json' % (S.STASH_DIR, rowid))
        if os.path.exists(inner):           # a forwarded message is back in the file, and so is what it carries
            with open(inner, encoding='utf-8') as f:
                m['attachments'] += json.load(f)
            m['attachments'].sort(key=lambda x: [int(n) for n in x['part'].split('.')])
            os.remove(inner)
        self.done({'action': 'complete', 'rowid': rowid, 'file': new, 'flags': flags})

    def fetch_attachment(self, rowid, part):
        m = self.message(rowid)
        a = self.accounts[m['account']]
        wanted = [x for x in m['attachments'] if x['cut'] and not x['on_disk'] and part in (None, x['part'])]
        if not wanted:
            raise SystemExit('message %d has no cut-out attachment that is missing%s' % (rowid, ' at part ' + part if part else ''))
        with open(self.path('%s/%d.eml' % (S.STASH_DIR, rowid)), 'rb') as f:
            whole = email.message_from_bytes(f.read())
        parts = {}
        B_number(whole, '', parts)
        paths = []
        for att in wanted:
            p = parts[att['part']]
            data = p.get_payload(0).as_bytes() if att['mime'] == 'message/rfc822' else p.get_payload(decode=True)
            assert hashlib.sha256(data).hexdigest() == att['sha256']
            att['path'] = S.attachment_file(self.boxes[m['mailbox_id']]['dir'], a['store_uuid'], rowid, att['part'], att['disk_name'])
            att['on_disk'] = True
            S.write_file(self.root, att['path'], data)
            paths.append(att['path'])
        # the index only shows that the message was looked at
        viewed = self.conn.execute('SELECT max(date_received) FROM messages').fetchone()[0] + 30
        self.conn.execute('UPDATE messages SET date_last_viewed=? WHERE ROWID=?', (viewed, rowid))
        self.rewrite_plist(m, **{'date-last-viewed': viewed})
        self.done({'action': 'fetch-attachment', 'rowid': rowid, 'parts': [x['part'] for x in wanted], 'paths': paths})

    def expunge(self, rowid):
        m = self.message(rowid)
        E, c = self.E, self.conn
        a = self.accounts[m['account']]
        self.touch(m)
        row = c.execute('SELECT subject, global_message_id, summary FROM messages WHERE ROWID=?', (rowid,)).fetchone()
        c.execute('DELETE FROM messages WHERE ROWID=?', (rowid,))
        for table, col in (('recipients', 'message'), ('labels', 'message_id'), ('attachments', 'message')):
            c.execute('DELETE FROM %s WHERE %s=?' % (table, col), (rowid,))
        # what Mail's own triggers clear away
        c.execute('DELETE FROM subjects WHERE ROWID=? AND NOT EXISTS (SELECT 1 FROM messages WHERE subject=?)', (row[0], row[0]))
        c.execute('DELETE FROM message_global_data WHERE ROWID=? AND NOT EXISTS (SELECT 1 FROM messages WHERE global_message_id=?)', (row[1], row[1]))
        c.execute('DELETE FROM summaries WHERE ROWID=? AND NOT EXISTS (SELECT 1 FROM messages WHERE summary=?)', (row[2], row[2]))
        if m['file'] is not None:
            os.remove(self.path(m['file']))
        saved = S.data_dir(self.boxes[m['mailbox_id']]['dir'], a['store_uuid'], rowid) + '/Attachments/%d' % rowid
        shutil.rmtree(self.path(saved), ignore_errors=True)
        for ext in ('eml', 'json'):
            stash = self.path('%s/%d.%s' % (S.STASH_DIR, rowid, ext))
            if os.path.exists(stash):
                os.remove(stash)
        E['messages'] = [x for x in E['messages'] if x['rowid'] != rowid]
        self.forget_filler(rowid)
        E['counts']['messages'] -= 1
        for k in list(E['cases']):
            E['cases'][k] = [r for r in E['cases'][k] if r != rowid]
        for k in list(E['duplicates']):
            E['duplicates'][k] = [r for r in E['duplicates'][k] if r != rowid]
            if len(E['duplicates'][k]) < 2:
                del E['duplicates'][k]
        for p in E['search']['probes']:
            for name in LISTS:
                i = bisect.bisect_left(p[name], rowid)
                if i < len(p[name]) and p[name][i] == rowid:
                    del p[name][i]
        E['wal_rowids'] = [r for r in E['wal_rowids'] if r != rowid]
        self.rethread(m['conversation'])
        self.done({'action': 'expunge', 'rowid': rowid, 'message_id': m['message_id']})


def B_number(msg, prefix, out):
    """Part numbers of a parsed message, the same rule as build.number_parts."""
    if msg.get_content_maintype() == 'multipart' and msg.is_multipart():
        for i, p in enumerate(msg.get_payload(), 1):
            B_number(p, '%s.%d' % (prefix, i) if prefix else str(i), out)
    else:
        out[prefix or '1'] = msg


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', required=True)
    sub = ap.add_subparsers(dest='action', required=True)
    p = sub.add_parser('add')
    p.add_argument('--account', help='uuid, user, name or type (gmail, exchange); default: the first Gmail account')
    p.add_argument('--mailbox', help='path in that account; default INBOX or Inbox')
    p.add_argument('--subject')
    p.add_argument('--body')
    p.add_argument('--from', dest='sender')
    p.add_argument('--partial', action='store_true')
    p.add_argument('--message-id', help='the Message-ID header, with its angle brackets')
    p.add_argument('--late', action='store_true', help='the file gets .late at the end of its name, for the caller to take away: Mail lists a message before its text is there')
    p.add_argument('--read', action='store_true')
    p.add_argument('--reply-to', type=int)
    p.add_argument('--renumber', action='store_true', help='with --reply-to: the conversation gets a new number')
    for name in ('read', 'unread', 'flag', 'unflag', 'delete', 'undelete', 'complete', 'expunge'):
        sub.add_parser(name).add_argument('rowid', type=int)
    p = sub.add_parser('move')
    p.add_argument('rowid', type=int)
    p.add_argument('mailbox')
    p.add_argument('--renumber', action='store_true', help='the message gets a new rowid, as after a move made elsewhere')
    p = sub.add_parser('fetch-attachment')
    p.add_argument('rowid', type=int)
    p.add_argument('--part')
    args = ap.parse_args()
    s = Store(os.path.abspath(args.root))
    marks = {'read': ('read', True, S.F_READ), 'unread': ('read', False, S.F_READ), 'flag': ('flagged', True, S.F_FLAGGED),
             'unflag': ('flagged', False, S.F_FLAGGED), 'delete': ('deleted', True, S.F_DELETED), 'undelete': ('deleted', False, S.F_DELETED)}
    if args.action in marks:
        s.mark(args.action, args.rowid, *marks[args.action])
    elif args.action == 'add':
        s.add(args)
    elif args.action == 'move':
        s.move(args.rowid, args.mailbox, args.renumber)
    elif args.action == 'complete':
        s.complete(args.rowid)
    elif args.action == 'fetch-attachment':
        s.fetch_attachment(args.rowid, args.part)
    elif args.action == 'expunge':
        s.expunge(args.rowid)
    S.finish(0)


if __name__ == '__main__':
    main()
