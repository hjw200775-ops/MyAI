"""Local expression quality checks; no model calls or delivery authority."""
from difflib import SequenceMatcher
import re
import unicodedata


def clean(text):
    return re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',str(text))).lower()


def stance_core(text):
    """Narrow same-choice paraphrases; retains objects, quantities and negation."""
    text=re.sub(r'我(?:更)?(?:觉得|喜欢|在意|看重)|对我来说','',text)
    text=text.replace('看得清楚','看得清').replace('视野清晰','看得清')
    text=re.sub(r'终于|比较|反复地|再(?=反复)|这样|这样子','',text)
    return clean(text)


def purpose_only_repeat(text, previous):
    """Catch stock benefit paraphrases, not arbitrary semantic equivalence.

    A new conditional, comparison, tool or procedure remains for the semantic
    reviewer. This floor catches bare faster-finding/tidy/comfortable slogans.
    """
    groups={
        'retrieval':r'找[^，。；]{0,10}(?:快|方便|顺手|容易)|(?:快|方便|顺手|容易)[^，。；]{0,6}找',
        'tidy':r'整洁|干净|清爽|整齐',
        'ease':r'心情[^，。；]{0,6}(?:轻松|放松|好)|安心|踏实|舒服',
        'color_order':r'按[^，。；]{0,5}颜色[^，。；]{0,5}(?:排|放|摆|分)',
    }
    def tags(value):return {k for k,pattern in groups.items() if re.search(pattern,value)}
    current=tags(text)
    if not current:return False
    # These introduce a concrete mechanism or a competing choice. Compare it
    # semantically rather than discarding it as the same general benefit.
    if re.search(r'要是|如果|比起|宁愿|反而|哪怕|但是|挨本|书名|标签|辨认|记住|不用弯腰|伸手',text):return False
    # Only classify clauses entirely about the same choice or its bare benefit.
    for clause in re.split(r'[，。；！？]',text):
        if not clause.strip():continue
        if not tags(clause) and not re.fullmatch(r'(?:所以)?我(?:也)?想保持整洁',clause):return False
    return any(current<=tags(old) for old in previous)


def repeats(text, previous):
    candidate=clean(text)
    if len(candidate)<6:
        return False
    for old in previous:
        reference=clean(old)
        if not reference:
            continue
        stance=stance_core(text);old_stance=stance_core(old)
        if len(stance)>=10 and stance in old_stance:
            return True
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


def _frame_cores(value):
    cores=[]
    for raw in re.split(r'[，。；！？\n]',str(value)):
        raw=raw.strip()
        if not raw:continue
        raw=re.sub(r'^(?:因为|主要是|其实|那是因为)','',raw)
        raw=re.sub(r'^(?:我)?(?:只是|就是|还是|仍|仍然|也就是)?','',raw)
        raw=re.sub(r'^(?:想|打算|准备)','',raw)
        core=clean(raw)
        if core:cores.append(core)
    return cores


def _frame_replay(text,previous):
    """Same choice or reason with only a closed discourse frame changed.

    Exact core identity, not a lower similarity ratio. An extra clause or a
    conditional is a different move and stays out of this floor.
    """
    if re.search(r'如果|要是|假如|万一|只要|一旦',text):return False
    cores=_frame_cores(text)
    if not cores or any(len(core)<4 for core in cores):return False
    for old in previous:
        if re.search(r'如果|要是|假如|万一|只要|一旦',old):continue
        old_cores=_frame_cores(old)
        if old_cores and all(core in old_cores for core in cores):return True
    return False


def clause_reprise(text,previous,*,reasons_only=False):
    """A shortened reply may repeat several clauses from a longer turn.

    Frame-only replays are exact core identity and are caught first. The
    comparison below still removes only closed discourse/intention frames,
    retaining order, objects, quantities, negation and conditional status.
    Similarity ratios are unchanged. This is not a replacement for the
    semantic reviewer.
    """
    if _frame_replay(text,previous):return True
    def clauses(value,only_reasons=False):
        result=[]
        for raw in re.split(r'[，。；！？\n]',value):
            if only_reasons and not re.search(r'因为|主要是|不想|不愿|免得|省得|不然|担心|怕',raw):continue
            raw=re.sub(r'^(?:因为|主要是|其实)','',raw.strip())
            raw=re.sub(r'^(?:我)?(?:想看看能不能|想看看是否|想看看|想)','',raw)
            raw=re.sub(r'遮挡着|挡住','遮挡',raw)
            result.append(clean(raw))
        return [p for p in result if p]
    parts=clauses(text,reasons_only)
    if not parts or any(len(p)<6 for p in parts):return False
    for old in previous:
        if re.search(r'如果|要是|假如|万一|只要|一旦',text+old):continue
        if bool(re.search(r'想|打算|准备',text))!=bool(re.search(r'想|打算|准备',old)):continue
        originals=clauses(old)
        def covered(part):
            for reference in originals:
                if part==reference:return True
                quantities=r'(?:第)?[零一二两三四五六七八九十百\d]+(?:份|本|张|个|只|层|格|杯|页)'
                if set(re.findall(quantities,part))-set(re.findall(quantities,reference)):continue
                a=re.split(r'(不|没|未|别|无)',part);b=re.split(r'(不|没|未|别|无)',reference)
                if a[1::2]!=b[1::2]:continue
                def subsequence(fragment,source):
                    cursor=iter(source)
                    return all(any(c==letter for c in cursor) for letter in fragment)
                if all(subsequence(x,y) for x,y in zip(a[::2],b[::2])):return True
            return False
        if all(covered(p) for p in parts):return True
    return False


