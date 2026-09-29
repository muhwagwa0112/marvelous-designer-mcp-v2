"""Append-only full-goal action history; cooperative control, never product authority."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from marvd_mcp.shared.codec import digest

GOAL_ID = 'MD-MCP-FULL-COMPLETION-20260927-r2'


class ActionLedger:
    def __init__(self, repo, *, defect_id, hypothesis):
        common = subprocess.check_output(
            ['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=repo, text=True
        ).strip()
        self.path = Path(common) / 'md-mcp-full-control' / (GOAL_ID + '.sqlite3')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.defect_id = defect_id
        if not defect_id or not hypothesis:
            raise ValueError('DEFECT_ID_AND_OBSERVABLE_HYPOTHESIS_REQUIRED')
        with self.connect() as db:
            db.executescript(
                '''CREATE TABLE IF NOT EXISTS defects (
                id TEXT PRIMARY KEY, hypothesis TEXT NOT NULL, created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS actions (
                id TEXT PRIMARY KEY, defect TEXT NOT NULL, charges TEXT NOT NULL,
                at REAL NOT NULL, note TEXT NOT NULL, outcome TEXT, result_note TEXT);
                CREATE TABLE IF NOT EXISTS requests (action TEXT NOT NULL, request_id TEXT NOT NULL,
                PRIMARY KEY(action,request_id));
                CREATE TABLE IF NOT EXISTS settlements (action TEXT NOT NULL, '''
                '''request_id TEXT NOT NULL,
                proof_sha256 TEXT NOT NULL, proof TEXT NOT NULL, at REAL NOT NULL,
                PRIMARY KEY(action,request_id,proof_sha256));
                CREATE TABLE IF NOT EXISTS action_jobs (action TEXT PRIMARY KEY, '''
                '''job_id TEXT NOT NULL UNIQUE,
                request_sha256 TEXT NOT NULL, request_json TEXT NOT NULL,
                fixture_execution_id TEXT, at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS continuations (
                predecessor_action TEXT PRIMARY KEY, predecessor_job_id TEXT NOT NULL,
                successor_action TEXT NOT NULL UNIQUE);
                CREATE TABLE IF NOT EXISTS repair_extensions (
                authorization_id TEXT PRIMARY KEY, defect TEXT NOT NULL,
                additional_repairs INTEGER NOT NULL, instruction TEXT NOT NULL, at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS campaign_extensions (
                authorization_id TEXT PRIMARY KEY, defect TEXT NOT NULL,
                additional_campaigns INTEGER NOT NULL, instruction TEXT NOT NULL, '''
                '''at REAL NOT NULL);'''
            )
            old = db.execute('SELECT hypothesis FROM defects WHERE id=?', (defect_id,)).fetchone()
            if old is not None and old[0] != hypothesis:
                raise ValueError('DEFECT_HYPOTHESIS_CHANGED_REQUIRES_INDEPENDENT_EPOCH_REVIEW')
            db.execute(
                'INSERT OR IGNORE INTO defects VALUES(?,?,?)', (defect_id, hypothesis, time.time())
            )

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
            existing = db.execute('SELECT outcome FROM actions WHERE id=?', (action_id,)).fetchone()
            if existing is not None:
                # A recorded action is never replayed, but a setup attempt that failed or never
                # started is not a product result: it may be retried as its own new record. The
                # failed attempt keeps its immutable row and the retry gets a distinct id, so the
                # history stays append-only and the development path is not blocked by bookkeeping.
                if existing['outcome'] not in {'failed', 'not_started'}:
                    raise ValueError('ACTION_ALREADY_RESERVED_NO_REPLAY')
                attempt = 2
                while db.execute(
                    'SELECT 1 FROM actions WHERE id=?', (action_id + '#' + str(attempt),)
                ).fetchone():
                    attempt += 1
                action_id = action_id + '#' + str(attempt)
            used = self._used(db)
            signals = self._limit_signals(db, used, charges)
            db.execute(
                'INSERT INTO actions(id,defect,charges,at,note) VALUES(?,?,?,?,?)',
                (action_id, self.defect_id, json.dumps(charges, sort_keys=True), time.time(), note),
            )
        return {
            'accepted': True,
            'action_id': action_id,
            'goal_status': 'ACTIVE',
            'product_ready': False,
            'budget_limit_signals': signals,
        }

    def finish(self, action_id, outcome, note=''):
        if outcome not in {'completed', 'failed', 'uncertain', 'not_started'}:
            raise ValueError('ACTION_OUTCOME_INVALID')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM actions WHERE id=?', (action_id,)).fetchone()
            if row is None:
                raise ValueError('ACTION_NOT_RESERVED')
            if row['outcome'] is not None and (row['outcome'], row['result_note']) != (
                outcome,
                note,
            ):
                raise ValueError('ACTION_HISTORY_IMMUTABLE')
            db.execute(
                'UPDATE actions SET outcome=?,result_note=? WHERE id=? AND outcome IS NULL',
                (outcome, note, action_id),
            )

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
            previous = db.execute(
                'SELECT * FROM action_jobs WHERE action=?', (action_id,)
            ).fetchone()
            if previous is not None:
                if previous['job_id'] != job_id or previous['request_sha256'] != digest(request):
                    raise ValueError('ACTION_JOB_BINDING_IMMUTABLE')
                return
            db.execute(
                'INSERT INTO action_jobs VALUES(?,?,?,?,?,?)',
                (
                    action_id,
                    job_id,
                    digest(request),
                    json.dumps(request, sort_keys=True),
                    (request.get('payload') or {}).get('fixture_execution_id'),
                    time.time(),
                ),
            )

    def reserve_job(
        self,
        action_id,
        charges,
        job_id,
        request,
        note='',
        *,
        predecessor_action=None,
        predecessor_job_id=None,
    ):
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
            if predecessor_action is not None:
                previous = db.execute(
                    'SELECT * FROM action_jobs WHERE action=?', (predecessor_action,)
                ).fetchone()
                if previous is None or previous['job_id'] != predecessor_job_id:
                    raise ValueError('CONTINUATION_PREDECESSOR_CHANGED')
                if db.execute(
                    'SELECT 1 FROM continuations WHERE predecessor_action=?', (predecessor_action,)
                ).fetchone():
                    raise ValueError('CONTINUATION_ALREADY_LINKED_OBSERVE_LATEST')
                previous_request = json.loads(previous['request_json'])
                execution_id = (request.get('payload') or {}).get('fixture_execution_id')
                if (
                    not execution_id
                    or execution_id != previous['fixture_execution_id']
                    or request.get('deployment') != previous_request.get('deployment')
                ):
                    raise ValueError('CONTINUATION_EXECUTION_OR_DEPLOYMENT_CHANGED')
                requests = {
                    r[0]
                    for r in db.execute(
                        'SELECT request_id FROM requests WHERE action=?', (predecessor_action,)
                    )
                }
                settled = {
                    r[0]
                    for r in db.execute(
                        'SELECT request_id FROM settlements WHERE action=?', (predecessor_action,)
                    )
                }
                if not requests or not requests <= settled:
                    raise ValueError('CONTINUATION_PREDECESSOR_UNSETTLED')
            elif predecessor_job_id is not None:
                raise ValueError('CONTINUATION_PREDECESSOR_REQUIRED')
            used = self._used(db)
            signals = self._limit_signals(db, used, charges)
            db.execute(
                'INSERT INTO actions(id,defect,charges,at,note) VALUES(?,?,?,?,?)',
                (action_id, self.defect_id, json.dumps(charges, sort_keys=True), time.time(), note),
            )
            db.execute(
                'INSERT INTO action_jobs VALUES(?,?,?,?,?,?)',
                (
                    action_id,
                    job_id,
                    request_hash,
                    json.dumps(request, sort_keys=True),
                    (request.get('payload') or {}).get('fixture_execution_id'),
                    time.time(),
                ),
            )
            if predecessor_action is not None:
                db.execute(
                    'INSERT INTO continuations VALUES(?,?,?)',
                    (predecessor_action, predecessor_job_id, action_id),
                )
        return {
            'accepted': True,
            'action_id': action_id,
            'job_id': job_id,
            'goal_status': 'ACTIVE',
            'product_ready': False,
            'budget_limit_signals': signals,
        }

    def latest_job_action(self, root_action):
        """Follow durable predecessors, independent of the caller's new parent file.

        Historical unlinked descendants cannot be inferred from their names. Preserve
        them and refuse a new submission instead of silently creating a second chain.
        """
        with self.connect() as db:
            db.execute('BEGIN')
            current, seen = root_action, set()
            while True:
                if current in seen:
                    raise ValueError('CONTINUATION_CYCLE')
                seen.add(current)
                link = db.execute(
                    'SELECT * FROM continuations WHERE predecessor_action=?', (current,)
                ).fetchone()
                if link is None:
                    break
                previous = db.execute(
                    'SELECT * FROM action_jobs WHERE action=?', (current,)
                ).fetchone()
                child = db.execute(
                    'SELECT * FROM action_jobs WHERE action=?', (link['successor_action'],)
                ).fetchone()
                if (
                    previous is None
                    or child is None
                    or previous['job_id'] != link['predecessor_job_id']
                    or previous['fixture_execution_id'] != child['fixture_execution_id']
                ):
                    raise ValueError('CONTINUATION_CHAIN_INCOMPLETE')
                current = link['successor_action']
            prefix = root_action + ':after-'
            historic = {
                r[0]
                for r in db.execute(
                    'SELECT action FROM action_jobs WHERE substr(action,1,?)=?',
                    (len(prefix), prefix),
                )
            }
            if not historic <= seen:
                raise ValueError('CONTINUATION_UNLINKED_HISTORY_REQUIRES_SETTLEMENT')
            return current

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
            if (
                observation.get('effect_state') not in {'none', 'applied'}
                or (observation.get('transport_meta') or {}).get('return_kind') != 'synchronous'
            ):
                raise ValueError('ORIGINAL_EFFECT_STILL_UNCERTAIN')
        rid = result['request_id']
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute(
                'SELECT 1 FROM requests WHERE action=? AND request_id=?', (action_id, rid)
            ).fetchone():
                raise ValueError('SETTLEMENT_ACTION_REQUEST_MISMATCH')
            db.execute(
                'INSERT OR IGNORE INTO settlements VALUES(?,?,?,?,?)',
                (action_id, rid, digest(result), json.dumps(result, sort_keys=True), time.time()),
            )

    def authorize_additional_repairs(self, authorization_id, count, instruction):
        """Record an explicit user limit change; cooperative control, not product authority.

        Existing charges and failures remain immutable. Callers must have actual user
        authorization; this same-account ledger cannot enforce a permission boundary.
        """
        if not authorization_id or type(count) is not int or count <= 0 or not instruction.strip():
            raise ValueError('EXPLICIT_REPAIR_AUTHORIZATION_REQUIRED')
        with self.connect() as db:
            db.execute(
                'INSERT INTO repair_extensions VALUES(?,?,?,?,?)',
                (authorization_id, self.defect_id, count, instruction, time.time()),
            )

    def _limits(self, db):
        additional = db.execute(
            'SELECT COALESCE(SUM(additional_repairs),0) FROM repair_extensions WHERE defect=?',
            (self.defect_id,),
        ).fetchone()[0]
        campaigns = db.execute(
            'SELECT COALESCE(SUM(additional_campaigns),0) FROM campaign_extensions WHERE defect=?',
            (self.defect_id,),
        ).fetchone()[0]
        return {'repair_cycles': 2 + additional, 'transport_campaigns': 3 + campaigns}

    def _limit_signals(self, db, used, charges):
        """Report recorded epoch usage without denying current product development.

        The historical repair/campaign caps stay as failure-diagnosis signals: they
        tell the lead to switch to a smaller reproduction, never that the authority to
        develop the product is exhausted. Charges and history remain immutable; this
        method neither resets nor rewrites a counter.
        """
        signals = {}
        for key, limit in self._limits(db).items():
            total = used.get(key, 0) + charges.get(key, 0)
            if total > limit:
                signals[key] = {'recorded_limit': limit, 'would_use': total}
        return signals

    def authorize_additional_campaigns(self, authorization_id, count, instruction):
        """Explicit user amendment only; never resets existing campaign charges."""
        if not authorization_id or type(count) is not int or count <= 0 or not instruction.strip():
            raise ValueError('EXPLICIT_CAMPAIGN_AUTHORIZATION_REQUIRED')
        with self.connect() as db:
            db.execute(
                'INSERT INTO campaign_extensions VALUES(?,?,?,?,?)',
                (authorization_id, self.defect_id, count, instruction, time.time()),
            )

    def require_campaign_extension(self, authorization_id, campaign):
        with self.connect() as db:
            end = 3
            for row in db.execute(
                'SELECT * FROM campaign_extensions WHERE defect=? ORDER BY at,authorization_id',
                (self.defect_id,),
            ):
                start, end = end + 1, end + row['additional_campaigns']
                if row['authorization_id'] == authorization_id and start <= campaign <= end:
                    return
        raise ValueError('CAMPAIGN_EXTENSION_NOT_AUTHORIZED')

    def _used(self, db):
        used = {}
        for row in db.execute('SELECT charges FROM actions WHERE defect=?', (self.defect_id,)):
            for name, count in json.loads(row[0]).items():
                used[name] = used.get(name, 0) + count
        return used

    def status(self):
        with self.connect() as db:
            actions = []
            for row in db.execute(
                'SELECT * FROM actions WHERE defect=? ORDER BY at,id', (self.defect_id,)
            ):
                requests = {
                    r[0]
                    for r in db.execute(
                        'SELECT request_id FROM requests WHERE action=?', (row['id'],)
                    )
                }
                settled = {
                    r[0]
                    for r in db.execute(
                        'SELECT request_id FROM settlements WHERE action=?', (row['id'],)
                    )
                }
                actions.append(
                    {
                        **dict(row),
                        'settlement_resolved': bool(requests) and requests <= settled,
                        'request_ids': sorted(requests),
                        'settled_request_ids': sorted(settled),
                    }
                )
            return {
                'status': 'ACTIVE',
                'goal_id': GOAL_ID,
                'product_ready': False,
                'wall_budget_exhausted': False,
                'used': self._used(db),
                'actions': actions,
                'limits': self._limits(db),
                'repair_extensions': [
                    dict(r)
                    for r in db.execute(
                        'SELECT * FROM repair_extensions WHERE defect=?', (self.defect_id,)
                    )
                ],
                'campaign_extensions': [
                    dict(r)
                    for r in db.execute(
                        'SELECT * FROM campaign_extensions WHERE defect=?', (self.defect_id,)
                    )
                ],
                'defect_id': self.defect_id,
                'ledger_path': str(self.path),
            }
