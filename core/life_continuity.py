"""Finite fictional activities and event-backed preferences; no delivery authority."""
from core.expression_quality import clean, repeats


def initialize(c):
    c.executescript('''
        CREATE TABLE IF NOT EXISTS virtual_note_text (
            event_id INTEGER PRIMARY KEY REFERENCES virtual_event(id) ON DELETE CASCADE,
            content TEXT NOT NULL, following TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS virtual_activity_plan (
            activity_id INTEGER PRIMARY KEY REFERENCES virtual_activity(id) ON DELETE CASCADE,
            next_step TEXT NOT NULL, done_when TEXT NOT NULL,
            event_id INTEGER NOT NULL REFERENCES virtual_event(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS virtual_preference_event (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL, before_value REAL, after_value REAL NOT NULL,
            proposed_value REAL NOT NULL, reason TEXT NOT NULL,
            event_id INTEGER NOT NULL REFERENCES virtual_event(id) ON DELETE CASCADE,
            created REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS virtual_preference_label ON virtual_preference_event(label,id);
        CREATE TABLE IF NOT EXISTS virtual_activity_step (
            event_id INTEGER PRIMARY KEY REFERENCES virtual_event(id) ON DELETE CASCADE,
            step_taken TEXT NOT NULL, outcome TEXT NOT NULL);
    ''')
    for name,kind in (('next_step',"TEXT NOT NULL DEFAULT ''"),('done_when',"TEXT NOT NULL DEFAULT ''"),('next_due','REAL NOT NULL DEFAULT 0')):
        if name not in {row['name'] for row in c.execute('PRAGMA table_info(virtual_activity_step)')}:
            c.execute('ALTER TABLE virtual_activity_step ADD COLUMN '+name+' '+kind)
    c.execute('''CREATE TABLE IF NOT EXISTS virtual_preference_seed (
        label TEXT PRIMARY KEY, preference REAL NOT NULL, reason TEXT NOT NULL,
        activity_id INTEGER NOT NULL REFERENCES virtual_activity(id) ON DELETE CASCADE, created REAL NOT NULL)''')
    c.execute('''INSERT OR IGNORE INTO virtual_preference_seed SELECT label,preference,reason,activity_id,updated FROM virtual_interest i
        WHERE NOT EXISTS(SELECT 1 FROM virtual_preference_event p WHERE p.label=i.label)''')


def exists(c, table):
    return bool(c.execute('SELECT 1 FROM sqlite_master WHERE type=? AND name=?',('table',table)).fetchone())


def enrich(c, activities, interests):
    # Ordinary chat can read a legacy database before the runtime migrates it.
    if not exists(c,'virtual_activity_step') or not exists(c,'virtual_preference_seed'):
        for activity in activities:activity.update(next_step='',done_when='')
        return
    from core.life_projection import activity_view,preference_view
    activity_view(c,activities)
    interests[:]=preference_view(c,interests)


