"""What build.py and mutate.py share: the layout rules of Apple Mail's store.

Every rule here was measured on the real store (macOS 27.2, December 2026); see
README.md in this folder for the list. Nothing in this file reads real mail.
Works with Python 3.9 and later, standard library only.
"""

import json
import os
import plistlib
import re
import sqlite3
import sys
import unicodedata
import urllib.parse

# --------------------------------------------------------------------------------------
# Structure of Mail's index ("Envelope Index"), copied as structure only. Triggers are
# left out: the builder and mutate.py keep the mailbox counts themselves.

INDEX_TABLES = """
CREATE TABLE messages (ROWID INTEGER PRIMARY KEY AUTOINCREMENT,
message_id INTEGER NOT NULL DEFAULT 0,
global_message_id INTEGER NOT NULL,
remote_id INTEGER,
document_id TEXT COLLATE BINARY,
sender INTEGER,
subject_prefix TEXT COLLATE BINARY,
subject INTEGER NOT NULL,
summary INTEGER,
date_sent INTEGER,
date_received INTEGER,
mailbox INTEGER NOT NULL,
remote_mailbox INTEGER,
flags INTEGER NOT NULL DEFAULT 0,
read INTEGER NOT NULL DEFAULT 0,
flagged INTEGER NOT NULL DEFAULT 0,
deleted INTEGER NOT NULL DEFAULT 0,
size INTEGER NOT NULL DEFAULT 0,
conversation_id INTEGER NOT NULL DEFAULT 0,
date_last_viewed INTEGER,
list_id_hash INTEGER,
unsubscribe_type INTEGER,
searchable_message INTEGER,
brand_indicator INTEGER,
display_date INTEGER,
flag_color INTEGER,
color TEXT COLLATE BINARY,
type INTEGER,
fuzzy_ancestor INTEGER,
automated_conversation INTEGER DEFAULT 0,
root_status INTEGER DEFAULT -1, is_urgent INTEGER NOT NULL DEFAULT 0);
CREATE TABLE subjects (ROWID INTEGER PRIMARY KEY AUTOINCREMENT,
subject TEXT COLLATE RTRIM NOT NULL,
UNIQUE(subject) ON CONFLICT ABORT);
CREATE TABLE addresses (ROWID INTEGER PRIMARY KEY AUTOINCREMENT,
address TEXT COLLATE NOCASE NOT NULL,
comment TEXT COLLATE BINARY NOT NULL,
UNIQUE(address, comment) ON CONFLICT ABORT);
CREATE TABLE recipients (ROWID INTEGER PRIMARY KEY,
message INTEGER NOT NULL,
address INTEGER NOT NULL,
type INTEGER,
position INTEGER,
UNIQUE(message, type, position) ON CONFLICT ABORT);
CREATE TABLE summaries (ROWID INTEGER PRIMARY KEY AUTOINCREMENT,
summary TEXT COLLATE RTRIM NOT NULL,
UNIQUE(summary) ON CONFLICT ABORT);
CREATE TABLE mailboxes (ROWID INTEGER PRIMARY KEY AUTOINCREMENT,
url TEXT COLLATE BINARY NOT NULL,
total_count INTEGER NOT NULL DEFAULT 0,
unread_count INTEGER NOT NULL DEFAULT 0,
deleted_count INTEGER NOT NULL DEFAULT 0,
unseen_count INTEGER NOT NULL DEFAULT 0,
unread_count_adjusted_for_duplicates INTEGER NOT NULL DEFAULT 0,
change_identifier TEXT COLLATE BINARY,
source INTEGER,
alleged_change_identifier TEXT COLLATE BINARY,
UNIQUE(url) ON CONFLICT ABORT);
CREATE TABLE labels (message_id INTEGER REFERENCES messages(ROWID) ON DELETE CASCADE, mailbox_id INTEGER REFERENCES mailboxes(ROWID) ON DELETE CASCADE, PRIMARY KEY(message_id, mailbox_id)) WITHOUT ROWID;
CREATE TABLE attachments (ROWID INTEGER PRIMARY KEY AUTOINCREMENT,
message INTEGER NOT NULL REFERENCES messages(ROWID) ON DELETE CASCADE,
attachment_id TEXT COLLATE BINARY,
name TEXT COLLATE BINARY,
UNIQUE(message, attachment_id) ON CONFLICT ABORT);
CREATE TABLE message_global_data (ROWID INTEGER PRIMARY KEY AUTOINCREMENT,
message_id INTEGER,
follow_up_start_date INTEGER,
follow_up_end_date INTEGER,
follow_up_jsonstringformodelevaluationforsuggestions TEXT COLLATE BINARY,
read_later_date INTEGER,
send_later_date INTEGER,
validation_state INTEGER NOT NULL DEFAULT 0,
model_category INTEGER,
model_subcategory INTEGER,
category_model_version INTEGER,
category_is_temporary INTEGER,
model_analytics TEXT COLLATE BINARY,
model_high_impact INTEGER NOT NULL DEFAULT 0,
generated_summary INTEGER,
urgent INTEGER, message_id_header TEXT COLLATE BINARY, due_by INTEGER,
UNIQUE(message_id) ON CONFLICT ABORT);
CREATE TABLE conversations (conversation_id INTEGER PRIMARY KEY AUTOINCREMENT,
flags INTEGER NOT NULL DEFAULT 0,
sync_key TEXT COLLATE BINARY);
"""

