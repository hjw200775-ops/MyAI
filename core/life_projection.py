"""Rebuild derived life views from surviving, source-valid events."""
def valid(c,row):
    from core.virtual_world import VirtualWorld
    return VirtualWorld.source_valid(c,row['source'],row['origin_cid'],row['source_digest'])


def activity_view(c,activities):
    for activity in activities:
        rows=[dict(r) for r in c.execute('''SELECT e.*,s.step_taken,s.outcome,s.next_step,s.done_when,s.next_due
            FROM virtual_event e LEFT JOIN virtual_activity_step s ON s.event_id=e.id
            WHERE e.activity_id=? ORDER BY e.id''',(activity['id'],)) if valid(c,r)]
        if not rows:
            activity.update(next_step='',done_when='',phase='interrupted');continue
        # Legacy rows acquire no invented completion condition. Their existing
        # progress remains readable until the next real structured proposal.
        planned=next((r for r in reversed(rows) if r['kind']!='rest' and r['done_when']),None)
        activity.update(next_step=planned['next_step'] if planned else '',done_when=planned['done_when'] if planned else '')
        activity['status']='planned' if rows[0]['kind']=='plan' else 'active'
        stage=0
        for row in rows:
            if row['kind'] in ('start','continue'):activity['status']='active'
            if row['kind']=='complete':activity['status']='completed'
            elif row['kind']=='abandon':activity['status']='abandoned'
            if row['kind'] in ('start','continue','blocked','complete','abandon') or row['step_taken'] is None:
                stage+=1
        activity['stage']=max(0 if activity['status']=='planned' else 1,stage);activity['updated']=rows[-1]['created']
        if rows[-1]['next_due']:
            activity['due']=rows[-1]['next_due']
        activity['phase']={'completed':'completed','abandoned':'cancelled','planned':'planned'}.get(activity['status'],'active')
        last_step=next((r['kind'] for r in reversed(rows) if r['kind'] in ('start','continue','blocked','rest','complete','abandon')),'')
        if activity['status']=='active' and last_step in ('blocked','rest'):activity['phase']='waiting'
    active=sorted((a for a in activities if a['status']=='active'),key=lambda a:a['created'],reverse=True)
    for activity in active[1:]:
        activity.update(status='interrupted',phase='interrupted')


def preference_view(c,fallback):
    result={};managed=set()
    for row in c.execute('''SELECT s.*,a.source,a.origin_cid,a.source_digest FROM virtual_preference_seed s
        JOIN virtual_activity a ON a.id=s.activity_id'''):
        managed.add(row['label'])
        if valid(c,row):result[row['label']]={'label':row['label'],'preference':row['preference'],'reason':row['reason'],
                                            '_activity_id':row['activity_id'],'_updated':row['created'],'experiences':[],
                                            'world':'character','stability':'legacy','support_event_ids':[],
                                            'updated_at':row['created']}
    observations={}
    for row in c.execute('''SELECT p.*,e.activity_id,e.source,e.origin_cid,e.source_digest,e.kind,e.progress,e.thought FROM virtual_preference_event p
        JOIN virtual_event e ON e.id=p.event_id ORDER BY p.id'''):
        label=row['label'];managed.add(label)
        activity=c.execute('SELECT * FROM virtual_activity WHERE id=?',(row['activity_id'],)).fetchone()
        if not valid(c,row) or not activity or not valid(c,activity):continue
        from core.character_state import preference_allowed
        if not preference_allowed({'label':label,'reason':row['reason']},dict(row)):continue
        old=result.get(label);before=old['preference'] if old else None;target=row['proposed_value']
        after=target if old is None else before+max(-.2,min(.2,(target-before)*.3))
        reason=old['reason'] if old and before*target<0 and before*after>0 else row['reason']
        experiences=([{'event_id':row['event_id'],'reason':row['reason'],
            'changed_direction':before is not None and before*after<0}]+(old.get('experiences',[]) if old else []))[:3]
        result[label]={'label':label,'preference':after,'reason':reason,'_activity_id':row['activity_id'],
                       '_updated':row['created'],'experiences':experiences}
        seen=observations.setdefault(label,{});seen[row['event_id']]=row['proposed_value']
        support=[eid for eid,value in seen.items() if value*after>0]
        result[label].update(world='character',stability='stable' if len(support)>=2 else 'temporary',
                             support_event_ids=support[-8:],updated_at=row['created'])
    for old in fallback:
        if old['label'] not in managed:result[old['label']]=old
    return sorted(result.values(),key=lambda r:r.get('_updated',0),reverse=True)[:24]


def reconcile(c):
    """Repair caches after source edits/deletions, without making life events."""
    from core.virtual_world import VirtualWorld
    snapshot=VirtualWorld.read(c);changed=False
    for activity in snapshot['activities']:
        row=c.execute('SELECT * FROM virtual_activity WHERE id=?',(activity['id'],)).fetchone()
        keys=('status','stage','updated','due')
        if any(row[k]!=activity[k] for k in keys):
            c.execute('UPDATE virtual_activity SET status=?,stage=?,updated=?,due=? WHERE id=?',
                      tuple(activity[k] for k in keys)+(activity['id'],));changed=True
    projected={p['label']:p for p in snapshot['interests']}
    current={r['label']:dict(r) for r in c.execute('SELECT * FROM virtual_interest')}
    for label,row in current.items():
        if label not in projected:c.execute('DELETE FROM virtual_interest WHERE label=?',(label,));changed=True
    for label,item in projected.items():
        old=current.get(label)
        aid=item.get('_activity_id',old['activity_id'] if old else None)
        if aid is None:continue
        values=(item['preference'],item['reason'],aid,item.get('_updated',old['updated'] if old else 0))
        if old is None or tuple(old[k] for k in ('preference','reason','activity_id','updated'))!=values:
            c.execute('''INSERT INTO virtual_interest VALUES(?,?,?,?,?) ON CONFLICT(label) DO UPDATE SET
                preference=excluded.preference,reason=excluded.reason,activity_id=excluded.activity_id,updated=excluded.updated''',
                (label,)+values);changed=True
    if changed:c.execute('UPDATE virtual_world_state SET revision=revision+1 WHERE id=1')


def provenance(c):
    # Private proposals only read bounded current life facts. Extra retained
    # proofs are conservative: unrelated edits may cancel a proposal, never send
    # one with invalidated source evidence.
    result=set()
    for table in ('virtual_event','virtual_activity'):
        for row in c.execute('SELECT source,origin_cid,source_digest FROM '+table+' ORDER BY id DESC'):
            if valid(c,row):result.add((row['source'],row['origin_cid'],row['source_digest']))
    for row in c.execute('''SELECT a.source,a.origin_cid,a.source_digest FROM virtual_preference_seed s
        JOIN virtual_activity a ON a.id=s.activity_id'''):
        if valid(c,row):result.add((row['source'],row['origin_cid'],row['source_digest']))
    return list(result)


def provenance_valid(c,proofs):
    from core.virtual_world import VirtualWorld
    return all(VirtualWorld.source_valid(c,source,cid,digest) for source,cid,digest in proofs)
