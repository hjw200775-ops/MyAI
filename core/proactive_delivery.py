"""Single-owner, transactional proactive delivery. No GUI or model calls.

The application must call this service on its owning thread after a fresh UI
review. Construction requires an explicit, stable IANA quota timezone.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
import os
import sqlite3
import threading
import time
from zoneinfo import ZoneInfo


class DeliveryBlocked(RuntimeError):
    pass


class UnknownCommit(DeliveryBlocked):
    pass


class SingleInstance:
    """OS-held byte lock; never expires or steals a live owner's lease."""
    def __init__(self, path):
        self.path = Path(path)
        self.handle = None

    def acquire(self):
        if self.handle is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open('a+b')
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b'0')
                handle.flush()
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self.handle = handle
        return True

    def close(self):
        if self.handle is not None:
            if os.name == 'nt':
                import msvcrt
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None


@dataclass(frozen=True)
class Ticket:
    action_id: int
    conversation_id: int
    epoch: int
    send_key: str


class DeliveryService:
    def __init__(self, db_path, quota_zone, *, utc=None, monotonic=None, dynamic=False):
        self.db_path = Path(db_path)
        self.dynamic = bool(dynamic)
        self.quota_slots = 1000 if self.dynamic else 8
        self.zone = ZoneInfo(quota_zone)
        self.utc = utc or (lambda: datetime.now(timezone.utc))
        self.monotonic = monotonic or time.monotonic
        self.thread = threading.get_ident()
        self.owner = SingleInstance(str(self.db_path.resolve()) + '.proactive.lock')
        if not self.owner.acquire():
            raise DeliveryBlocked('another_instance')
        self.control_version = 0
        self.epoch = 0
        self.enabled = False  # Explicit enable after notice/settings validation.
        self.blocked = None
        self.started = self.monotonic()
        self.last_confirmed_mono = None
        self.previous = None
        self.deadlines = {}
        self.unknown_keys = set()
        self.recovered_messages = {}
        try:
            with self.connection() as conn:
                conn.executescript('''
                    CREATE TABLE IF NOT EXISTS proactive_control (
                        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
                        version INTEGER NOT NULL, zone TEXT NOT NULL,
                        high_utc TEXT, recovery_required INTEGER NOT NULL DEFAULT 0);
                    CREATE TABLE IF NOT EXISTS proactive_sent (
                        send_key TEXT PRIMARY KEY, action_id INTEGER NOT NULL UNIQUE,
                        message_id INTEGER NOT NULL UNIQUE, conversation_id INTEGER NOT NULL,
                        checked_utc TEXT NOT NULL, confirmed_utc TEXT);
                    CREATE TABLE IF NOT EXISTS proactive_quota (
                        day TEXT NOT NULL, slot INTEGER NOT NULL CHECK(slot BETWEEN 1 AND 1000),
                        send_key TEXT NOT NULL, PRIMARY KEY(day,slot), UNIQUE(day,send_key));
                    CREATE TABLE IF NOT EXISTS proactive_fault (
                        id INTEGER PRIMARY KEY CHECK(id=1), reason TEXT NOT NULL);
                ''')
                quota_sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='proactive_quota'").fetchone()[0]
                if 'BETWEEN 1 AND 8)' in quota_sql:
                    # Preserve every receipt and both midnight holds in one migration.
                    conn.execute('BEGIN IMMEDIATE')
                    conn.execute('ALTER TABLE proactive_quota RENAME TO proactive_quota_v1')
                    conn.execute('''CREATE TABLE proactive_quota (
                        day TEXT NOT NULL, slot INTEGER NOT NULL CHECK(slot BETWEEN 1 AND 1000),
                        send_key TEXT NOT NULL, PRIMARY KEY(day,slot), UNIQUE(day,send_key))''')
                    conn.execute('INSERT INTO proactive_quota SELECT * FROM proactive_quota_v1')
                    conn.execute('DROP TABLE proactive_quota_v1')
                    conn.commit()
                columns = {row['name'] for row in conn.execute('PRAGMA table_info(proactive_sent)')}
                if 'message_deleted' not in columns:
                    conn.execute('ALTER TABLE proactive_sent ADD COLUMN message_deleted INTEGER NOT NULL DEFAULT 0')
                controls = {row['name'] for row in conn.execute('PRAGMA table_info(proactive_control)')}
                if 'clean_shutdown_utc' not in controls:
                    conn.execute('ALTER TABLE proactive_control ADD COLUMN clean_shutdown_utc TEXT')
                if 'recovery_not_before_utc' not in controls:
                    conn.execute('ALTER TABLE proactive_control ADD COLUMN recovery_not_before_utc TEXT')
                # Durable provenance detects a missing ledger, while the role and
                # old UI's text rendering remain compatible with V1.6.2.
                conn.execute("UPDATE messages SET message_type='proactive_text' WHERE role='assistant' AND message_type='text' AND id IN (SELECT message_id FROM proactive_sent)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_proactive_origin ON messages(message_type) WHERE message_type='proactive_text'")
                conn.execute('INSERT OR IGNORE INTO proactive_control(id,enabled,version,zone) VALUES(1,0,0,?)', (quota_zone,))
                state = conn.execute('SELECT * FROM proactive_control WHERE id=1').fetchone()
                if state['zone'] != quota_zone:
                    raise DeliveryBlocked('quota_timezone_changed')
                self.epoch = state['version']
                self.control_version = state['version']
                fault = conn.execute('SELECT reason FROM proactive_fault WHERE id=1').fetchone()
                self.blocked = fault[0] if fault else None
                self.had_history = bool(conn.execute('SELECT 1 FROM proactive_sent LIMIT 1').fetchone())
                self.cross_day = bool(state['high_utc'] and self.day(self.now()) != self.day(datetime.fromisoformat(state['high_utc'])))
                if self.cross_day and not state['clean_shutdown_utc'] and self.blocked is None:
                    self.blocked = 'clock_recovery_review_required'
                    conn.execute('INSERT OR REPLACE INTO proactive_fault VALUES(1,?)',(self.blocked,))
                conn.execute('UPDATE proactive_control SET clean_shutdown_utc=NULL WHERE id=1')
            self.reconcile()
        except BaseException:
            self.owner.close()
            raise

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(str(self.db_path), timeout=0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        try:
            yield conn
        finally:
            conn.close()

    def assert_thread(self):
        if threading.get_ident() != self.thread:
            raise DeliveryBlocked('main_thread_required')
        if self.owner.handle is None:
            raise DeliveryBlocked('owner_closed')

    def now(self):
        value = self.utc()
        if not isinstance(value, datetime) or value.tzinfo is None:
            raise DeliveryBlocked('timezone_required')
        return value.astimezone(timezone.utc)

    def day(self, value):
        return value.astimezone(self.zone).date().isoformat()

    def guard_midnight(self, now):
        date = now.astimezone(self.zone).date()+timedelta(days=1)
        boundary = datetime(date.year,date.month,date.day,tzinfo=self.zone).astimezone(timezone.utc)
        if (boundary-now).total_seconds() < 2:
            raise DeliveryBlocked('midnight_guard')

    def invalidate(self):
        self.assert_thread()
        self.epoch += 1

    def set_enabled(self, enabled):
        self.assert_thread()
        self.enabled = False
        self.invalidate()
        self.control_version += 1
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                conn.execute('UPDATE proactive_control SET enabled=?,version=? WHERE id=1', (int(enabled), self.control_version))
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        self.enabled = bool(enabled)

    def ticket(self, action_id, conversation_id):
        self.assert_thread()
        with self.connection() as conn:
            row = conn.execute('SELECT expires_at FROM pending_actions WHERE id=?', (action_id,)).fetchone()
            from time_context import parse_timestamp
            expiry = parse_timestamp(row[0]) if row else None
            if expiry is None:
                raise DeliveryBlocked('invalid_action')
            self.deadlines.setdefault(action_id, self.monotonic()+max(0,(expiry-self.now()).total_seconds()))
        return Ticket(action_id, conversation_id, self.epoch, f'action:{action_id}')

    def sample(self, conn, *, allow_recovery=False):
        now, mono = self.now(), self.monotonic()
        state = conn.execute('SELECT * FROM proactive_control WHERE id=1').fetchone()
        if state['high_utc']:
            try:
                high = datetime.fromisoformat(state['high_utc'])
                if high.tzinfo is None:
                    raise ValueError('timezone required')
                if now < high:
                    self.blocked = 'clock_rollback'
            except (ValueError, TypeError):
                self.blocked = 'invalid_time_or_ledger'
        if self.previous:
            old, old_mono = self.previous
            if now < old:
                self.blocked = 'clock_rollback'
            elif mono < old_mono or abs((now-old).total_seconds() - (mono-old_mono)) > 5:
                self.blocked = 'clock_discontinuity'
        self.previous = now, mono
        recoverable = self.blocked in (None, 'unknown_commit', 'commit_boundary_review_required',
                                      'reconciliation_required', 'integrity_or_boundary_review_required')
        if (self.blocked or state['recovery_required']) and not (allow_recovery and recoverable):
            raise DeliveryBlocked(self.blocked or 'reconciliation_required')
        return now, mono, state

    def _inspect_ledger(self, conn):
        """Validate receipts AND their day occupancy, not merely any quota join."""
        rows = conn.execute('''SELECT s.*, a.id AS existing_action, a.status AS action_status,
            m.id AS existing_message, m.role AS message_role, m.conversation_id AS message_conversation
            FROM proactive_sent s LEFT JOIN pending_actions a ON a.id=s.action_id
            LEFT JOIN messages m ON m.id=s.message_id''').fetchall()
        holds = {}
        for row in conn.execute('SELECT day,slot,send_key FROM proactive_quota'):
            if type(row['slot']) is not int or not 1 <= row['slot'] <= 1000:
                return True, []
            holds.setdefault(row['send_key'], set()).add(row['day'])
        keys = {row['send_key'] for row in rows}
        if set(holds)-keys:
            return True, []
        if conn.execute("SELECT 1 FROM messages m LEFT JOIN proactive_sent s ON s.message_id=m.id WHERE m.message_type='proactive_text' AND s.message_id IS NULL LIMIT 1").fetchone():
            return True, []
        pending = []
        try:
            for row in rows:
                checked = datetime.fromisoformat(row['checked_utc'])
                if checked.tzinfo is None:
                    return True, []
                day = self.day(checked)
                tomorrow = (checked.astimezone(self.zone).date()+timedelta(days=1)).isoformat()
                allowed = {day,tomorrow}
                required = {day}
                if row['confirmed_utc'] is None:
                    pending.append(row)
                    required = allowed
                else:
                    confirmed = datetime.fromisoformat(row['confirmed_utc'])
                    if confirmed.tzinfo is None or confirmed < checked or self.day(confirmed) not in allowed:
                        return True, []
                    required.add(self.day(confirmed))
                occupied = holds.get(row['send_key'],set())
                if not required <= occupied or not occupied <= allowed:
                    return True, []
                if row['existing_action'] is not None and row['action_status'] != 'completed':
                    return True, []
                if row['message_deleted'] not in (0,1):
                    return True, []
                if row['existing_message'] is None:
                    if not row['message_deleted']:
                        return True, []
                elif (row['message_deleted'] or row['message_role'] != 'assistant'
                      or row['message_conversation'] != row['conversation_id']):
                    return True, []
        except (ValueError, TypeError, OverflowError):
            return True, []
        return False, pending

    def require_integrity(self, conn):
        broken, pending = self._inspect_ledger(conn)
        if broken or pending:
            self.blocked = 'integrity_or_boundary_review_required' if broken else 'reconciliation_required'
            raise DeliveryBlocked(self.blocked)

    def reconcile(self):
        """Resolve proven commits under a fresh write lock; never resend a body.

        Unknown receipts retain both pre-reserved days. Anything outside that
        bounded window, or any inconsistent row, remains globally paused.
        """
        self.assert_thread()
        recovered = {}
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                broken, pending = self._inspect_ledger(conn)
                if broken:
                    self.blocked = 'integrity_or_boundary_review_required'
                    conn.execute('UPDATE proactive_control SET recovery_required=1 WHERE id=1')
                    conn.commit()
                    return []
                try:
                    now, _, _ = self.sample(conn, allow_recovery=True)
                except DeliveryBlocked:
                    conn.execute('UPDATE proactive_control SET recovery_required=? WHERE id=1',(int(bool(pending)),))
                    if self.blocked in ('clock_rollback','clock_discontinuity','invalid_time_or_ledger'):
                        conn.execute('INSERT OR REPLACE INTO proactive_fault VALUES(1,?)',(self.blocked,))
                    conn.commit()
                    return []
                for row in pending:
                    checked = datetime.fromisoformat(row['checked_utc'])
                    held = {r[0] for r in conn.execute('SELECT day FROM proactive_quota WHERE send_key=?',(row['send_key'],))}
                    if now < checked or self.day(now) not in held:
                        self.blocked = 'integrity_or_boundary_review_required'
                        conn.execute('UPDATE proactive_control SET recovery_required=1 WHERE id=1')
                        conn.commit()
                        return []
                # All candidates were checked before any confirmation update.
                for row in pending:
                    conn.execute('UPDATE proactive_sent SET confirmed_utc=? WHERE send_key=?', (now.isoformat(),row['send_key']))
                    self.unknown_keys.add(row['send_key'])
                for key in self.unknown_keys:
                    row = conn.execute('SELECT conversation_id,message_id FROM proactive_sent WHERE send_key=?',(key,)).fetchone()
                    if row:
                        recovered[row['message_id']] = row['conversation_id']
                conn.execute('UPDATE proactive_control SET recovery_required=0,high_utc=? WHERE id=1',(now.isoformat(),))
                if recovered:
                    conn.execute('UPDATE proactive_control SET recovery_not_before_utc=? WHERE id=1',((now+timedelta(seconds=3600)).isoformat(),))
                conn.commit()
            except BaseException:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                raise
        if self.blocked in ('unknown_commit','commit_boundary_review_required',
                            'reconciliation_required','integrity_or_boundary_review_required'):
            self.blocked = None
        if recovered:
            self.last_confirmed_mono = self.monotonic()
            self.had_history = True
            self.recovered_messages.update(recovered)
        self.unknown_keys.clear()
        return [(cid,mid) for mid,cid in recovered.items()]

    def confirm_corrected_time(self):
        """Explicit time validation only; never clears ledger/UNKNOWN faults."""
        self.assert_thread()
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                state = conn.execute('SELECT * FROM proactive_control WHERE id=1').fetchone()
                fault = conn.execute('SELECT reason FROM proactive_fault WHERE id=1').fetchone()
                if not fault or fault[0] not in ('clock_rollback', 'clock_discontinuity', 'clock_recovery_review_required'):
                    raise DeliveryBlocked('requires_reconciliation')
                if state['high_utc'] and self.now() < datetime.fromisoformat(state['high_utc']):
                    raise DeliveryBlocked('clock_still_before_high_water')
                conn.execute('DELETE FROM proactive_fault WHERE id=1')
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        self.blocked = 'reconciliation_required' if state['recovery_required'] else None
        self.started = self.monotonic()
        self.last_confirmed_mono = self.started if self.had_history else None
        self.previous = None
        self.cross_day = True  # Require healthy observation after manual recovery.
        self.invalidate()
        self.enabled = False

    def check_limits(self, conn, now, mono):
        cutoff = conn.execute('SELECT recovery_not_before_utc FROM proactive_control WHERE id=1').fetchone()[0]
        if cutoff:
            try:
                cutoff = datetime.fromisoformat(cutoff)
                if cutoff.tzinfo is None:
                    raise ValueError('timezone required')
            except (ValueError, TypeError):
                self.blocked = 'invalid_time_or_ledger'
                raise DeliveryBlocked(self.blocked)
            if now < cutoff:
                raise DeliveryBlocked('reconciliation_cooldown')
        if self.had_history and mono-self.started < (30 if self.dynamic else 3600):
            raise DeliveryBlocked('restart_cooldown')
        if self.cross_day and mono-self.started < (30 if self.dynamic else 600):
            raise DeliveryBlocked('cross_day_observation')
        minimum = 120 if self.dynamic else 3600
        if self.last_confirmed_mono is not None and mono-self.last_confirmed_mono < minimum:
            raise DeliveryBlocked('cooldown')
        last = conn.execute('SELECT confirmed_utc FROM proactive_sent ORDER BY rowid DESC LIMIT 1').fetchone()
        if last and (last[0] is None or (now-datetime.fromisoformat(last[0])).total_seconds() < minimum):
            raise DeliveryBlocked('cooldown')
        if self.dynamic and conn.execute('''SELECT COUNT(*) FROM proactive_sent
                WHERE julianday(checked_utc)>julianday(?)-1.0/24''', (now.isoformat(),)).fetchone()[0] >= 6:
            raise DeliveryBlocked('burst_fuse')

    @contextmanager
    def transaction(self):
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def heartbeat(self):
        self.assert_thread()
        resumed = bool(self.previous and self.monotonic()-self.previous[1] > 30)
        try:
            with self.transaction() as conn:
                now, mono, state = self.sample(conn)
                conn.execute('UPDATE proactive_control SET high_utc=? WHERE id=1', (now.isoformat(),))
            if resumed:
                # Unverified sleep/UI stall: never assume monotonic included sleep.
                self.started = self.monotonic()
                self.last_confirmed_mono = self.started if self.had_history else None
                self.cross_day = True
                self.invalidate()
                raise DeliveryBlocked('resume_observation')
        except DeliveryBlocked:
            if self.blocked in ('clock_rollback', 'clock_discontinuity', 'invalid_time_or_ledger'):
                with self.connection() as conn:
                    conn.execute('INSERT OR REPLACE INTO proactive_fault VALUES(1,?)', (self.blocked,))
            raise

    def preflight(self):
        self.assert_thread()
        if not self.enabled:
            raise DeliveryBlocked('disabled')
        with self.connection() as conn:
            now, mono, state = self.sample(conn)
            if not state['enabled'] or state['version'] != self.control_version:
                raise DeliveryBlocked('control_changed')
            self.require_integrity(conn)
            self.check_limits(conn, now, mono)
            for day in (self.day(now), (now.astimezone(self.zone).date()+timedelta(days=1)).isoformat()):
                if conn.execute('SELECT COUNT(*) FROM proactive_quota WHERE day=?', (day,)).fetchone()[0] >= self.quota_slots:
                    raise DeliveryBlocked('daily_limit')

    def commit(self, ticket, text, *, final_review, dry_run=False, fault=None, validate=None):
        self.assert_thread()
        # Stable replay returns the original id even after action completion.
        with self.connection() as conn:
            old = conn.execute('SELECT message_id FROM proactive_sent WHERE send_key=?', (ticket.send_key,)).fetchone()
            if old:
                return old[0]
        if not self.enabled or ticket.epoch != self.epoch or not text.strip():
            raise DeliveryBlocked('disabled_stale_or_empty')
        review_started = self.monotonic()
        if not final_review():
            raise DeliveryBlocked('final_review')
        if dry_run:
            self.preflight()
            with self.connection() as conn:
                if validate is not None and not validate(conn):
                    raise DeliveryBlocked('source_or_context_changed')
            return None
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            committing = False
            try:
                now, mono, state = self.sample(conn)
                if mono-review_started > 1 or not self.enabled or ticket.epoch != self.epoch:
                    raise DeliveryBlocked('stale_final_review')
                if mono >= self.deadlines.get(ticket.action_id, float('-inf')):
                    raise DeliveryBlocked('monotonic_expiry')
                if not state['enabled'] or state['version'] != self.control_version:
                    raise DeliveryBlocked('control_changed')
                self.require_integrity(conn)
                self.check_limits(conn, now, mono)
                self.guard_midnight(now)
                action = conn.execute('SELECT * FROM pending_actions WHERE id=?', (ticket.action_id,)).fetchone()
                from time_context import parse_timestamp
                if not action or action['status'] not in ('pending', 'deferred'):
                    raise DeliveryBlocked('inactive_action')
                if action['target_conversation_id'] is not None and action['target_conversation_id'] != ticket.conversation_id:
                    raise DeliveryBlocked('action_target_changed')
                earliest, expiry = parse_timestamp(action['earliest_at']), parse_timestamp(action['expires_at'])
                if earliest is None or expiry is None or not earliest <= now < expiry or (expiry-now).total_seconds() < 2:
                    raise DeliveryBlocked('action_time')
                # Reserve both adjacent calendar days BEFORE commit, protecting a
                # midnight scheduling pause. The next-day hold is released only
                # after a durable same-day confirmation; sent-day slots stay.
                days = {self.day(now), (now.astimezone(self.zone).date()+timedelta(days=1)).isoformat()}
                for day in days:
                    used = {r[0] for r in conn.execute('SELECT slot FROM proactive_quota WHERE day=?', (day,))}
                    slot = next((n for n in range(1,self.quota_slots+1) if n not in used), None)
                    if slot is None:
                        raise DeliveryBlocked('daily_limit')
                    conn.execute('INSERT INTO proactive_quota VALUES(?,?,?)', (day, slot, ticket.send_key))
                if validate is not None and not validate(conn):
                    raise DeliveryBlocked('source_or_context_changed')
                from memory import save_message_in_transaction
                mid = save_message_in_transaction(conn, ticket.conversation_id, 'assistant', text)
                if mid is None:
                    raise DeliveryBlocked('deleted_conversation')
                conn.execute("UPDATE messages SET message_type='proactive_text' WHERE id=?",(mid,))
                from core.activity_arrangements import record
                record(conn,ticket.conversation_id,mid)
                if fault: fault('message')
                conn.execute('INSERT INTO proactive_sent(send_key,action_id,message_id,conversation_id,checked_utc,confirmed_utc) VALUES(?,?,?,?,?,NULL)',
                             (ticket.send_key, ticket.action_id, mid, ticket.conversation_id, now.isoformat()))
                if fault: fault('ledger')
                changed = conn.execute("UPDATE pending_actions SET status='completed',reviewed_ready=0,updated_at=? WHERE id=? AND status IN ('pending','deferred')", (now.isoformat(),ticket.action_id)).rowcount
                if changed != 1:
                    raise DeliveryBlocked('action_changed')
                final = self.now()
                if (self.day(final) != self.day(now) or final < now or (final-now).total_seconds() > 1
                        or final >= expiry or self.monotonic()-review_started > 1
                        or self.monotonic() >= self.deadlines[ticket.action_id]):
                    raise DeliveryBlocked('boundary_changed')
                conn.execute('UPDATE proactive_control SET high_utc=? WHERE id=1', (final.isoformat(),))
                if fault: fault('before_commit')
                committing = True
                conn.commit()
                if fault: fault('after_commit')
            except BaseException as exc:
                if committing:
                    self.blocked = 'unknown_commit'
                    self.unknown_keys.add(ticket.send_key)
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                if self.blocked in ('clock_rollback', 'clock_discontinuity', 'invalid_time_or_ledger'):
                    conn.execute('INSERT OR REPLACE INTO proactive_fault VALUES(1,?)', (self.blocked,))
                if committing:
                    self.blocked = 'unknown_commit'
                    raise UnknownCommit('reconciliation_required') from exc
                raise
        try:
            confirmed = self.now()
            self.last_confirmed_mono = self.monotonic()
        except BaseException as exc:
            self.blocked = 'unknown_commit'
            self.unknown_keys.add(ticket.send_key)
            raise UnknownCommit('confirmation_clock_unavailable') from exc
        self.had_history = True
        if self.day(confirmed) not in days or confirmed < now or (confirmed-final).total_seconds() > 1:
            self.blocked = 'commit_boundary_review_required'
            self.unknown_keys.add(ticket.send_key)
            raise UnknownCommit('boundary_review_required')
        try:
            with self.connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                changed = conn.execute('UPDATE proactive_sent SET confirmed_utc=? WHERE send_key=?', (confirmed.isoformat(),ticket.send_key)).rowcount
                if changed != 1:
                    raise DeliveryBlocked('receipt_missing')
                if self.day(confirmed) == self.day(now):
                    conn.execute('DELETE FROM proactive_quota WHERE send_key=? AND day<>?', (ticket.send_key,self.day(now)))
                conn.execute('UPDATE proactive_control SET high_utc=? WHERE id=1', (confirmed.isoformat(),))
                conn.commit()
                if fault: fault('after_confirmation')
        except BaseException as exc:
            self.blocked = 'unknown_commit'
            self.unknown_keys.add(ticket.send_key)
            raise UnknownCommit('confirmation_write_failed') from exc
        return mid

    def close(self):
        self.assert_thread()
        self.enabled = False
        self.epoch += 1
        try:
            if self.blocked is None:
                with self.transaction() as conn:
                    now, _, _ = self.sample(conn)
                    conn.execute('UPDATE proactive_control SET high_utc=?,clean_shutdown_utc=? WHERE id=1',
                                 (now.isoformat(),now.isoformat()))
        except (sqlite3.Error, DeliveryBlocked, ValueError):
            pass
        finally:
            self.owner.close()
