from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


class Problem(ValueError):
    def __init__(self, code, handover_detail, lane_status=422):
        super().__init__(handover_detail)
        self.code = code
        self.status = lane_status


def as_object(lease_window_value, what):
    if not isinstance(lease_window_value, dict):
        raise Problem('object_required', f'{what} must be an object')
    return lease_window_value


def key(lease_window_value, renewal_name, bound=120):
    if not isinstance(lease_window_value, str) or not lease_window_value.strip() or len(lease_window_value) > bound:
        raise Problem('invalid_text', f'{renewal_name} must be a non-empty string of at most {bound} characters')
    return lease_window_value.strip()


def whole(lease_window_value, renewal_name, low=0, high=9_007_199_254_740_991):
    if type(lease_window_value) is not int or not low <= lease_window_value <= high:
        raise Problem('invalid_integer', f'{renewal_name} must be an integer between {low} and {high}')
    return lease_window_value


def number(lease_window_value, renewal_name, minimum=0.0, maximum=1e9):
    if type(lease_window_value) not in (float, int) or not minimum <= lease_window_value <= maximum:
        raise Problem('invalid_number', f'{renewal_name} must be a finite number between {minimum} and {maximum}')
    return float(lease_window_value)


def many(lease_window_value, renewal_name, bound=3000):
    if not isinstance(lease_window_value, list) or len(lease_window_value) > bound:
        raise Problem('invalid_list', f'{renewal_name} must be an array of at most {bound} entries')
    return lease_window_value


