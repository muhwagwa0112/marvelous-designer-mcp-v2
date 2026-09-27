"""Append-only full-goal action history; cooperative control, never product authority."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import subprocess
import time

from marvd_mcp.shared.codec import digest

GOAL_ID = 'MD-MCP-FULL-COMPLETION-20260927-r2'


class ActionLedger:
    def __init__(self, repo, *, defect_id, hypothesis):
        common = subprocess.check_output(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                                         cwd=repo, text=True).strip()
        self.path = Path(common) / 'md-mcp-full-control' / (GOAL_ID + '.sqlite3')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.defect_id = defect_id
        if not defect_id or not hypothesis:
            raise ValueError('DEFECT_ID_AND_OBSERVABLE_HYPOTHESIS_REQUIRED')
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS defects (
                id TEXT PRIMARY KEY, hypothesis TEXT NOT NULL, created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS actions (
                id TEXT PRIMARY KEY, defect TEXT NOT NULL, charges TEXT NOT NULL,
                at REAL NOT NULL, note TEXT NOT NULL, outcome TEXT, result_note TEXT);
                CREATE TABLE IF NOT EXISTS requests (action TEXT NOT NULL, request_id TEXT NOT NULL,
                PRIMARY KEY(action,request_id));
                CREATE TABLE IF NOT EXISTS settlements (action TEXT NOT NULL, request_id TEXT NOT NULL,
                proof_sha256 TEXT NOT NULL, proof TEXT NOT NULL, at REAL NOT NULL,
                PRIMARY KEY(action,request_id,proof_sha256));
                CREATE TABLE IF NOT EXISTS action_jobs (action TEXT PRIMARY KEY, job_id TEXT NOT NULL UNIQUE,
                request_sha256 TEXT NOT NULL, request_json TEXT NOT NULL,
                fixture_execution_id TEXT, at REAL NOT NULL);''')
            old = db.execute('SELECT hypothesis FROM defects WHERE id=?', (defect_id,)).fetchone()
            if old is not None and old[0] != hypothesis:
                raise ValueError('DEFECT_HYPOTHESIS_CHANGED_REQUIRES_INDEPENDENT_EPOCH_REVIEW')
            db.execute('INSERT OR IGNORE INTO defects VALUES(?,?,?)', (defect_id, hypothesis, time.time()))

    @contextmanager
    def connect(self):
        if self.path.is_symlink():
            raise ValueError('ACTION_LEDGER_LINK_REJECTED')
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA synchronous=FULL')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def reserve(self, action_id, charges, note=''):
        if not charges or any(type(v) is not int or v <= 0 for v in charges.values()):
            raise ValueError('POSITIVE_ACTION_CHARGES_REQUIRED')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM actions WHERE id=?', (action_id,)).fetchone():
                raise ValueError('ACTION_ALREADY_RESERVED_NO_REPLAY')
            used = self._used(db)
            for key, limit in {'repair_cycles': 2, 'transport_campaigns': 3}.items():
                if used.get(key, 0) + charges.get(key, 0) > limit:
                    raise ValueError('DEFECT_EPOCH_EXHAUSTED:' + key)
            db.execute('INSERT INTO actions(id,defect,charges,at,note) VALUES(?,?,?,?,?)',
                       (action_id, self.defect_id, json.dumps(charges, sort_keys=True), time.time(), note))
        return {'accepted': True, 'action_id': action_id, 'goal_status': 'ACTIVE', 'product_ready': False}

    def finish(self, action_id, outcome, note=''):
        if outcome not in {'completed', 'failed', 'uncertain', 'not_started'}:
            raise ValueError('ACTION_OUTCOME_INVALID')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM actions WHERE id=?', (action_id,)).fetchone()
            if row is None:
                raise ValueError('ACTION_NOT_RESERVED')
            if row['outcome'] is not None and (row['outcome'], row['result_note']) != (outcome, note):
                raise ValueError('ACTION_HISTORY_IMMUTABLE')
            db.execute('UPDATE actions SET outcome=?,result_note=? WHERE id=? AND outcome IS NULL',
                       (outcome, note, action_id))

    def record_requests(self, action_id, request_ids):
        with self.connect() as db:
            if not db.execute('SELECT 1 FROM actions WHERE id=?', (action_id,)).fetchone():
                raise ValueError('ACTION_NOT_RESERVED')
            for rid in request_ids:
                db.execute('INSERT OR IGNORE INTO requests VALUES(?,?)', (action_id, rid))

    def bind_job(self, action_id, job_id, request):
        """Commit before submission; a restart must observe this job, never mint its replacement."""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM actions WHERE id=?', (action_id,)).fetchone():
                raise ValueError('ACTION_NOT_RESERVED')
            previous = db.execute('SELECT * FROM action_jobs WHERE action=?', (action_id,)).fetchone()
            if previous is not None:
                if previous['job_id'] != job_id or previous['request_sha256'] != digest(request):
                    raise ValueError('ACTION_JOB_BINDING_IMMUTABLE')
                return
            db.execute('INSERT INTO action_jobs VALUES(?,?,?,?,?,?)',
                (action_id, job_id, digest(request), json.dumps(request, sort_keys=True),
                 (request.get('payload') or {}).get('fixture_execution_id'), time.time()))

    def reserve_job(self, action_id, charges, job_id, request, note=''):
        """One durable transaction closes the reservation-to-job crash window."""
        from marvd_mcp.shared.protocol import strict_uuid
        strict_uuid(job_id)
        request_hash = digest(request)
        if not charges or any(type(v) is not int or v <= 0 for v in charges.values()):
            raise ValueError('POSITIVE_ACTION_CHARGES_REQUIRED')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM actions WHERE id=?', (action_id,)).fetchone():
                raise ValueError('ACTION_ALREADY_RESERVED_NO_REPLAY')
            used = self._used(db)
            for key, limit in {'repair_cycles': 2, 'transport_campaigns': 3}.items():
                if used.get(key, 0) + charges.get(key, 0) > limit:
                    raise ValueError('DEFECT_EPOCH_EXHAUSTED:' + key)
            db.execute('INSERT INTO actions(id,defect,charges,at,note) VALUES(?,?,?,?,?)',
                (action_id, self.defect_id, json.dumps(charges, sort_keys=True), time.time(), note))
            db.execute('INSERT INTO action_jobs VALUES(?,?,?,?,?,?)',
                (action_id, job_id, request_hash, json.dumps(request, sort_keys=True),
                 (request.get('payload') or {}).get('fixture_execution_id'), time.time()))
        return {'accepted': True, 'action_id': action_id, 'job_id': job_id,
                'goal_status': 'ACTIVE', 'product_ready': False}

    def job(self, action_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM action_jobs WHERE action=?', (action_id,)).fetchone()
            if row is None:
                return None
            return {**dict(row), 'request': json.loads(row['request_json'])}

    def action(self, action_id):
        return next((a for a in self.status()['actions'] if a['id'] == action_id), None)

    def link_settlement(self, action_id, result):
        """Called only with the original authenticated settle facade result, never inspect."""
        classification = result.get('classification')
        if classification not in {'AUTHENTIC_RECEIPT', 'SIGNED_NO_SDK_ENTRY', 'ISSUED_REVOKED'}:
            raise ValueError('ORIGINAL_REQUEST_NOT_SETTLED')
        if classification == 'AUTHENTIC_RECEIPT':
            observation = result['observation']
            if (observation.get('effect_state') not in {'none', 'applied'}
                    or (observation.get('transport_meta') or {}).get('return_kind') != 'synchronous'):
                raise ValueError('ORIGINAL_EFFECT_STILL_UNCERTAIN')
        rid = result['request_id']
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM requests WHERE action=? AND request_id=?', (action_id, rid)).fetchone():
                raise ValueError('SETTLEMENT_ACTION_REQUEST_MISMATCH')
            db.execute('INSERT OR IGNORE INTO settlements VALUES(?,?,?,?,?)',
                       (action_id, rid, digest(result), json.dumps(result, sort_keys=True), time.time()))

    def _used(self, db):
        used = {}
        for row in db.execute('SELECT charges FROM actions WHERE defect=?', (self.defect_id,)):
            for name, count in json.loads(row[0]).items():
                used[name] = used.get(name, 0) + count
        return used

    def status(self):
        with self.connect() as db:
            actions = []
            for row in db.execute('SELECT * FROM actions WHERE defect=? ORDER BY at,id', (self.defect_id,)):
                requests = {r[0] for r in db.execute('SELECT request_id FROM requests WHERE action=?', (row['id'],))}
                settled = {r[0] for r in db.execute('SELECT request_id FROM settlements WHERE action=?', (row['id'],))}
                actions.append({**dict(row), 'settlement_resolved': bool(requests) and requests <= settled,
                                'request_ids': sorted(requests), 'settled_request_ids': sorted(settled)})
            return {'status': 'ACTIVE', 'goal_id': GOAL_ID, 'product_ready': False,
                    'wall_budget_exhausted': False, 'used': self._used(db), 'actions': actions,
                    'defect_id': self.defect_id, 'ledger_path': str(self.path)}