def transition_issue(snapshot, plan, now):
    """New structured plans cannot silently recycle completed work.

    Legacy records have no invented next step. A new planner fills it when it
    next continues the activity. Elapsed time never completes an activity.
    """
    from core.short_reading import material_issue
    parent=next((a for a in snapshot.get('activities',()) if a['id']==plan.get('activity_id')), {})
    material_error=material_issue(parent.get('title','')+' '+plan.get('title',''),*(plan.get(k,'') for k in ('progress','thought','purpose','step_taken','next_step','done_when','question')))
    if material_error:
        return material_error
    if 'done_when' not in plan:
        return ''  # Legacy extension/import format; generation requires v1.7.3 fields.
    action=plan['action'];aid=plan['activity_id']
    active=next((a for a in snapshot.get('activities',()) if a['status'] in ('active','planned')),None)
    if active and active['status']=='planned' and action not in ('continue','abandon'):
        return 'invalid_activity_transition'
    if action=='start':
        if active or aid is not None:
            return 'invalid_activity_transition'
        if clean(plan['title']) in ('小悠的一天','我的一天','日常生活','日常小事','做点事情','小悠的日常'):
            return 'vague_activity_title'
        for old in snapshot.get('activities',()):
            if old['status'] in ('completed','abandoned') and now-old['updated']<21600 and clean(old['title'])==clean(plan['title']):
                return 'repeated_activity_start'
    elif action in ('continue','blocked','complete','abandon'):
        if not active or active['id']!=aid:
            return 'invalid_activity_transition'
    if action not in ('rest',):
        if action=='start' and plan['done_when'].strip().endswith(('之后','以后','然后','后')):
            return 'vague_activity_goal'
        if len(clean(plan['done_when']))<4 or (action not in ('complete','abandon') and not plan['next_step']):
            return 'missing_activity_plan'
        if action in ('complete','abandon') and plan['next_step']:
            return 'incomplete_activity_close'
        if action not in ('complete','abandon') and (len(clean(plan['next_step']))<4 or clean(plan['next_step']).casefold() in ('继续整理','继续处理','继续做事','下次再说','再想一想','continue','none','null','nil','na','无','没有','暂无','待定','不适用')):
            return 'vague_activity_step'
    if active and aid==active['id'] and action in ('continue','blocked') and active['stage']>=4:
        return 'activity_needs_resolution'
    if active and aid==active['id'] and active.get('done_when') and action!='rest' and plan['done_when']!=active['done_when']:
        return 'activity_goal_changed'
    if 'step_taken' in plan:
        if action=='complete':
            import re
            if re.match(r'^(?:打算|准备|想|计划|如果|还没|尚未|并未)',plan['progress']):
                return 'inconsistent_activity_outcome'
        from core.dialogue_context import terms
        if action in ('start','continue','blocked','complete'):
            if len(clean(plan['step_taken']))<4:
                return 'missing_activity_step'
            if action in ('start','continue') and clean(plan['next_step'])==clean(plan['step_taken']):
                return 'repeated_activity_step'
            if active and aid==active['id'] and active.get('next_step') and plan['step_taken']!=active['next_step']:
                return 'activity_step_changed'
            # Internal step/result pairs may change Chinese word order, e.g.
            # 取书 -> 取下三本旧书. Keep a local object/action trace; the entire
            # plan still goes through the independent world reviewer.
            shared=(set(clean(plan['progress']))&set(clean(plan['step_taken'])))-set('开始继续准备打算把将先再一的了做本次这')
            if not terms(plan['progress'])&terms(plan['step_taken']) and len(shared)<2:
                return 'unrelated_activity_result'
            if action in ('continue','blocked') and any(e.get('step_taken')==plan['step_taken'] and e.get('outcome') in ('progressed','finished')
                                         for e in snapshot.get('events',()) if e.get('activity_id')==aid):
                return 'repeated_activity_step'
        if (action=='complete') != (plan['outcome']=='finished'):
            return 'inconsistent_activity_outcome'
        if action=='rest' and plan['outcome']!='resting':
            return 'inconsistent_activity_outcome'
        if action=='abandon' and plan['outcome']!='blocked':
            return 'inconsistent_activity_outcome'
    if action in ('start','continue','blocked'):
        from core.life_reply_context import completed_step_issue
        if completed_step_issue(plan['next_step'],{'progress':plan['progress']}):
            return 'repeated_activity_step'
        previous=[e['progress'] for e in snapshot.get('events',()) if e.get('activity_id')==aid
                  and e.get('kind')!='plan' and e.get('step_taken')!='写下活动打算']
        from core.event_novelty import subsumed
        if repeats(plan['progress'],previous) or subsumed(plan['progress'],previous):
            return 'repeated_world_step'
    return ''