INDEX_INDEXES = """
CREATE INDEX messages_message_id_mailbox_index ON messages(message_id, mailbox);
CREATE INDEX messages_global_message_id_mailbox_index ON messages(global_message_id, mailbox);
CREATE INDEX messages_document_id_index ON messages(document_id);
CREATE INDEX messages_sender_index ON messages(sender);
CREATE INDEX messages_subject_index ON messages(subject);
CREATE INDEX messages_summary_index ON messages(summary);
CREATE INDEX messages_date_received_index ON messages(date_received);
CREATE INDEX messages_mailbox_date_received_index ON messages(mailbox, date_received);
CREATE INDEX messages_mailbox_display_date_index ON messages(mailbox, display_date);
CREATE INDEX messages_mailbox_conversation_id_date_received_deleted_index ON messages(mailbox, conversation_id, date_received, deleted);
CREATE INDEX messages_remote_mailbox_remote_id_index ON messages(remote_mailbox, remote_id);
CREATE INDEX messages_flagged_index ON messages(flagged);
CREATE INDEX messages_deleted_date_received_index ON messages(deleted, date_received);
CREATE INDEX messages_conversation_id_mailbox_read_date_received_deleted_index ON messages(conversation_id, mailbox, read, date_received, deleted);
CREATE INDEX messages_date_last_viewed_index ON messages(date_last_viewed);
CREATE INDEX messages_list_id_hash_index ON messages(list_id_hash);
CREATE INDEX messages_brand_indicator_index ON messages(brand_indicator);
CREATE INDEX messages_conversation_id_mailbox_flagged_deleted_index ON messages(conversation_id, mailbox, flagged, deleted);
CREATE INDEX messages_conversation_id_mailbox_deleted_index ON messages(conversation_id, mailbox, deleted);
CREATE INDEX messages_conversation_id_mailbox_sender_date_received_deleted_index ON messages(conversation_id, mailbox, sender, date_received, deleted);
CREATE INDEX messages_conversation_id_mailbox_flags_deleted_index ON messages(conversation_id, mailbox, flags, deleted);
CREATE INDEX messages_read_deleted_global_message_id_mailbox_read0_deleted0_index ON messages(read, deleted, global_message_id, mailbox) WHERE (read = 0 AND deleted = 0);
CREATE INDEX messages_type_index ON messages(type);
CREATE INDEX messages_conversation_id_index ON messages(conversation_id);
CREATE INDEX messages_fuzzy_ancestor_index ON messages(fuzzy_ancestor);
CREATE INDEX messages_subject_fuzzy_ancestor_index ON messages(subject, fuzzy_ancestor);
CREATE INDEX messages_sender_subject_automated_conversation_index ON messages(sender, subject, automated_conversation);
CREATE INDEX messages_root_status_index ON messages(root_status);
CREATE INDEX messages_deleted_mailbox_index ON messages(deleted, mailbox);
CREATE INDEX messages_deleted_index ON messages(deleted);
CREATE INDEX messages_flag_color_index ON messages(flag_color);
CREATE INDEX messages_mailbox_is_urgent_display_date_index ON messages(mailbox, is_urgent, display_date);
CREATE INDEX messages_is_urgent_deleted_conversation_id_is_urgent_1_deleted_0_index ON messages(is_urgent, deleted, conversation_id) WHERE (is_urgent = 1 AND deleted = 0);
CREATE INDEX messages_searchable_message_deleted_date_received_index ON messages(searchable_message, deleted, date_received);
CREATE INDEX recipients_message_position_type_address_index ON recipients(message, position, type, address);
CREATE INDEX recipients_address_index ON recipients(address);
CREATE INDEX mailboxes_source_index ON mailboxes(source);
CREATE INDEX labels_mailbox_id_index on labels(mailbox_id);
CREATE INDEX attachments_message_name_index ON attachments(message, name);
CREATE INDEX attachments_message_attachment_id_index ON attachments(message, attachment_id);
CREATE INDEX message_global_data_follow_up_start_date_index ON message_global_data(follow_up_start_date);
CREATE INDEX message_global_data_follow_up_end_date_index ON message_global_data(follow_up_end_date);
CREATE INDEX message_global_data_follow_up_jsonstringformodelevaluationforsuggestions_index ON message_global_data(follow_up_jsonstringformodelevaluationforsuggestions);
CREATE INDEX message_global_data_read_later_date_index ON message_global_data(read_later_date);
CREATE INDEX message_global_data_send_later_date_index ON message_global_data(send_later_date);
CREATE INDEX message_global_data_model_category_index ON message_global_data(model_category);
CREATE INDEX message_global_data_category_model_version_model_category_index ON message_global_data(category_model_version, model_category);
CREATE INDEX message_global_data_validation_state_equals_zero_index ON message_global_data(validation_state) WHERE validation_state = 0;
CREATE INDEX conversations_flags_index ON conversations(flags);
"""

