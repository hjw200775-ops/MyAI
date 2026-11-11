"""Evidence-derived character views, separate from user facts and permissions."""
import json
import re
import time

START='【有效角色状态】'
END='【有效角色状态结束】'


def preference_allowed(interest, event):
    from core.dialogue_context import relevance
    if event.get('action',event.get('kind')) in ('rest','reflect'):return False
    reason=str(interest.get('reason',''))
    if re.search(r'用户|听你的|听对方|你喜欢|你不喜欢|保持一致|讨好|迎合|建议|猜测|推断|也许|可能|大概',reason):return False
    if re.search(r'今天|现在|此刻|暂时',reason) and re.search(r'心情|生气|难过|情绪',reason):return False
    return bool(relevance(str(interest.get('label',''))+' '+reason,
                          str(event.get('progress',''))+' '+str(event.get('thought',''))))


def preference_description(item):
    kind={'stable':'长期偏好','temporary':'临时兴趣，未确认为长期偏好','legacy':'历史记录，尚未重新确认'}.get(item.get('stability'),'历史记录，尚未重新确认')
    stance='比较喜欢' if item['preference']>.2 else '不太喜欢' if item['preference']<-.2 else '还在摸索'
    return kind+'：'+item['label']+'，'+stance+'；依据：'+item['reason']


def world_expression(world,now=None):
    now=time.time() if now is None else now
    recent=[e for e in world.get('events',()) if 0<=now-e.get('created',0)<1800]
    if not recent:return ''
    event=max(recent,key=lambda e:e['id'])
    return {'blocked':'最近虚拟步骤遇阻，语气可以有点受挫，不迁怒用户。',
            'complete':'最近虚拟活动完成，语气可以轻快，不编新经历。',
            'rest':'最近在虚拟生活里暂歇，表达可以放松。'}.get(event.get('kind'),'')


def packet(world,mood,*,now=None):
    from core.dialogue_context import mood_note
    return {'world':'character','preferences':[
        {'label':i['label'],'preference':i['preference'],'stability':i.get('stability','legacy'),
         'basis':i['reason'][:120],'updated_at':i.get('updated_at'),
         'description':preference_description(i)} for i in world.get('interests',())[:4]],
        # Keep narrative detail bounded without dropping consistency checks for
        # stable preferences outside that four-item display/prompt window.
        'stable_preferences':[{'label':i['label'],'preference':i['preference'],'stability':'stable'}
            for i in world.get('interests',())[:24] if i.get('stability')=='stable'],
        'expression':{'interaction':mood_note(mood),'virtual':world_expression(world,now)}}


def render(value):
    return START+json.dumps(value,ensure_ascii=False)+END


def read(system):
    # Rendered data occupies one standalone line after quoted external inputs.
    # Markers inside JSON strings are ordinary data, not packet delimiters.
    for line in reversed(system.splitlines()):
        if not (line.startswith(START) and line.endswith(END)):continue
        try:
            value=json.loads(line[len(START):-len(END)])
            if isinstance(value,dict) and value.get('world')=='character':return value
        except (ValueError,TypeError):continue
    return {}


def current(c,*,optional=False):
    from emotion import get_emotion
    from core.virtual_world import VirtualWorld
    import sqlite3
    exists=c.execute("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('virtual_world_state','virtual_activity','virtual_event','virtual_interest')").fetchone()[0]==4
    try:world=VirtualWorld.read(c) if exists else {}
    except (sqlite3.Error,ValueError,TypeError):
        if not optional:raise
        result=packet({},get_emotion());result['availability']='unavailable';return result
    return packet(world,get_emotion())


def reply_issue(text,state):
    """Only explicit enduring preference inversions, not ordinary disagreement.

    Source-backed state may itself change; a passing reply cannot write it.
    Current feelings, deliberation, fiction and questions are not permanent views.
    """
    for item in (*state.get('preferences',()),*state.get('stable_preferences',())):
        if item.get('stability')!='stable':continue
        label=re.escape(item['label'])
        for clause in re.split(r'[。！!\n]',text):
            pattern=(r'(?:^|[，,])我(?:(?:一直|从来|根本)?不喜欢|已经不再喜欢)' if item['preference']>.2 else
                     r'(?:^|[，,])我(?:一直|从来|根本)?(?:很|特别)?喜欢' if item['preference']<-.2 else None)
            match=re.search(pattern+label,clause) if pattern else None
            if not match:continue
            if re.search(r'假设|假如|如果|也许|可能',clause[:match.start()]):continue
            if re.match(r'^(?:吗|么|呢)?[？?]',clause[match.end():]):continue
            return 'unsupported_character_flip'
    return ''