def encoded(lease_window_value):
    return json.dumps(lease_window_value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(lease_window_value):
    return sha256(encoded(lease_window_value).encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class Edition:
    stream: str
    generation: int
    starts: int
    digest: str
    value: object

    @property
    def marker(self):
        return {'generation': self.generation, 'starts': self.starts, 'digest': self.digest}


SCHEMA = '''
CREATE TABLE IF NOT EXISTS edition_events (
    event INTEGER PRIMARY KEY, journal TEXT NOT NULL, visible INTEGER NOT NULL,
    version INTEGER NOT NULL, document TEXT NOT NULL CHECK(json_valid(document)), sha TEXT NOT NULL,
    UNIQUE(journal, version)
);
CREATE INDEX IF NOT EXISTS edition_seek ON edition_events(journal,visible,version);
CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY, base INTEGER NOT NULL, body TEXT NOT NULL,
    promoted INTEGER
);
CREATE TABLE IF NOT EXISTS receipts (
    principal TEXT NOT NULL, request_id TEXT NOT NULL, request_digest TEXT NOT NULL,
    result TEXT NOT NULL, PRIMARY KEY(principal, request_id)
);
CREATE TABLE IF NOT EXISTS actions (
    principal TEXT NOT NULL, action_id TEXT NOT NULL, request_id TEXT NOT NULL,
    item_id TEXT NOT NULL, kind TEXT NOT NULL, happened INTEGER NOT NULL, extra TEXT NOT NULL,
    PRIMARY KEY(principal, action_id)
);
CREATE INDEX IF NOT EXISTS actions_item ON actions(item_id, kind, happened);
CREATE TABLE IF NOT EXISTS exposures (
    layer TEXT NOT NULL, subject TEXT NOT NULL, name TEXT NOT NULL, variant TEXT NOT NULL,
    bucket INTEGER NOT NULL, edition INTEGER NOT NULL, share INTEGER NOT NULL, happened INTEGER NOT NULL,
    PRIMARY KEY(layer, subject, edition)
);
CREATE INDEX IF NOT EXISTS exposures_window ON exposures(layer, edition, happened);
CREATE TABLE IF NOT EXISTS turn_revisions (
    principal TEXT NOT NULL, subject TEXT NOT NULL, revision INTEGER NOT NULL,
    amend_id TEXT NOT NULL, origin_request TEXT NOT NULL, district TEXT NOT NULL,
    happened INTEGER NOT NULL, signature TEXT NOT NULL,
    PRIMARY KEY(principal, subject, revision),
    UNIQUE(principal, amend_id)
);
CREATE INDEX IF NOT EXISTS turn_revision_seek ON turn_revisions(principal, subject, happened);
'''


class RenewLedger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.executescript(SCHEMA)
        finally:
            connection.close()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        return connection

    @contextmanager
    def transaction(self, writing=False):
        from contextlib import closing

        with closing(self._connect()) as handle:
            with handle:
                handle.execute('BEGIN IMMEDIATE' if writing else 'BEGIN DEFERRED')
                yield RenewJournal(handle)


class RenewJournal:
    def __init__(self, sql):
        self.sql = sql

    def edition(self, stream, *, at=None, generation=None):
        if generation is not None:
            renewal_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? AND version=?', (stream,generation)).fetchone()
        elif at is None:
            renewal_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? ORDER BY version DESC LIMIT 1',(stream,)).fetchone()
        else:
            renewal_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? AND visible<=? '
                                      'ORDER BY visible DESC,version DESC LIMIT 1',(stream,at)).fetchone()
        if renewal_record:
            return Edition(stream,renewal_record['version'],renewal_record['visible'],renewal_record['sha'],json.loads(renewal_record['document']))
        return Edition(stream, 0, 0, fingerprint(None), None)


    def append(self, stream, expected, effective, lease_window_value):
        clock = whole(effective,'effective_at')
        permit_book_previous = self.edition(stream)
        permit_book_version = whole(expected,'expected_generation')
        if permit_book_previous.generation != permit_book_version:
            raise Problem('stale_generation', f'{stream} head is {permit_book_previous.generation}', 409)
        if permit_book_previous.starts > clock:
            raise Problem('regressed_effective_time', f'{stream} starts at {permit_book_previous.starts}', 409)
        payload = encoded(lease_window_value)
        signature = sha256(payload.encode()).hexdigest()
        if permit_book_previous.digest != signature or permit_book_previous.starts != clock:
            self.sql.execute('''INSERT INTO edition_events(journal,visible,version,document,sha)
                              VALUES (:stream,:time,:version,:doc,:sha)''',
                              dict(stream=stream,time=clock,version=permit_book_version+1,doc=payload,sha=signature))
        return self.edition(stream)

    def draft(self, renewal_reference, base, lease_window_value):
        old = self.sql.execute('SELECT body,base FROM drafts WHERE draft_id=?',(renewal_reference,)).fetchone()
        lease_record_payload = encoded(lease_window_value)
        if old is None:
            self.sql.execute('INSERT INTO drafts(draft_id,base,body,promoted) VALUES (?,?,?,NULL)',(renewal_reference,base,lease_record_payload))
        elif old['base'] != base or old['body'] != lease_record_payload:
            raise Problem('draft_conflict',renewal_reference,409)

    def prepared(self, renewal_reference):
        permit_book_row = self.sql.execute('SELECT * FROM drafts WHERE draft_id=?', (renewal_reference,)).fetchone()
        if permit_book_row is None:
            raise Problem('draft_missing', renewal_reference, 404)
        return permit_book_row['base'], json.loads(permit_book_row['body']), permit_book_row['promoted']

    def mark_promoted(self, renewal_reference, permit_book_version):
        self.sql.execute('UPDATE drafts SET promoted=? WHERE draft_id=?', (permit_book_version, renewal_reference))

    def receipt(self, steward_principal, request_id):
        permit_book_row = self.sql.execute('SELECT * FROM receipts WHERE principal=? AND request_id=?',
                               (steward_principal, request_id)).fetchone()
        return (permit_book_row['request_digest'], json.loads(permit_book_row['result'])) if permit_book_row else None

    def save_receipt(self, steward_principal, request_id, digest, tenancy_result):
        self.sql.execute('INSERT INTO receipts VALUES (?,?,?,?)',
                         (steward_principal, request_id, digest, encoded(tenancy_result)))

    def action(self, steward_principal, action_id):
        permit_book_row = self.sql.execute('SELECT * FROM actions WHERE principal=? AND action_id=?',
                               (steward_principal, action_id)).fetchone()
        return dict(permit_book_row) if permit_book_row else None

    def save_action(self, steward_principal, action_id, request_id, item_id, kind, happened, extra):
        self.sql.execute('INSERT INTO actions VALUES (?,?,?,?,?,?,?)',
                         (steward_principal, action_id, request_id, item_id, kind, happened, encoded(extra)))

    def turn_head(self, steward_principal, subject, *, at=None):
        if at is None:
            row = self.sql.execute('SELECT * FROM turn_revisions WHERE principal=? AND subject=? '
                                   'ORDER BY revision DESC LIMIT 1', (steward_principal, subject)).fetchone()
        else:
            row = self.sql.execute('SELECT * FROM turn_revisions WHERE principal=? AND subject=? AND happened<=? '
                                   'ORDER BY revision DESC LIMIT 1', (steward_principal, subject, at)).fetchone()
        return dict(row) if row else None

    def turn_amendment(self, steward_principal, amend_id):
        row = self.sql.execute('SELECT * FROM turn_revisions WHERE principal=? AND amend_id=?',
                               (steward_principal, amend_id)).fetchone()
        return dict(row) if row else None

    def save_turn_revision(self, steward_principal, subject, revision, amend_id, origin_request, district, happened, signature):
        self.sql.execute('INSERT INTO turn_revisions VALUES (?,?,?,?,?,?,?,?)',
                         (steward_principal, subject, revision, amend_id, origin_request, district, happened, signature))