def recent_assistant(connection,cid,limit=24):
    local=[r[0] for r in connection.execute("SELECT content FROM messages WHERE conversation_id=? AND role='assistant' ORDER BY id DESC LIMIT ?",(cid,limit))]
    proactive=[r[0] for r in connection.execute('''SELECT m.content FROM proactive_sent s JOIN messages m ON m.id=s.message_id ORDER BY s.rowid DESC LIMIT ?''',(limit,))]
    return tuple(dict.fromkeys(text[:3000]+(text[-1000:] if len(text)>3000 else '') for text in local+proactive))


def request_only_replay(text, query):
    """A reply that only plays back a request to chat, without taking it up.

    Agreeing to a stated wish, such as resting quietly, is not this case.
    """
    if not query or not re.search(r'聊',query):return False
    if re.search(r'安静|休息|歇|躺|发呆|为什么|接下来|抹布|笔|纸',query):return False
    body=re.sub(r'(?:^|[，。！？\s])(?:好呀|好啊|好的|好|那行|行啊|行吧|行|嗯|那咱们|咱们|那就)',' ',str(text))
    body=re.sub(r'就|吧|呀|啊|也好','',body)
    body=clean(body)
    if len(body)<4:return False
    residual=re.sub(r'随便|聊聊|聊两句|聊一句|聊会|聊天|聊','',body)
    residual=re.sub(r'想点啥|想点什么|想什么|想说点啥|想说什么|点啥|点什么','',residual)
    return residual==''


def expression_issue(text,previous):
    if re.search(r'^要是因为|用具体做法|具体做法能',text):
        return 'malformed_expression'
    if re.search(r'(?:下次|因为|所以|不过|如果|比如|而且|想要|准备|打算|而且能|既能|也能|也不会太|太)[。！!？?\s]*$',text):
        return 'malformed_expression'
    if '，。' in text or text.rstrip().endswith('，'):
        return 'malformed_expression'
    broken=re.search(r'(?:要是|如果)([^，。；！？\n]{0,12})再',text)
    if broken and not re.search(r'找|拿|用|把|等|有|到|擦|看|坐|待|歇',broken.group(1)):
        return 'malformed_expression'
    if re.fullmatch(r'\s*[（(][^（）()]{1,45}[）)]\s*[。.!！…]*',text):
        return 'empty_expression'
    if text.rstrip().endswith('}') and text.count('}')>text.count('{'):
        return 'malformed_expression'
    if re.search(r'\\[nrt](?:\s|\\[nrt]|$)',text):
        return 'malformed_expression'
    if repeats(text,previous) or purpose_only_repeat(text,previous) or clause_reprise(text,previous):
        return 'repeated_expression'
    return ''


def prospective_issue(text, progress):
    """Narrow tense contradiction: an explicitly planned action became done.

    Only flag shared action words with a completion suffix. This is not a
    semantic check of every detail, and does not reject a new future idea.
    """
    for future in re.findall(r'(?:准备|打算|计划|下一步(?:是|想)?)([^，。；！？\n]{2,60})',progress):
        action=clean(future)
        if len(action)<2:continue
        tail=action[-2:]
        if tail in ('一下','看看','效果','事情'):continue
        for sentence in re.split(r'[，。；！？\n]',text):
            if re.search(r'准备|打算|计划|想试|想把|下次|接下来|还没|尚未|没(?:有)?(?:做|完成|归)',sentence):continue
            if re.search(re.escape(tail)+r'.{0,3}(?:了|啦|完|好)',sentence):
                return 'ungrounded_expression'
    return ''


def progress_issue(text, event, previous=()):
    """Require a concrete trace of the selected new step, besides model review.

    This is a conservative grounding floor, not a claim of semantic proof.
    Quoted punctuation is irrelevant; the writer may paraphrase everything else.
    An old assistant paragraph cannot itself provide the required new detail.
    """
    if not event:
        return 'ungrounded_expression'
    if prospective_issue(text,str(event.get('progress',''))):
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
    formal_requested=any(w in query for w in ('正式','工作汇报','报告','书面','专业','公文'))
    report_terms=('确保','内容无误','相关事项','符合目标','符合目标','提升效率','专注处理','实施方案','采取措施','进行优化')
    if not formal_requested and sum(w in text for w in set(report_terms))>=2:
        return 'report_style'
    if any(w in text for w in ('让我明白了','让我领悟','人生就像','生命的意义','时间流动','时间的流动',
                               '孤独的本质','存在的意义','算法伦理','人类的本质','关系的边界')):
        return 'abstract_expression'
    if re.search(r'(?:仿佛|犹如|宛如|像[是只个一]?)[^。！？\n]{0,18}(?:灵魂|心灵|思绪|幽灵|猫爪|沙砾|命运|人生|一首诗|故事|岁月)',text):
        return 'abstract_expression'
    if re.search(r'(?:痕迹|旧物|旧书)[^。！？]{0,8}(?:温柔|温度|故事)',text):
        return 'abstract_expression'
    if any(w in text for w in ('岁月留下的痕迹','故事的纹路','故事纹路','更有故事感','重新活起来')):
        return 'abstract_expression'
    if re.search(r'(?:书|杯子|物件|纸张|封面)[^。！？\n]{0,10}(?:安心|寂寞|孤独|想被|说话|活起来)',text):
        return 'abstract_expression'
    return ''
