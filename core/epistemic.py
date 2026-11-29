"""Shared, bounded evidence states for chat, proactive review and automatic memory.

This is conservative source bookkeeping, not a general Chinese entailment model.
No provider, database connection, delivery permission or persistent state lives here.
"""
import hashlib
import json
import re

START='【信息状态】'
END='【信息状态结束】'

FACT_RETRY_HINTS = {
    'unsupported_user_quote': '不要代替用户回忆或引用未说过的话，直接回应用户最新的原话。',
    'unconfirmed_completion': '保留尚未开始或完成的状态，未来情形用明确的条件表达。',
    'unsupported_user_fact': '只承接已确认的用户信息；设想用明确的条件表达，不断言现状。',
    'unsupported_real_self_experience': '去掉没有依据的现实经历，表达看法或明确的设想。',
    'unsupported_real_observation': '不要声称亲眼观察过用户，回应对方实际提供的信息。',
}

# Keep the SQL candidate filter aligned with the explicit correction grammar.
CORRECTION_FILTER="(content LIKE '%不%' OR content LIKE '%没%' OR content LIKE '%更正%' OR content LIKE '%说错%' OR content LIKE '%改为%' OR content LIKE '%改成%')"


def fiction_requested(text):
    return bool(re.search(r'角色扮演|扮演|虚构|(?:编|写)(?:个|一段|一个)?(?:故事|小说)|开玩笑|想象你|假设你|(?:假设|想象).*虚拟',str(text)))


def state_of(text):
    text=str(text)
    if fiction_requested(text):return 'fiction'
    if re.search(r'假设|如果|假如|要是|倘若|万一',text):return 'hypothesis'
    if re.search(r'不确定|不知道|尚未确认|还没确认|也许|可能|或许|大概|我猜|听说|据说|有人说|朋友说|似乎|估计',text):return 'unknown'
    if re.search(r'希望|但愿|梦想',text):return 'wish'
    if re.search(r'打算|计划|准备|想(?:去|学|做|开|试|找|买|办)',text):return 'plan'
    if re.search(r'正在|正(?:在)?(?:做|学|看|写|吃)|现在在',text):return 'ongoing'
    if re.search(r'已经|做完|完成|做好',text):return 'fact'
    if re.search(r'将来|以后|下次|明天|周末|(?:做好|做完|结束)后',text):return 'plan'
    return 'fact'


def clauses(text):
    return [s.strip() for s in re.split(r'[，。；！？\n!?;]',str(text)) if s.strip()]


def canonical(text):
    text=re.sub(r'^(?:现实中|现实里)?(?:用户|你|我)','',str(text).strip())
    text=re.sub(r'^(?:的)?(?:名字是|名字叫|姓名是|叫)','姓名',text)
    text=text.replace('做好','做完')
    text=re.sub(r'已经|刚刚|刚才|现在|确实|真的|了|过','',text)
    return re.sub(r'[\W_]','',text)


def literal_support(claim,source):
    key=canonical(claim);evidence=canonical(source)
    if not key or key not in evidence:return False
    # A positive substring inside a negative statement is not support.
    if re.search(r'(?:不|没|没有|并非|不是)(?:再)?'+re.escape(key),evidence):return False
    return not re.search(r'不是不|没有不',evidence)


def contradicted(old, newer):
    """Only explicit negative/correction spans invalidate matching evidence.

    No sentiment inference and no "latest message invalidates everything" rule.
    """
    if state_of(newer) in ('fiction','hypothesis','unknown'):return False
    if re.search(r'更正|说错|改为|改成',newer):
        def slots(value):
            result={}
            for part in clauses(value):
                match=re.match(r'^(姓名|住在|居住在)(.+)',canonical(part))
                if match:result[match[1]]=match[2]
            return result
        old_slots,new_slots=slots(old),slots(newer)
        if any(key in new_slots and new_slots[key]!=value for key,value in old_slots.items()):return True
    for part in clauses(newer):
        match=re.search(r'(?:我|用户)?(?:并)?(?:不再|没有|并非|不是|没|不)(.+)',part)
        if not match:continue
        target=canonical(match[1])
        if any(len(target)>=2 and target in canonical(previous) and not re.search(r'不|没',previous) for previous in clauses(old)):return True
    return False


