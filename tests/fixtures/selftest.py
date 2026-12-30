#!/usr/bin/env python3
"""Test the fixture tools themselves: build, check, every mutate action, check after each.

    python3 tests/fixtures/selftest.py

Builds into a temporary folder, so tests/fixtures/out is left alone.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def run(script, *args):
    p = subprocess.run([sys.executable, os.path.join(HERE, script)] + [str(a) for a in args], capture_output=True, text=True)
    if p.returncode != 0:
        raise AssertionError('%s %s failed:\n%s%s' % (script, ' '.join(str(a) for a in args), p.stdout[-4000:], p.stderr[-4000:]))
    return p.stdout


class Fixture(unittest.TestCase):
    scale = 0

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = os.path.join(cls.tmp.name, 'out')
        run('build.py', '--out', cls.root, '--scale', cls.scale)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def expected(self):
        with open(os.path.join(self.root, 'expected.json'), encoding='utf-8') as f:
            return json.load(f)

    def message(self, rowid):
        return next(m for m in self.expected()['messages'] if m['rowid'] == rowid)

    def case(self, name, i=0):
        return self.expected()['cases'][name][i]

    def mutate(self, *args):
        out = json.loads(run('mutate.py', '--root', self.root, *args))
        run('check.py', '--root', self.root, '--fresh', '--quiet')
        return out

    def box(self, account, path):
        return next(b for b in self.expected()['mailboxes'] if b['account'] == account and b['path'] == path)

    def test_00_fresh_build_passes(self):
        run('check.py', '--root', self.root, '--fresh', '--quiet')

    def test_01_same_seed_same_build(self):
        other = os.path.join(self.tmp.name, 'again')
        run('build.py', '--out', other, '--scale', self.scale)
        with open(os.path.join(other, 'expected.json'), 'rb') as f:
            again = f.read()
        with open(os.path.join(self.root, 'expected.json'), 'rb') as f:
            self.assertEqual(f.read(), again)
        for dp, _, fns in os.walk(os.path.join(self.root, 'V10')):
            for fn in fns:
                if fn.startswith('Envelope Index'):
                    continue
                a = os.path.join(dp, fn)
                with open(a, 'rb') as f, open(os.path.join(other, os.path.relpath(a, self.root)), 'rb') as g:
                    self.assertEqual(f.read(), g.read(), a)

    def test_02_other_seed_other_build(self):
        other = os.path.join(self.tmp.name, 'seed2')
        run('build.py', '--out', other, '--seed', 2)
        run('check.py', '--root', other, '--fresh', '--quiet')
        with open(os.path.join(other, 'expected.json'), encoding='utf-8') as f:
            self.assertNotEqual(json.load(f)['accounts'][0]['uuid'], self.expected()['accounts'][0]['uuid'])

    def test_10_read_unread(self):
        rowid = self.case('unread')
        inbox = self.box(self.message(rowid)['account'], 'Inbox')
        self.mutate('read', rowid)
        self.assertTrue(self.message(rowid)['read'])
        self.assertEqual(self.box(inbox['account'], 'Inbox')['unread'], inbox['unread'] - 1)
        self.mutate('unread', rowid)
        self.assertEqual(self.box(inbox['account'], 'Inbox')['unread'], inbox['unread'])

    def test_11_flag_delete(self):
        rowid = self.case('plain-ascii-7bit')
        self.mutate('flag', rowid)
        self.assertTrue(self.message(rowid)['flagged'])
        self.mutate('unflag', rowid)
        self.mutate('delete', rowid)
        self.assertTrue(self.message(rowid)['deleted'])
        self.mutate('undelete', rowid)

    def test_12_add(self):
        before = self.expected()
        out = self.mutate('add')
        after = self.expected()
        self.assertEqual(after['counts']['messages'], before['counts']['messages'] + 1)
        m = self.message(out['rowid'])
        self.assertEqual(m['labels'], ['INBOX'])
        probe = next(p for p in after['search']['probes'] if p['word'] == 'lighthouse')
        self.assertIn(out['rowid'], probe['body'])
        out = self.mutate('add', '--account', 'exchange', '--mailbox', 'Inbox', '--subject', 'Árvíztűrő új levél', '--body', 'Tükörfúrógép.',
                          '--from', 'Valaki Más <valaki.mas@example.com>', '--partial', '--read')
        m = self.message(out['rowid'])
        self.assertTrue(m['partial'] and m['read'])
        self.assertIn(out['rowid'], next(p for p in self.expected()['search']['probes'] if p['word'] == 'arvizturo')['subject_folded'])

    def test_13_reply_renumbers_the_conversation(self):
        first = self.case('thread-gmail')
        old = self.message(first)['conversation']
        out = self.mutate('add', '--account', self.message(first)['account'], '--reply-to', first, '--renumber')
        self.assertNotEqual(out['conversation'], old)
        self.assertEqual(self.message(first)['conversation'], out['conversation'])
        thread = next(t for t in self.expected()['threads'] if t['conversation'] == out['conversation'])
        self.assertIn(out['rowid'], thread['rowids'])
        self.assertEqual(len(thread['message_ids']), 5)

    def test_14_move_exchange(self):
        rowid = self.case('attachment-in-file-and-beside')
        out = self.mutate('move', rowid, 'Archive')
        m = self.message(rowid)
        self.assertEqual((m['mailbox'], m['role']), ('Archive', 'archive'))
        self.assertIn('/Archive.mbox/', m['attachments'][0]['path'])
        out = self.mutate('move', rowid, 'Inbox/Számlák 2026', '--renumber')
        self.assertNotEqual(out['new_rowid'], rowid)
        self.assertEqual(self.message(out['new_rowid'])['mailbox'], 'Inbox/Számlák 2026')

    def test_15_move_gmail(self):
        rowid = self.case('gmail-three-labels')
        self.mutate('move', rowid, 'Számlák')
        self.assertEqual(self.message(rowid)['labels'], ['Számlák'])
        self.mutate('move', rowid, '[Gmail]/Kuka')
        m = self.message(rowid)
        self.assertEqual((m['mailbox'], m['role'], m['labels']), ('[Gmail]/Kuka', 'trash', []))
        self.mutate('move', rowid, 'INBOX')
        m = self.message(rowid)
        self.assertEqual((m['role'], m['labels']), ('all', ['INBOX']))
        self.mutate('move', rowid, '[Gmail]/Összes levél')
        self.assertEqual(self.message(rowid)['labels'], [])
        out = self.mutate('move', self.case('partial-cut-some-on-disk'), '[Gmail]/Spam', '--renumber')
        self.assertTrue(self.message(out['new_rowid'])['junk'])

    def test_16_complete(self):
        rowid = self.case('partial-nothing-cut')
        out = self.mutate('complete', rowid)
        self.assertTrue(out['file'].endswith('/%d.emlx' % rowid))
        rowid = self.case('partial-cut-not-on-disk')
        self.mutate('complete', rowid)
        a = self.message(rowid)['attachments'][0]
        self.assertEqual((a['cut'], a['in_file'], a['on_disk']), (False, True, False))
        self.mutate('complete', self.case('nested-dotted-parts'))
        self.mutate('complete', self.case('forwarded-message-cut'))

    def test_17_fetch_attachment(self):
        rowid = self.case('nested-gmail-inline-images')
        out = self.mutate('fetch-attachment', rowid)
        self.assertEqual(out['parts'], ['2.3'])
        self.assertTrue(all(a['on_disk'] for a in self.message(rowid)['attachments']))
        cut = [m for m in self.expected()['messages'] if m['case'] == 'thread-two-accounts' and any(a['cut'] for a in m['attachments'])]
        out = self.mutate('fetch-attachment', cut[0]['rowid'], '--part', '2')
        self.assertTrue(os.path.isfile(os.path.join(self.root, out['paths'][0])))

    def test_18_expunge(self):
        before = self.expected()
        dup = sorted(before['duplicates'].items())[0]
        self.mutate('expunge', dup[1][0])
        after = self.expected()
        self.assertNotIn(dup[0], after['duplicates'])
        self.assertEqual(after['counts']['messages'], before['counts']['messages'] - 1)
        self.mutate('expunge', self.case('large-5mb'))
        self.mutate('expunge', self.case('missing-file'))
        self.mutate('expunge', before['wal_rowids'][0])


class Scaled(Fixture):
    """The same with filler messages, and the actions on a filler message."""
    scale = 3000

    def test_20_filler(self):
        e = self.expected()
        first = e['filler']['first_rowid']
        self.mutate('read', first + 5)
        self.assertTrue(self.message(first + 5)['read'])
        self.mutate('flag', first + 6)
        account = self.filler_account(first + 7)
        trash = next(x['path'] for x in e['mailboxes'] if x['account'] == account and x['role'] == 'trash')
        out = self.mutate('move', first + 7, trash, '--renumber')
        self.assertGreater(out['new_rowid'], e['filler']['last_rowid'])
        self.mutate('expunge', first + 8)
        self.assertEqual(self.expected()['filler']['removed'], [first + 7, first + 8])
        self.mutate('add', '--reply-to', first + 9)

    def filler_account(self, rowid):
        with open(os.path.join(self.root, self.expected()['filler']['file']), encoding='utf-8') as f:
            for line in f:
                m = json.loads(line)
                if m['rowid'] == rowid:
                    return m['account']


if __name__ == '__main__':
    unittest.main(verbosity=1)
