"""Local expression quality checks; no model calls or delivery authority."""
from difflib import SequenceMatcher
import re
import unicodedata


def clean(text):
    return re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',str(text))).lower()


def repeats(text, previous):
    candidate=clean(text)
    if len(candidate)<6:
        return False
    for old in previous:
        reference=clean(old)
        if not reference:
            continue
        if candidate==reference or (len(candidate)>=12 and candidate in reference):
            return True
        if min(len(candidate),len(reference))<18:
            continue
        matcher=SequenceMatcher(None,candidate,reference,autojunk=False)
        if matcher.ratio()>=.80:
            return True
        if matcher.find_longest_match().size>=max(24,len(candidate)*.60):
            return True
        # A short reply can copy most of one sentence yet miss the long-message
        # threshold. This is common when a model adds only "because" to its
        # previous answer instead of giving the requested new reason.
        if 18<=len(candidate)<=45 and matcher.find_longest_match().size>=max(14,len(candidate)*.55):
            return True
        if len(candidate)>=24:
            width=7
            old_grams={reference[n:n+width] for n in range(len(reference)-width+1)}
            hits=sum(candidate[n:n+width] in old_grams for n in range(len(candidate)-width+1))
            if hits/(len(candidate)-width+1)>=.65:
                return True
    return False


def recent_assistant(connection,cid,limit=24):
    local=[r[0] for r in connection.execute("SELECT content FROM messages WHERE conversation_id=? AND role='assistant' ORDER BY id DESC LIMIT ?",(cid,limit))]
    proactive=[r[0] for r in connection.execute('''SELECT m.content FROM proactive_sent s JOIN messages m ON m.id=s.message_id ORDER BY s.rowid DESC LIMIT ?''',(limit,))]
    return tuple(dict.fromkeys(text[:3000]+(text[-1000:] if len(text)>3000 else '') for text in local+proactive))


def expression_issue(text,previous):
    if re.fullmatch(r'\s*[（(][^（）()]{1,45}[）)]\s*[。.!！…]*',text):
        return 'empty_expression'
    if text.rstrip().endswith('}') and text.count('}')>text.count('{'):
        return 'malformed_expression'
    if re.search(r'\\[nrt](?:\s|\\[nrt]|$)',text):
        return 'malformed_expression'
    if repeats(text,previous):
        return 'repeated_expression'
    return ''


def progress_issue(text, event, previous=()):
    """Require a concrete trace of the selected new step, besides model review.

    This is a conservative grounding floor, not a claim of semantic proof.
    Quoted punctuation is irrelevant; the writer may paraphrase everything else.
    An old assistant paragraph cannot itself provide the required new detail.
    """
    if not event:
        return 'ungrounded_expression'
    recorded=str(event.get('progress',''))+'\n'+str(event.get('thought',''))
    if any(person in text and person not in recorded
           for person in ('邻居','室友','朋友','有人来','有人找','别人来')):
        return 'ungrounded_expression'
    def detail_text(value):
        value=re.sub(r'在虚拟(?:空间|房间|书房|笔记)里|今天|刚才|这次|现在|觉得|有点','',str(value))
        return clean(value)
    progress=detail_text(event.get('progress',''))
    width=min(4,len(progress))
    if width<2:
        return 'ungrounded_expression'
    old='\n'.join(detail_text(item) for item in previous)
    details={progress[i:i+width] for i in range(len(progress)-width+1)
             if progress[i:i+width] not in old}
    candidate=detail_text(text)
    if any(detail in candidate for detail in details):
        return ''
    # Conversational word order can separate the object from its action. Allow
    # two distinct, nonoverlapping new details instead of requiring a copied
    # four-character phrase. Generic setting/style words are not evidence.
    generic={'虚拟','空间','自己','刚才','今天','觉得','有点','一下','起来','东西','现在','这次','那个','这个'}
    positions=[i for i in range(len(progress)-1)
               if progress[i:i+2] in candidate and progress[i:i+2] not in old
               and progress[i:i+2] not in generic]
    for i in positions:
        for j in positions:
            if j>=i+2 and progress[i:i+2]!=progress[j:j+2]:
                return ''
    return 'ungrounded_expression'


def everyday_issue(text, query=''):
    """Narrow unsolicited essay signals, never a ban on subjects or metaphors.

    A user asking for poetry or meaning keeps that expressive range. This is
    only an advisory style defect for bounded fresh generation, not a boundary
    permission or an instruction to splice a saved reply.
    """
    import re
    if any(w in query for w in ('写诗','诗歌','散文','比喻','哲学','人生','孤独','存在','意义','抽象','深聊')):
        return ''
    if any(w in text for w in ('让我明白了','让我领悟','人生就像','生命的意义','时间流动','时间的流动',
                               '孤独的本质','存在的意义','算法伦理','人类的本质','关系的边界')):
        return 'abstract_expression'
    if re.search(r'(?:仿佛|犹如|宛如|像[是只个一]?)[^。！？\n]{0,18}(?:灵魂|心灵|思绪|幽灵|猫爪|沙砾|命运|人生|一首诗|故事|岁月)',text):
        return 'abstract_expression'
    if any(w in text for w in ('岁月留下的痕迹','故事的纹路','故事纹路','更有故事感','重新活起来')):
        return 'abstract_expression'
    if re.search(r'(?:书|杯子|物件|纸张|封面)[^。！？\n]{0,10}(?:安心|寂寞|孤独|想被|说话|活起来)',text):
        return 'abstract_expression'
    return ''