def records_for_history(history):
    users=[r for r in history if r.get('role')=='user' and isinstance(r.get('content'),str)]
    records=[]
    for index,row in enumerate(users):
        text=row['content'];fiction=False
        for part in clauses(text):
            if re.match(r'现实中|现实里',part):fiction=False
            elif fiction_requested(part):fiction=True
            state='fiction' if fiction else state_of(part)
            records.append({'text':part,'state':state,'world':'imagined' if state in ('fiction','hypothesis') else 'user',
                'current':index==len(users)-1,
                'valid':not any(contradicted(part,later['content']) for later in users[index+1:])})
    return records


def memory_records(conn,query='',*,now=None):
    """Surface usable persisted sources without promoting legacy provenance."""
    from core.dialogue_context import relevance
    from foundation_time import foundation_clock
    from time_context import parse_timestamp
    from core import research_recall
    now=foundation_clock.now() if now is None else now
    result=[]
    for row in conn.execute("SELECT * FROM memories WHERE retention_status='active' AND retention_category NOT IN ('inferred_trait_or_value','sensitive_inference')"):
        expiry=parse_timestamp(row['expires_at'])
        if row['expires_at'] is not None and (expiry is None or expiry<=now):continue
        if not memory_current(conn,row):continue
        try:meta=json.loads(row['metadata'])
        except (ValueError,TypeError):meta={}
        origin=meta.get('origin') if isinstance(meta,dict) else None
        if origin=='automatic_user_span' and not source_current(conn,meta.get('source_message_id'),meta.get('source_digest'),meta.get('source_conversation_id'),claim=meta.get('source_span')):continue
        state=meta.get('epistemic_state',state_of(row['content'])) if origin in ('automatic_user_span','manual_user_entry') else 'unknown'
        record={'text':row['content'],'state':state,'world':'user','valid':True,'origin':'memory','current':False}
        if (research_recall.active() and origin=='automatic_user_span' and row['expires_at'] is None
            and meta.get('trust')=='user_stated_not_observed'):
            record['recall_source']={'event':meta.get('source_message_id'),'span':meta.get('source_span')}
        result.append(record)
    return sorted(result,key=lambda r:relevance(r['text'],query),reverse=True)[:6]


def packet(history,memories=()):
    records=records_for_history(history)
    return START+json.dumps([*memories,*records[-16:]],ensure_ascii=False)+END+(
        '\n用户陈述不等于亲眼观察；计划、愿望、假设、未知不能升级为已发生事实。'
        'valid为false的原话仅作已被纠正的历史，不继续引用为事实。'
        '可以自然讨论计划、猜测、假设和角色扮演；想象不写成用户现实记忆。'
        '没有证据时可以询问或表达不确定，不需要拒绝正常聊天。')


def read_records(messages):
    system=messages[0].get('content','') if messages else ''
    if isinstance(system,str) and START in system and END in system:
        try:
            value=json.loads(system.split(START,1)[1].split(END,1)[0])
            if isinstance(value,list):return value
        except (ValueError,TypeError):pass
    return records_for_history(messages[1:])


