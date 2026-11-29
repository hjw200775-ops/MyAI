"""Conservative disclosure subsumption; no generated text or delivery writes."""
import re
from core.expression_quality import clean


def core(text):
    text=re.sub(r'移动到|移至|搬到|搬至|放进|收进|放回|收回|归位','归置',text)
    clauses=[]
    for part in re.split(r'[，。；！？\n]',text):
        part=re.sub(r'^(?:已经|刚刚|现在|目前|已|刚|将|把)+','',part)
        part=re.sub(r'^(?:它们|这些|那些)','',part)
        part=re.sub(r'(?:了|啦)$','',part)
        if re.fullmatch(r'(?:桌面|空间|房间)?(?:已经|现在|目前|已|也|又|更|很|非常|变得|变|恢复|进一步)*(?:清爽|整洁|干净|清净)(?:多|些|不少)*',part):continue
        if re.fullmatch(r'(?:任务|整理|工作)?(?:完成|结束|收尾)(?:完毕)?',part):continue
        value=clean(part)
        if value:clauses.append(value)
    return ''.join(clauses)


def subsumed(progress,previous):
    """Same ordered fact, possibly shortened or followed by a tidy-state note.

    Preserve quantities, object names, destinations and planned/actual status.
    This intentionally makes no general claim of semantic equivalence.
    """
    value=core(progress)
    if not value:return bool(previous)
    if len(value)<4:return False
    planned=bool(re.search(r'准备|打算|下一步|计划(?!表)',progress))
    quantities=set(re.findall(r'(?:第)?[零一二两三四五六七八九十百\d]+(?:份|本|张|个|只|层|格|杯|页)',progress))
    for old in previous:
        if planned!=bool(re.search(r'准备|打算|下一步|计划(?!表)',old)):continue
        if quantities-set(re.findall(r'(?:第)?[零一二两三四五六七八九十百\d]+(?:份|本|张|个|只|层|格|杯|页)',old)):continue
        reference=core(old)
        if not reference:continue
        if value==reference:return True
        # Subsequence matching may omit a negation or transfer its scope to a
        # different object. Only exact canonical matches are safe in that case.
        if planned or re.search(r'没|未|不',progress+old):continue
        cursor=iter(reference)
        if all(any(c==part for c in cursor) for part in value):return True
    return False


def already_shared(c,progress,now,*,activity=None,goal=None):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='proactive_sent'").fetchone():return False
    from core.virtual_world import VirtualWorld
    previous=[]
    for row in c.execute('''SELECT e.*,m.content AS delivered FROM virtual_event e
        JOIN proactive_sent s ON s.send_key=e.shared_send_key
        JOIN messages m ON m.id=s.message_id
        WHERE e.created>=? ORDER BY e.id DESC LIMIT 24''',(now-86400,)):
        if not VirtualWorld.source_valid(c,row['source'],row['origin_cid'],row['source_digest']):continue
        if row['activity_id'] is not None:
            a=c.execute('SELECT * FROM virtual_activity WHERE id=?',(row['activity_id'],)).fetchone()
            if not a or not VirtualWorld.source_valid(c,a['source'],a['origin_cid'],a['source_digest']):continue
        if goal and row['activity_id']==activity and subsumed(goal,[row['delivered']]):return True
        previous.append(row['progress'])
    return subsumed(progress,previous)