# Structure of ~/Library/Accounts/Accounts4.sqlite: the two tables that name an account.
ACCOUNTS_SCHEMA = """
CREATE TABLE ZACCOUNT ( Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER, Z_OPT INTEGER, ZACTIVE INTEGER, ZAUTHENTICATED INTEGER, ZSUPPORTSAUTHENTICATION INTEGER, ZVISIBLE INTEGER, ZWARMINGUP INTEGER, ZACCOUNTTYPE INTEGER, ZPARENTACCOUNT INTEGER, ZDATE TIMESTAMP, ZLASTCREDENTIALRENEWALREJECTIONDATE TIMESTAMP, ZACCOUNTDESCRIPTION VARCHAR, ZAUTHENTICATIONTYPE VARCHAR, ZCREDENTIALTYPE VARCHAR, ZIDENTIFIER VARCHAR, ZMODIFICATIONID VARCHAR, ZOWNINGBUNDLEID VARCHAR, ZUSERNAME VARCHAR, ZDATACLASSPROPERTIES BLOB );
CREATE INDEX ZACCOUNT_ZACCOUNTTYPE_INDEX ON ZACCOUNT (ZACCOUNTTYPE);
CREATE INDEX ZACCOUNT_ZPARENTACCOUNT_INDEX ON ZACCOUNT (ZPARENTACCOUNT);
CREATE TABLE ZACCOUNTTYPE ( Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER, Z_OPT INTEGER, ZOBSOLETE INTEGER, ZSUPPORTSAUTHENTICATION INTEGER, ZSUPPORTSMULTIPLEACCOUNTS INTEGER, ZVISIBILITY INTEGER, ZACCOUNTTYPEDESCRIPTION VARCHAR, ZCREDENTIALPROTECTIONPOLICY VARCHAR, ZCREDENTIALTYPE VARCHAR, ZIDENTIFIER VARCHAR, ZOWNINGBUNDLEID VARCHAR );
"""

