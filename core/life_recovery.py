"""Local life session journal. No model, message body, or delivery authority.

Called by the single-owner runtime, never by read-only chat context creation.
Recovery keeps evidence and receipts, quarantines ambiguous life state, and
retires stale expressions instead of replaying an outgoing backlog.
"""
import math
import uuid


def initialize(c):
    c.executescript('''
        CREATE TABLE IF NOT EXISTS virtual_life_runtime (
            id INTEGER PRIMARY KEY REFERENCES virtual_world_state(id) ON DELETE CASCADE CHECK(id=1),
            token TEXT NOT NULL, status TEXT NOT NULL, started REAL NOT NULL,
            stopped REAL, claim_token TEXT, claim_started REAL,
            backlog_cutoff REAL NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS virtual_life_diagnostic (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            world_id INTEGER NOT NULL DEFAULT 1 REFERENCES virtual_world_state(id) ON DELETE CASCADE,
            created REAL NOT NULL, reason TEXT NOT NULL, activity_id INTEGER);
        CREATE TABLE IF NOT EXISTS virtual_life_quarantine (
            activity_id INTEGER PRIMARY KEY REFERENCES virtual_activity(id) ON DELETE CASCADE,
            reason TEXT NOT NULL, created REAL NOT NULL);
    ''')


def note(c, now, reason, aid=None):
    c.execute('INSERT INTO virtual_life_diagnostic(created,reason,activity_id) VALUES(?,?,?)',(now,reason,aid))
    c.execute('DELETE FROM virtual_life_diagnostic WHERE id NOT IN (SELECT id FROM virtual_life_diagnostic ORDER BY id DESC LIMIT 32)')


def quarantine(c, now):
    from core.virtual_world import VirtualWorld
    from core.life_projection import activity_view
    live=[]
    def hold(aid,reason):
        added=c.execute('INSERT OR IGNORE INTO virtual_life_quarantine VALUES(?,?,?)',(aid,reason,now)).rowcount
        if added:note(c,now,reason,aid)
    for raw in c.execute('SELECT * FROM virtual_activity ORDER BY id').fetchall():
        aid=raw['id']
        if not VirtualWorld.source_valid(c,raw['source'],raw['origin_cid'],raw['source_digest']):
            hold(aid,'invalid_activity_source');continue
        events=[r for r in c.execute('SELECT * FROM virtual_event WHERE activity_id=?',(aid,))
                if VirtualWorld.source_valid(c,r['source'],r['origin_cid'],r['source_digest'])]
        from core.short_reading import material_issue
        if any(material_issue(raw['title'],e['progress'],e['thought']) for e in events):
            hold(aid,'invalid_material_reference');continue
        if not events:
            hold(aid,'missing_activity_evidence');continue
        p=c.execute('SELECT * FROM virtual_activity_plan WHERE activity_id=?',(aid,)).fetchone()
        if p and not c.execute('SELECT 1 FROM virtual_activity_step WHERE event_id=?',(p['event_id'],)).fetchone():
            hold(aid,'incomplete_activity_plan');continue
        projected=[dict(raw)];activity_view(c,projected)
        if (not c.execute('SELECT 1 FROM virtual_life_quarantine WHERE activity_id=?',(aid,)).fetchone()
                and any(raw[k]!=projected[0][k] for k in ('status','stage','updated','due'))):
            note(c,now,'projection_repaired',aid)
        if projected[0]['status']=='active':live.append(aid)
    if len(live)>1:
        for aid in live:hold(aid,'conflicting_active_activities')


def decorate(c,activities,events,interests):
    held={r['activity_id']:r['reason'] for r in c.execute('SELECT * FROM virtual_life_quarantine')}
    for a in activities:
        if a['id'] in held:
            a.update(status='interrupted',phase='interrupted',recovery_reason=held[a['id']])
    # Keep the activity/plan visible for diagnosis, but not evidence for a new
    # public expression or preference. Nothing is deleted from event history.
    events[:]=[e for e in events if e.get('activity_id') not in held]
    interests[:]=[i for i in interests if i.get('_activity_id') not in held]


