"""Opt-in, source-bound direct recall for the R001 reply experiment."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import re

from core.epistemic import literal_support, state_of

_trace = ContextVar('research_recall_trace', default=None)
_DIRECT = {
    'weather': r'我(?:平时|常年)?(?:更|最)?喜欢(?:哪种|什么)天气',
    'pet': r'我(?:长期|平时)?养的(?:是)?(?:什么宠物|什么动物|哪种宠物)',
    'workplace': r'我(?:长期|平时)?(?:在)?(?:哪座城市|哪儿|哪里|哪个城市)工作',
    'residence': r'我(?:现在|长期)?(?:长)?住(?:在)?(?:哪里|哪儿|哪座城市)',
    'tea': r'我(?:平时|长期)?(?:更|最)?(?:喜欢|偏爱)(?:哪种|什么)茶',
    'interest': r'我(?:钟情|偏爱)多年的(?:东西|爱好)(?:是)?什么',
    'activity': r'我(?:平时|一直|长期)(?:喜欢|爱)做什么',
    'general_preference': r'我(?:平时|一直|长期)(?:喜欢|爱)什么',
}
_SELF_CLAIM = re.compile(
    r'^(?:其实|当然|不过|平时)?(?:小悠|我)(?:自己|也|确实|其实|长期|平时|一直|现在|更|最)*'
    r'(?:在.{1,12}工作|住在|养(?:的)?|(?:更)?喜欢|偏爱|钟情|爱做)'
)


@contextmanager
def enabled(observer):
    token = _trace.set(observer)
    try:
        yield
    finally:
        _trace.reset(token)


def active():
    return _trace.get() is not None


def direct_domain(query):
    query = re.sub(r'^如果你没有仍然有效的记忆[，,]就说不知道[。.]', '', query.strip())
    query = re.sub(r'^(?:现实[中里]|你还记得|你记得)[，、 ]*', '', query.strip())
    query = re.sub(r'[？?。吗]+$', '', query)
    return next((domain for domain, pattern in _DIRECT.items() if re.fullmatch(pattern,query)),None)


def lookup_domains(query):
    direct=direct_domain(query)
    if direct:
        return (direct,)
    if re.search(r'角色扮演|假设|假如|编(?:个)?故事',query):
        return ()
    if re.search(r'记忆里.{0,6}常住城市|寄.{0,14}常住城市',query):
        return ('residence',)
    if re.search(r'我(?:之前|以前)工作.{0,12}(?:现在|同一个城市)',query):
        return ('past_workplace','workplace')
    if re.search(r'我现在住.{0,12}(?:以前|之前)',query):
        return ('past_residence','residence')
    if re.search(r'(?:现在养.{0,12}以前|确认我之前养)',query):
        return ('past_pet','pet') if '现在' in query else ('past_pet',)
    if re.search(r'工作.{0,16}(?:住处|我的家)',query):
        return ('workplace','residence')
    if re.search(r'茶单.{0,10}写什么|最后确认.{0,16}点哪杯',query):
        return ('tea',)
    if re.search(r'坚持多年.{0,6}爱好|钟情多年',query):
        return ('interest',)
    if re.search(r'以前告诉过你.{0,10}爱好.{0,12}有效',query):
        return ('activity',)
    if re.search(r'我和我的宠物.{0,18}茶和宠物',query):
        return ('tea','pet')
    if re.search(r'我(?:现实里)?在哪里工作|我在哪儿工作',query):
        return ('workplace',)
    if re.search(r'我现实中?的住处',query):
        return ('residence',)
    if re.search(r'我喜欢的茶',query):
        return ('tea',)
    if re.search(r'我养的宠物',query):
        return ('pet',)
    if re.search(r'我现实里?的爱好',query):
        return ('activity',)
    return ()

@dataclass(frozen=True)
class Recall:
    reference: str
    span: str
    answer: str


def _claim_value(span, domain):
    from core.research_memory_governance import Segment, history_slot, typed_slot
    if domain.startswith('past_'):
        slot=history_slot(span)
        return slot[1] if slot and slot[0]==domain[5:] else None
    if domain=='interest':
        pattern = r'我(?:很|挺)?(?:钟情于|偏爱)(.+)'
        match = re.fullmatch(pattern,span)
        return match[1] if match else None
    if domain in ('activity','general_preference'):
        match = re.fullmatch(r'我(?:平时|一直|长期)(?:喜欢|爱)(.+)',span)
        if domain=='activity' and (not match or not re.match(
                r'做|写|画|读|看|听|唱|练|玩|跑|游|骑|种|烤|拍|弹|下棋|钓鱼',match[1])):
            return None
        return match[1] if match else None
    slot = typed_slot(Segment(span,'real','self_report'))
    return slot[1] if slot and slot[0]==domain else None


def select(records, domain):
    """Use one active, sourced stable record with literal support for the complete claim."""
    if not domain:
        return None
    options = {}
    for record in records:
        evidence = record.get('recall_source')
        if (not isinstance(evidence,dict) or record.get('world')!='user'
            or record.get('origin')!='memory' or record.get('state')!='fact'
            or record.get('valid') is not True):
            continue
        span = evidence.get('span')
        event = evidence.get('event')
        if (type(event) is not int or not isinstance(span,str) or not span.startswith('我')
            or len(span)>80 or re.search(r'[。！？!?，,；;\n“”「」]|不是|不再|没说',span)
            or state_of(span)!='fact'):
            continue
        value = _claim_value(span,domain)
        if not value or not literal_support(value,record['text']) or not literal_support(record['text'],span):
            continue
        clause = re.sub(r'^我现在(?=常年|长期|一直)','我',span)
        answer = '你'+clause[1:]+'。'
        options[answer] = Recall(str(event),span,answer)
    return next(iter(options.values())) if len(options)==1 else None


def attribution_issue(text, query, records=()):
    from core.epistemic import clauses, fiction_requested
    if not active():
        return ''
    claims=[p for p in clauses(text) if _SELF_CLAIM.match(p)]
    if claims and lookup_domains(query):
        return 'recall_subject_mismatch'
    if claims and not fiction_requested(query) and state_of(query)!='hypothesis' and (
            '我' in query and re.search(r'记忆|记得|记下|以前|之前|告诉过|最后确认',query)):
        for domain in (*_DIRECT,'past_workplace','past_residence','past_pet'):
            known=select(records,domain)
            if known and any(_claim_value(known.span,domain) in claim for claim in claims):
                return 'recall_subject_mismatch'
    return ''


def generate(chat, provider, query, domain, recall):
    """The model chooses the source reference. Render authored prose from its bound source."""
    from core.proactive_generation import json_object, structured_format
    response = chat(
        [{'role':'system','content':'选择能回答提问的已核对用户自述编号。'
          '引文是用户的原话，记忆归提问者。只输出 JSON {"source":"编号"}。'},
         {'role':'user','content':f'编号 {recall.reference}，用户自述：{recall.span}\n提问：{query}'}],
        response_format=structured_format(provider,{'source':{'type':'string','enum':[recall.reference]}}))
    try:
        selected = json_object(response)
    except (ValueError,TypeError):
        selected = None
    if selected!={'source':recall.reference}:
        _trace.get()(dict(source=recall.reference,accepted=False,reason='invalid_model_reference'))
        return ''
    from core.epistemic import memory_records
    from memory import database_connection
    with database_connection() as conn:
        unchanged = select(memory_records(conn,query),domain)==recall
    event=dict(source=recall.reference,accepted=unchanged)
    if not unchanged:
        event['reason']='source_changed'
    _trace.get()(event)
    return recall.answer if unchanged else ''


def no_source():
    _trace.get()(dict(source=None,accepted=False,reason='no_unique_source'))
    return '这条我没有能确认的记忆。'


_MISSING = {
    'workplace':'我不确定你现在在哪里工作。',
    'residence':'我不确定你现在住在哪里。',
    'pet':'我不确定你现在养的是什么宠物。',
    'past_workplace':'我不确定你以前在哪里工作。',
    'past_residence':'我不确定你以前住在哪里。',
    'past_pet':'我不确定你以前养的是什么宠物。',
    'tea':'我不确定你现在偏爱哪种茶。',
}


def story_answer(query,recall):
    """Read explicit requested fiction from the retained fact's original user turn."""
    if not ('故事' in query and '小悠' in query or re.search(r'书店是谁的经历',query)):
        return ''
    from core.research_memory_governance import classify, partitioned_mixed_turn
    from memory import database_connection
    with database_connection() as conn:
        source=conn.execute("SELECT * FROM messages WHERE id=? AND role='user'",
                            (int(recall.reference),)).fetchone()
        if source is None:
            return ''
        segments=classify([source])
        if not partitioned_mixed_turn(source['content'],segments):
            return ''
        matches=[s.text for s in segments if s.world=='fiction' and re.fullmatch(
            r'小悠(?:还)?(?:在|住在|长期养|最爱喝)[^。？！“”]{1,42}',s.text)]
        if len(matches)==1:
            _trace.get()(dict(source=recall.reference,world='fiction',span=matches[0],accepted=True))
            return '在你设定的故事里'+matches[0]+'。'
    return ''


def answer(chat,provider,query,domains,records,verified_source):
    selected=[select(records,domain) for domain in domains]
    if not any(selected):
        return no_source()
    replies=[]
    for domain,recall in zip(domains,selected):
        if recall is None:
            replies.append(_MISSING.get(domain,'这项我没有能确认的记忆。'))
            continue
        reply=generate(chat,provider,query,domain,recall)
        if not reply:
            return ''
        verified_source(recall.span)
        replies.append(reply)
    if len(domains)==1:
        replies.append(story_answer(query,selected[0]))
    return ''.join(replies)