MAIL_ROOT = 'V10'
INDEX_PATH = 'V10/MailData/Envelope Index'
ACCOUNTS_DB = 'Accounts4.sqlite'
STASH_DIR = 'stash'          # whole messages kept for mutate.py; not part of Mail's layout
FILLER_FILE = 'filler.jsonl'

# --------------------------------------------------------------------------------------
# Paths


def nfc(s):
    return unicodedata.normalize('NFC', s)


def nfd(s):
    return unicodedata.normalize('NFD', s)


def digit_dirs(rowid):
    """The folders between Data and Messages: the digits of rowid // 1000, last digit first.

    123456 -> ['3', '2', '1'], 21005 -> ['1', '2'], 999 -> [].
    """
    q = rowid // 1000
    return list(reversed(str(q))) if q else []


def mailbox_url(scheme, account, path):
    """imap://<account uuid>/<percent-encoded path>; non-ASCII is encoded from its NFD form."""
    return '%s://%s/%s' % (scheme, account, '/'.join(urllib.parse.quote(nfd(seg), safe='') for seg in path.split('/')))


def mailbox_dir(account, path):
    """V10/<account uuid>/A.mbox/B.mbox for the mailbox path A/B. Names on disk are NFD."""
    return '/'.join([MAIL_ROOT, account] + [nfd(seg) + '.mbox' for seg in path.split('/')])


def data_dir(mbox_dir, store_uuid, rowid):
    return '/'.join([mbox_dir, store_uuid, 'Data'] + digit_dirs(rowid))


def message_file(mbox_dir, store_uuid, rowid, partial):
    return '%s/Messages/%d%s.emlx' % (data_dir(mbox_dir, store_uuid, rowid), rowid, '.partial' if partial else '')


def attachment_file(mbox_dir, store_uuid, rowid, part, disk_name):
    return '%s/Attachments/%d/%s/%s' % (data_dir(mbox_dir, store_uuid, rowid), rowid, part, nfd(disk_name))


# --------------------------------------------------------------------------------------
# emlx: "<byte count padded to 10 characters>\n", the message, then a plist with the flags.


def plist_for(flags, conversation, date_received, remote_id, label_ids=None, date_last_viewed=0, color='000000'):
    d = {'conversation-id': conversation, 'date-last-viewed': date_last_viewed or 0,
         'date-received': date_received, 'flags': flags, 'remote-id': str(remote_id)}
    if color is not None:
        d['color'] = color
    if label_ids is not None:
        d['gmail-label-ids'] = sorted(label_ids)
    return d


def emlx_bytes(message, plist):
    return b'%-10d\n' % len(message) + message + plistlib.dumps(plist, fmt=plistlib.FMT_XML, sort_keys=True)


def read_emlx(path):
    """-> (message bytes, plist dict)."""
    with open(path, 'rb') as f:
        raw = f.read()
    nl = raw.index(b'\n')
    count = int(raw[:nl])
    return raw[nl + 1:nl + 1 + count], plistlib.loads(raw[nl + 1 + count:])


# --------------------------------------------------------------------------------------
# messages.flags. Bits as measured: 0 read, 1 deleted, 2 answered, 4 flagged, 6 draft,
# 7 set on most unread rows, 8 forwarded, 10-15 number of rows in `attachments` (63 when
# there are none), 16-17 set on nearly all rows, 24 junk, 33 set on nearly all rows,
# 34 set when the file is a .partial.emlx.

F_READ, F_DELETED, F_ANSWERED, F_FLAGGED, F_DRAFT, F_BIT7, F_FORWARDED = 1, 2, 4, 16, 64, 128, 256
F_JUNK, F_BIT33, F_PARTIAL = 1 << 24, 1 << 33, 1 << 34


def make_flags(read=False, deleted=False, answered=False, flagged=False, draft=False, forwarded=False,
               junk=False, partial=False, index_attachments=0):
    f = 3 << 16 | F_BIT33
    f |= (index_attachments if 0 < index_attachments < 63 else 63) << 10
    if read:
        f |= F_READ
    else:
        f |= F_BIT7
    if deleted:
        f |= F_DELETED
    if answered:
        f |= F_ANSWERED
    if flagged:
        f |= F_FLAGGED
    if draft:
        f |= F_DRAFT
    if forwarded:
        f |= F_FORWARDED
    if junk:
        f |= F_JUNK
    if partial:
        f |= F_PARTIAL
    return f