def start(c,now):
    if not math.isfinite(now):raise ValueError('invalid_recovery_time')
    c.execute('BEGIN IMMEDIATE')
    state=c.execute('SELECT * FROM virtual_world_state WHERE id=1').fetchone()
    if now<state['updated']:raise ValueError('world_clock_rollback')
    old=c.execute('SELECT * FROM virtual_life_runtime WHERE id=1').fetchone()
    if old and now<max(old['started'],old['stopped'] or 0):raise ValueError('world_clock_rollback')
    legacy=c.execute('SELECT 1 FROM virtual_activity LIMIT 1').fetchone()
    recovering=old is not None or legacy is not None
    reason=('clean_restart' if old['status']=='clean' else 'unclean_restart') if old else 'upgrade_recovery' if legacy else 'first_start'
    note(c,now,reason)
    if old and old['claim_token']:note(c,now,'interrupted_plan')
    quarantine(c,now)
    from core.life_projection import reconcile
    reconcile(c)
    if recovering:
        # Revision invalidates even an older task with no new claim token.
        c.execute('''UPDATE virtual_world_state SET revision=revision+1,
            next_due=MAX(next_due,?) WHERE id=1''',(now+900,))
        c.execute('UPDATE virtual_event SET wants_share=0 WHERE created<=? AND shared_send_key IS NULL',(now,))
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='autonomy_thought'").fetchone():
            # DeliveryService has already reconciled UNKNOWN receipts. Never
            # touch its ledger or completed actions here.
            from core.autonomy_waiting import initialize as initialize_origins
            initialize_origins(c)
            # A user's undelivered activity result differs from a timed opening.
            # Reconsider only never-attempted contracts. Sending still requires the
            # regular receipt, boundary, validity and deduplication transaction.
            from core.life_continuity import exists
            recovered_contracts=set()
            if exists(c,'virtual_feedback'):
                from core.virtual_world import VirtualWorld
                from core.short_reading import expected_result
                for thought in c.execute("""SELECT id,world_event FROM autonomy_thought
                        WHERE kind='virtual_world_share' AND attempts=0 AND action_id IS NULL
                        AND expires>? AND (status IN ('held','ready') OR (status='expired' AND reason='restart_expired'))""",(now,)).fetchall():
                    eid=thought['world_event']
                    if not expected_result(c,eid):
                        continue
                    c.execute("UPDATE virtual_event SET wants_share=1 WHERE id=? AND shared_send_key IS NULL",(eid,))
                    if not VirtualWorld.event_valid(c,eid):
                        c.execute("UPDATE virtual_event SET wants_share=0 WHERE id=? AND shared_send_key IS NULL",(eid,))
                        continue
                    recovered_contracts.add(thought["id"])
                    c.execute("UPDATE autonomy_thought SET status='held',reason='awaiting_contract_review' WHERE id=?",(thought['id'],))
            pending=c.execute('''SELECT t.*,o.requested_due,o.exact FROM autonomy_thought t
                LEFT JOIN autonomy_schedule_origin o ON o.thought_id=t.id
                WHERE t.status IN ('held','ready','generating')''').fetchall()
            for row in pending:
                if row['id'] in recovered_contracts:
                    continue
                # due is mutable retry backoff, not the original appointment.
                # An attempted legacy row without an exact origin cannot prove
                # that its future due is more than a postponed failed request.
                original=row['requested_due'] if row['exact']==1 else row['due']
                valid_time=isinstance(original,(int,float)) and math.isfinite(original)
                retire=(row['kind']!='reminder' or row['status']=='generating' or row['expires']<=now
                        or not valid_time or original<=now or (row['attempts']>0 and row['exact']!=1))
                if retire:
                    if row['action_id'] is not None:
                        c.execute("UPDATE pending_actions SET status='cancelled',reviewed_ready=0 WHERE id=? AND status IN ('pending','deferred')",(row['action_id'],))
                    c.execute("UPDATE autonomy_thought SET status='expired',reason='restart_expired',action_id=NULL WHERE id=?",(row['id'],))
                else:
                    c.execute('UPDATE autonomy_thought SET due=MAX(due,?) WHERE id=?',(original,row['id']))
    token=uuid.uuid4().hex
    c.execute('''INSERT INTO virtual_life_runtime(id,token,status,started,backlog_cutoff) VALUES(1,?,'running',?,?)
        ON CONFLICT(id) DO UPDATE SET token=excluded.token,status='running',started=excluded.started,
        stopped=NULL,claim_token=NULL,claim_started=NULL,backlog_cutoff=excluded.backlog_cutoff''',(token,now,now if recovering else 0))
    return token


def stop(c,token,now):
    if not math.isfinite(now):raise ValueError('invalid_recovery_time')
    c.execute('BEGIN IMMEDIATE')
    row=c.execute("SELECT * FROM virtual_life_runtime WHERE id=1 AND token=? AND status='running'",(token,)).fetchone()
    if not row:return False
    if now<row['started']:raise ValueError('world_clock_rollback')
    if row['claim_token']:note(c,now,'clean_cancelled_plan')
    c.execute("UPDATE virtual_life_runtime SET status='clean',stopped=?,claim_token=NULL,claim_started=NULL WHERE id=1",(now,))
    c.execute('UPDATE virtual_world_state SET revision=revision+1 WHERE id=1')
    return True


def claim(c,now):
    row=c.execute("SELECT 1 FROM virtual_life_runtime WHERE id=1 AND status='running'").fetchone()
    if not row:return None
    token=uuid.uuid4().hex
    c.execute('UPDATE virtual_life_runtime SET claim_token=?,claim_started=? WHERE id=1',(token,now))
    return token


def claim_valid(c,token):
    return token is None or bool(c.execute("SELECT 1 FROM virtual_life_runtime WHERE id=1 AND status='running' AND claim_token=?",(token,)).fetchone())


def clear_claim(c):
    c.execute('UPDATE virtual_life_runtime SET claim_token=NULL,claim_started=NULL WHERE id=1')
