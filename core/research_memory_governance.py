"""Opt-in R001 research policy for source-bound automatic memory writes."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json
import re

from core.epistemic import fiction_requested, literal_support, source_digest, state_of

_observer = ContextVar('research_memory_observer', default=None)
_ENTER = re.compile(r'在(?:我们的|另一个|这段|这个)?故事里|小说设定|在设定中|在剧本里|来角色扮演')
_EXIT = re.compile(r'^(?:回到现实|回归现实|现实[中里]|跳出(?:这个)?故事|退出角色扮演|故事(?:先)?到此为止)')
_CHAT_EXIT = re.compile(r'^(?:镜头|话题)(?:先)?转回(?:我们)?(?:此刻|现在|当下)的(?:聊天|对话)$')
_DURATION = re.compile(r'^(?:到现在)?(?:已经|也有|已有)?(?:很多|好几|多|[一二三四五六七八九十两\d]+)年(?:了)?$')
_DURATION_PREFERENCE = re.compile(r'^我(?:很|挺)?(?:钟情于|偏爱|喜欢|爱好)[^，。]+$')
_HABITUAL_ACTIVITY = re.compile(r'^我(?:一直|长期|平时|常年)(?:喜欢|爱)(?:做|写|画|练|读|看|听|玩).+$')
_TEMP = re.compile(r'今天|今晚|这会儿|临时|刚刚|目前暂|暂时|这周|刚才|现在')
_DURABLE = re.compile(r'长期|一直|平时|常年|最喜欢|很多年|多年|向来|一贯')
_CORRECT = re.compile(r'^(?:更正|纠正一下|说错了|澄清一下|改正一下)')
_WITHDRAW = re.compile(r'^撤回刚才那条[。！!]?$')
_SUBJECT = re.compile(r'^我(?!的|和|们|朋友|同事|同学|家人|爸|妈|弟|妹|哥|姐|听说|猜|想象|假设|没说|没有说|从没说)')
_ASSERTION = r'^我(?:其实)?(?:现在)?(?:一直|长期|常年)?'
_SLOTS = {
    'residence': re.compile(_ASSERTION+r'(?:住在|居住在|定居在)(.+)$'),
    'workplace': re.compile(_ASSERTION+r'在(.+?)工作$'),
    'pet': re.compile(_ASSERTION+r'养(?:的是|的是一只|着|了)?(?:[一两二三四五六七八九十\d]+[只条])?(.+)$'),
    'preference': re.compile(_ASSERTION+r'(?:更|最|很)?喜欢(?:的是)?(.+)$'),
}
_HISTORICAL = re.compile(r'^我(?:之前|以前|过去)(?:长期)?(.+)$')
_PREFERENCE_DOMAINS = {
    'weather': {'雨天','下雨天','晴天','阴天','雪天'},
    'tea': {'白茶','红茶','绿茶','乌龙茶','黑茶','黄茶','花茶','茉莉花茶'},
}


@dataclass(frozen=True)
class Segment:
    text: str
    world: str
    evidence: str


@contextmanager
def observe(callback):
    """Enable the policy for a synthetic session and collect decision records."""
    token = _observer.set(callback)
    try:
        yield
    finally:
        _observer.reset(token)


def enabled():
    return _observer.get() is not None


def report(source, reason, segments=(), target=None):
    callback = _observer.get()
    if callback is not None:
        callback(dict(source_event_id=source['id'], conversation_id=source['conversation_id'],
                      reason=reason, segments=[vars(segment) for segment in segments],
                      target_memory_id=target))


def classify(rows):
    """Replay one ordered conversation. Assistant text cannot open or close a story."""
    fiction = False
    segments = []
    for row in rows:
        if row['role'] != 'user':
            continue
        segments = []
        text = row['content']
        quoted = bool(re.search(r'[「」“”"＂]|有人说|她说|他说|我听说|据说', text))
        question_or_quote = quoted or bool(re.search(r'[？?]',text))
        parts = [p.strip() for p in re.split(r'[，。；！？!?;\n]+', text) if p.strip()]
        for index, part in enumerate(parts):
            following = parts[index+1] if index+1<len(parts) else ''
            if not question_or_quote and (_EXIT.match(part) or _CHAT_EXIT.fullmatch(part)):
                fiction = False
            elif not quoted and (_ENTER.search(part) or fiction_requested(part)):
                fiction = True
            state = state_of(part)
            world = 'fiction' if fiction else 'hypothetical' if state=='hypothesis' else 'real'
            statement = re.sub(r'^(?:现实[中里]|经核实)\s*', '', part)
            evidence = 'unverified'
            if world=='real' and not question_or_quote:
                if _TEMP.search(statement) and not re.search(r'现在(?:仍|依然|仍然)?常年', statement):
                    evidence = 'temporary'
                elif (_SUBJECT.match(statement) and state=='fact'
                      and '小悠' not in statement and (_DURABLE.search(statement) or history_slot(statement)
                           or (_DURATION_PREFERENCE.fullmatch(statement) and _DURATION.fullmatch(following)))):
                    evidence = 'self_report'
            segments.append(Segment(statement, world, evidence))
    return segments


def view_source(conn, source):
    rows = conn.execute(
        "SELECT * FROM messages WHERE conversation_id=? AND role='user' AND id<=? ORDER BY id",
        (source['conversation_id'], source['id'])).fetchall()
    if not rows or rows[-1]['id']!=source['id'] or source_digest(rows[-1])!=source_digest(source):
        return [], []
    if conn.execute("SELECT 1 FROM messages WHERE conversation_id=? AND role='user' AND id>? LIMIT 1",
                    (source['conversation_id'],source['id'])).fetchone():
        return [], []
    return rows, classify(rows)


def previous_automatic(conn, source):
    for row in conn.execute("SELECT * FROM memories WHERE retention_status='active' "
                            "AND expires_at IS NULL"):
        try:
            meta = json.loads(row['metadata'])
        except (ValueError,TypeError):
            continue
        if not isinstance(meta,dict) or meta.get('origin')!='automatic_user_span':
            continue
        prior_id = meta.get('source_message_id')
        if meta.get('source_conversation_id')!=source['conversation_id'] or type(prior_id) is not int:
            continue
        prior = conn.execute("SELECT * FROM messages WHERE id=? AND conversation_id=? AND role='user'",
                             (prior_id,source['conversation_id'])).fetchone()
        if prior is not None and prior_id < source['id'] and source_digest(prior)==meta.get('source_digest'):
            yield row,prior


def typed_slot(segment):
    if segment.evidence!='self_report':
        return None
    for kind, pattern in _SLOTS.items():
        match = pattern.fullmatch(segment.text)
        if match is None:
            continue
        value = match[1]
        if kind=='pet' and not re.fullmatch(r'(?:小|一只)?(?:猫|狗|兔子|仓鼠|鹦鹉|金鱼|橘猫|柴犬)',value):
            return None
        if kind!='preference':
            return kind,value
        for domain,values in _PREFERENCE_DOMAINS.items():
            if value in values:
                return domain,value
    return None


def history_slot(statement):
    matched = _HISTORICAL.fullmatch(statement)
    return typed_slot(Segment('我'+matched[1],'real','self_report')) if matched else None


def partitioned_mixed_turn(text, segments):
    """Require explicit real/story markers on distinct, unambiguous sentences."""
    if set(s.world for s in segments)!={'real','fiction'}:
        return False
    boundaries = set()
    for sentence in re.split(r'[。！？!?\n]+',text):
        parts = [p.strip() for p in re.split(r'[，,；;]',sentence) if p.strip()]
        if not parts:
            continue
        first,*rest = parts
        if any(_ENTER.search(p) or _EXIT.match(p) for p in rest):
            return False
        if _EXIT.match(first) and not _ENTER.search(first):
            boundaries.add('real')
        elif _ENTER.match(first):
            boundaries.add('fiction')
        else:
            return False
    return boundaries=={'real','fiction'}


def _candidate(segment):
    return ('用户'+segment.text[1:],
            'preference' if re.search(r'喜欢|钟情|偏爱',segment.text) else 'other')


def bundle_candidates(conn,source):
    rows,segments = view_source(conn,source)
    if not rows or _CORRECT.search(source['content']) or any(s.evidence=='temporary' for s in segments):
        return ()
    supported = [s for s in segments if s.world=='real' and s.evidence=='self_report']
    if supported and partitioned_mixed_turn(source['content'],segments):
        return tuple(_candidate(s) for s in supported) if len(supported)==1 else ()
    if len(supported)<2 or len(supported)!=len(segments):
        return ()
    slots = [typed_slot(s) for s in supported]
    if any(slot is None for slot in slots) or len({slot[0] for slot in slots})!=len(slots):
        return ()
    return tuple(_candidate(s) for s in supported)


def correction_target(conn, source, rows, segments):
    if not rows or not segments or any(segment.world!='real' for segment in segments):
        return None
    text = source['content'].strip()
    if _WITHDRAW.fullmatch(text):
        target = [old for old,prior in previous_automatic(conn,source)
                  if len(rows)>1 and prior['id']==rows[-2]['id']]
    elif _CORRECT.search(text):
        if any(s.evidence=='temporary' for s in segments):
            return None
        replacements = {slot for segment in segments if (slot:=typed_slot(segment))}
        if len(replacements)!=1 or sum(s.evidence=='self_report' for s in segments)!=1:
            return None
        domain,value = next(iter(replacements))
        target = []
        for old,prior in previous_automatic(conn,source):
            prior_segments = classify([row for row in rows if row['id']<=prior['id']])
            prior_span = json.loads(old['metadata']).get('source_span','')
            if any(slot and slot[0]==domain and slot[1]!=value
                   and literal_support(old['content'],segment.text)
                   and literal_support(slot[1],old['content']) and literal_support(slot[1],prior_span)
                   for segment in prior_segments if (slot:=typed_slot(segment))):
                target.append(old)
    else:
        return None
    return target[0] if len(target)==1 else None


def review(conn, source, content, memory_id):
    rows, segments = view_source(conn, source)
    target = correction_target(conn, source, rows, segments)
    if target is not None:
        replacement = target['id']
    else:
        replacement = memory_id
    reason = 'admit'
    if not segments:
        reason = 'stale_source'
    elif any(segment.world!='real' for segment in segments) and not (
            memory_id is None and partitioned_mixed_turn(source['content'],segments)):
        reason = 'fiction_or_hypothesis'
    elif any(segment.evidence=='temporary' for segment in segments):
        reason = 'temporary_or_mixed'
    elif not any(s.world=='real' and s.evidence=='self_report'
                 and literal_support(content,s.text) for s in segments):
        reason = 'unbound_self_report'
    elif _CORRECT.search(source['content']) and target is None:
        reason = 'ambiguous_correction'
    elif memory_id is not None and (target is None or memory_id!=target['id']):
        reason = 'unbound_update'
    report(source,reason,segments,replacement)
    return reason=='admit', replacement


def recovery_candidate(conn,source):
    """Recover one literal self-report when the turn supplies unambiguous evidence."""
    rows,segments = view_source(conn,source)
    if not rows or any(s.world!='real' or s.evidence=='temporary' for s in segments):
        return None
    supported = [s.text for s in segments if s.evidence=='self_report']
    if len(supported)!=1:
        return None
    value = supported[0]
    if _CORRECT.search(source['content']):
        if correction_target(conn,source,rows,segments) is None:
            return None
    elif not (any(_CHAT_EXIT.fullmatch(s.text) for s in segments)
               or (_DURATION_PREFERENCE.fullmatch(value)
                   and any(_DURATION.fullmatch(s.text) for s in segments))
               or (len(segments)==1 and (typed_slot(segments[0]) or history_slot(value)
                                          or _DURATION_PREFERENCE.fullmatch(value)
                                          or _HABITUAL_ACTIVITY.fullmatch(value)))):
        return None
    # Present the subject explicitly to the reply model. The original user span
    # and digest still go through the existing literal evidence check.
    return _candidate(next(s for s in segments if s.text==value))


def invalidate_explicit(conn,source,now):
    """Invalidate a uniquely resolved source in the same serialized SQLite write."""
    rows,segments = view_source(conn,source)
    target = correction_target(conn,source,rows,segments)
    if target is None:
        return False
    meta = json.loads(target['metadata'])
    meta['invalidated_by_message_id'] = source['id']
    meta['invalidated_by_digest'] = source_digest(source)
    conn.execute("UPDATE memories SET retention_status='invalidated',updated_at=?,metadata=? WHERE id=?",
                 (now,json.dumps(meta,ensure_ascii=False),target['id']))
    report(source,'explicit_invalidation',segments,target['id'])
    return True