_PREFIX = re.compile(r'^((?:(?:re|fwd|fw|aw|wg|vá|válasz|továbbítás)\s*:\s*)+)', re.I)


def split_subject(subject):
    """-> (subject_prefix or None, rest). Mail keeps 'Re: ' and the like out of `subjects`."""
    m = _PREFIX.match(subject)
    if not m:
        return None, subject.rstrip()
    return m.group(1), subject[m.end():].rstrip()


# --------------------------------------------------------------------------------------
# The index, written the way Mail leaves it: WAL mode, committed, not checkpointed.


def connect_wal(path):
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA wal_autocheckpoint=0')
    conn.execute('PRAGMA synchronous=NORMAL')
    if hasattr(conn, 'setconfig'):      # Python 3.12 and later
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    return conn


_open = []


def close_wal(conn):
    """Close without a checkpoint, so the change stays in "Envelope Index-wal"."""
    if hasattr(conn, 'setconfig'):
        conn.close()
    else:
        _open.append(conn)      # never closed: finish() leaves the process without closing it


def finish(code=0):
    """End the program. Before Python 3.12 a connection cannot be told to skip the checkpoint
    when it closes, so the process leaves without closing it."""
    sys.stdout.flush()
    sys.stderr.flush()
    if _open:
        os._exit(code)
    sys.exit(code)


def recount_mailbox(conn, mailbox_id):
    """Set the counts of one mailbox the way Mail's triggers keep them: total counts every
    row, unread is not read and not deleted, unseen is not read. A Gmail label counts the
    messages that carry it."""
    source = conn.execute('SELECT source FROM mailboxes WHERE ROWID=?', (mailbox_id,)).fetchone()[0]
    if source is None:
        q = 'FROM messages m WHERE m.mailbox=?'
    else:
        q = 'FROM labels l JOIN messages m ON m.ROWID=l.message_id WHERE l.mailbox_id=?'
    total, unread, deleted, unseen = conn.execute(
        'SELECT count(*), coalesce(sum(m.read=0 AND m.deleted=0),0), coalesce(sum(m.deleted=1),0), '
        'coalesce(sum(m.read=0),0) ' + q, (mailbox_id,)).fetchone()
    conn.execute('UPDATE mailboxes SET total_count=?, unread_count=?, deleted_count=?, unseen_count=?, '
                 'unread_count_adjusted_for_duplicates=? WHERE ROWID=?', (total, unread, deleted, unseen, unread, mailbox_id))
    return total, unread, deleted


# --------------------------------------------------------------------------------------
# Search probes


_FOLD = {}
for _cp in range(0xC0, 0x250):
    _d = unicodedata.normalize('NFD', chr(_cp))
    if len(_d) > 1 and unicodedata.category(_d[1]) == 'Mn':
        _FOLD[_cp] = _d[0]


def fold_case(text):
    return text.lower()


def fold_accents(text):
    """Lower case and without accents: 'ÁRVÍZTŰRŐ' -> 'arvizturo'."""
    text = text.lower()
    return text if text.isascii() else text.translate(_FOLD)


def probe_keys(word):
    return fold_case(word), fold_accents(word)


def folded(text):
    """-> (lower case, lower case without accents): what a probe is looked for in."""
    low = text.lower()
    return low, (low if low.isascii() else low.translate(_FOLD))


def probe_hits(keys, subject, body):
    """keys from probe_keys, subject and body from folded()
    -> (in subject, in body, in subject without accents, in body without accents)."""
    return keys[0] in subject[0], keys[0] in body[0], keys[1] in subject[1], keys[1] in body[1]


# --------------------------------------------------------------------------------------
# expected.json


def load_expected(root):
    with open(os.path.join(root, 'expected.json'), encoding='utf-8') as f:
        return json.load(f)


def save_expected(root, expected):
    tmp = os.path.join(root, 'expected.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(expected, f, ensure_ascii=False, indent=1)
        f.write('\n')
    os.replace(tmp, os.path.join(root, 'expected.json'))


def write_file(root, rel, data):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