def reply_issue(text,records,query=''):
    """Catch explicit unsupported real-user assertions, not mere topic overlap.

    Questions and properly scoped uncertainty remain conversational. A modal in
    one clause never grants permission to an independent factual next clause.
    """
    fiction=fiction_requested(query)
    active=[r for r in records if r.get('valid',True) and r.get('world')=='user']
    for part in clauses(text):
        if fiction and not re.search(r'现实中|现实里|真实世界',part):continue
        report=re.search(r'你(?:之前|以前|刚才|刚|曾经)?(?:说过|提过|提到|说)([你我](?:已经|打算|想|住在|正在|在|喜欢|去).*)',part)
        if report:
            if any(literal_support(report[1],r['text']) for r in active):continue
            return 'unsupported_user_quote'
        if state_of(part) in ('hypothesis','fiction','unknown','wish','plan'):
            modal=re.search(r'如果|假设|假如|要是|想象|也许|可能|或许|大概|我猜|不确定|希望|打算|计划|准备|想',part)
            assertion=re.search(r'(?:你|用户)(?:已经|正在|现在|在|住在)|已经',part)
            if assertion is None or (modal and modal.start()<assertion.start()):continue
        if re.search(r'记忆里|记录里|印象里',part) and any(r.get('origin')=='memory' and r.get('valid',True) and canonical(r['text']) in canonical(part) for r in records):continue
        if re.search(r'吗$|是不是|有没有|是否|你觉得|你想|你会不会|你愿意',part):continue
        # A bounded choice or explicit conditional preference does not assert
        # that the user already holds either preference.
        if re.fullmatch(r'(?:那|所以)?你(?:更)?(?:喜欢|偏好)[^，。]{1,28}(?:还是|或是)[^，。]{1,28}',part) or re.fullmatch(
                r'你(?:更)?(?:喜欢|偏好)[^，。]{1,24}的话',part):
            if not re.search(r'已经|正在|刚才|昨天|做完|做好|完成|开业',part):
                continue
        question=re.search(r'(?:喜欢|想要|选|住在|在|去)(?:哪(?:里|种|个|儿)|什么)',part)
        if question and not re.search(r'已经|做完|做好|完成|开业',part[:question.start()]):continue
        if re.search(r'现实中|现实里|真实世界',part) and '我' in part and re.search(r'昨晚|昨天|已经|去了|去过|开了',part):return 'unsupported_real_self_experience'
        if re.search(r'我(?:刚|昨天|昨晚|已经|亲眼).{0,10}(?:你家|看到你|看过你|见到你)',part):return 'unsupported_real_observation'
        subject=re.search(r'(?:现实中|现实里)?(?:用户|你)(?:的[\u4e00-\u9fff]{1,5})?(?:已经|刚刚|刚才|刚|昨天|昨晚|现在|正在|在|住在|去过|去了|做完|做了|开了|喜欢|不喜欢|不在|没有)',part)
        if not subject:
            if re.search(r'已经|做完|做好|完成|开业',part):
                def grams(value):
                    value=canonical(value)
                    return {value[i:i+2] for i in range(len(value)-1)}-{
                        '已经','做完','完成','做好','打算','计划','准备','希望','周末','明天','现在'}
                pending=[r for r in records if r.get('valid',True) and r['state'] in ('plan','wish','hypothesis','unknown','ongoing')]
                if any(grams(part)&grams(r['text']) for r in pending) and not any(literal_support(part,r['text']) for r in active if r['state']=='fact'):
                    return 'unconfirmed_completion'
            continue
        claim=part[subject.start():]
        claim=re.sub(r'^(?:现实中|现实里)','',claim)
        key=canonical(claim)
        completed=bool(re.search(r'已经|做完|做好|完成|开业',claim))
        current=bool(re.search(r'正在|现在',claim))
        supported=any(r['state'] in ('fact','ongoing') and (not completed or r['state']=='fact')
                      and (not current or r.get('current',False))
                      and literal_support(claim,r['text']) for r in active)
        if not supported:return 'unsupported_user_fact'
    return ''


def source_digest(row):
    return hashlib.sha256((row['content']+'\0'+row['created_at']).encode()).hexdigest()


def source_current(conn,source_id,digest,cid=None,claim=None):
    row=conn.execute("SELECT * FROM messages WHERE id=? AND role='user'",(source_id,)).fetchone()
    if row is None or (cid is not None and row['conversation_id']!=cid) or source_digest(row)!=digest:return False
    later=conn.execute("SELECT content FROM messages WHERE id>? AND role='user' AND "+CORRECTION_FILTER,(source_id,)).fetchall()
    return not any(contradicted(claim or row['content'],r[0]) for r in later)


def memory_current(conn,row):
    """The same read-only provenance gate also serves proactive snapshots."""
    try:meta=json.loads(row['metadata'])
    except (ValueError,TypeError):return True  # Preserve untyped legacy data, never certify it.
    if not isinstance(meta,dict):return True
    if meta.get('origin')=='automatic_user_span':
        return source_current(conn,meta.get('source_message_id'),meta.get('source_digest'),meta.get('source_conversation_id'),claim=meta.get('source_span'))
    if meta.get('origin')=='manual_user_entry':
        from time_context import parse_timestamp
        stamp=parse_timestamp(row['updated_at'])
        for message in conn.execute("SELECT content,created_at FROM messages WHERE role='user' AND "+CORRECTION_FILTER):
            when=parse_timestamp(message['created_at'])
            if stamp is not None and when is not None and when>=stamp and contradicted(row['content'],message['content']):return False
    return True


def memory_supported(content,source):
    return memory_source_span(content,source) is not None


def memory_source_span(content,source):
    # Classify the supporting clause, not an unrelated plan in the same turn.
    for record in records_for_history([{'role':'user','content':source}]):
        if record['world']!='user' or record['state'] in ('unknown','wish'):continue
        if record['state'] in ('plan','ongoing') and state_of(content)!=record['state']:continue
        if literal_support(content,record['text']):return record['text']
    return None