def save_plan(c, aid, eid, plan):
    if 'step_taken' in plan:
        c.execute('''INSERT INTO virtual_activity_step(event_id,step_taken,outcome,next_step,done_when,next_due) VALUES(?,?,?,?,?,?)''',
                  (eid,plan['step_taken'],plan['outcome'],plan['next_step'],plan['done_when'],
                   c.execute('SELECT created FROM virtual_event WHERE id=?',(eid,)).fetchone()[0]+plan['next_minutes']*60))
    if aid is not None and 'done_when' in plan and plan['action']!='rest':
        c.execute('''INSERT INTO virtual_activity_plan VALUES(?,?,?,?) ON CONFLICT(activity_id) DO UPDATE SET
            next_step=excluded.next_step,done_when=excluded.done_when,event_id=excluded.event_id''',
            (aid,plan['next_step'],plan['done_when'],eid))


def save_preference(c, interest, aid, eid, plan, now):
    if interest is None or aid is None or plan['action'] in ('rest','reflect'):
        return
    from core.dialogue_context import relevance
    from core.character_state import preference_allowed
    if not preference_allowed(interest,plan):return
    label=interest['label'].strip();reason=interest['reason'].strip();target=interest['preference']
    old=c.execute('SELECT preference,reason FROM virtual_interest WHERE label=?',(label,)).fetchone()
    before=old['preference'] if old else None
    # An opposite observation needs a reason related to this actual fictional
    # event. Mere agreement with a user is not new world evidence.
    if old and before*target<0 and not relevance(reason,plan['progress']+' '+plan['thought']):
        return
    after=target if old is None else before+max(-.2,min(.2,(target-before)*.3))
    stance_reason=(old['reason'] if old and before*target<0 and before*after>0 else reason)
    c.execute('''INSERT INTO virtual_interest VALUES(?,?,?,?,?) ON CONFLICT(label) DO UPDATE SET
        preference=excluded.preference,reason=excluded.reason,activity_id=excluded.activity_id,updated=excluded.updated''',
        (label,after,stance_reason,aid,now))
    c.execute('INSERT INTO virtual_preference_event(label,before_value,after_value,proposed_value,reason,event_id,created) VALUES(?,?,?,?,?,?,?)',
              (label,before,after,target,reason,eid,now))


def dialogue_intent(c, cid, snapshot):
    """A saved future proposal, never an invented completed action.

    The real receipt anchors the activity. A topic change, deleted source or
    edited assistant message invalidates this view just like other chat context.
    """
    import re
    from core.dialogue_context import frame_for
    from core.virtual_world import fingerprint
    active=next((a for a in snapshot.get('activities',()) if a['status']=='active'),None)
    if not active:
        return None
    row=c.execute('''SELECT s.message_id FROM proactive_sent s JOIN virtual_event e ON e.shared_send_key=s.send_key
        JOIN messages m ON m.id=s.message_id WHERE m.conversation_id=? AND e.activity_id=? ORDER BY m.id DESC LIMIT 1''',
        (cid,active['id'])).fetchone()
    if not row:
        return None
    history=[dict(r) for r in c.execute('SELECT * FROM messages WHERE conversation_id=? AND id>=? ORDER BY id LIMIT 20',(cid,row[0]))]
    if len(history)>=20:
        return None
    latest=None
    for i,message in enumerate(history):
        if message['role']=='user' and frame_for(history[:i+1]).mode not in ('continue','answer','disagree','ack'):
            return None
        if message['role']=='assistant' and message['id']!=row[0]:
            fragments=re.findall(r'(?:我(?:打算|想试|准备)|(?:下次|接下来)(?:我|想|打算|准备))[^。！？!?\n]{2,100}',message['content'])
            if fragments:
                latest={'message_id':message['id'],'digest':fingerprint(message),'activity_id':active['id'],
                        'proposal':'；'.join(fragments[:2])[:160]}
    return latest


def intent_valid(c, intent, cid):
    if not intent:
        return True
    from core.virtual_world import fingerprint
    row=c.execute("SELECT * FROM messages WHERE id=? AND conversation_id=? AND role='assistant'",(intent['message_id'],cid)).fetchone()
    return bool(row and fingerprint(row)==intent['digest'])
