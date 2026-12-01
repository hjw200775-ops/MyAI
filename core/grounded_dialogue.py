"""Bounded local-model life wording from saved facts; no persistence authority."""
import json
import re
from difflib import SequenceMatcher

START='【生活事实数据】'
END='【生活事实数据结束】'


def supported_model(provider):
    config=getattr(provider,'config',None)
    return (getattr(config,'provider',None)=='ollama'
            and getattr(config,'model','').rsplit('/',1)[-1].lower()=='qwen3.5:2b')


def source_facts(world,event_id,*,recent=False):
    event=next((e for e in world.get('events',()) if e['id']==event_id),None)
    if event is None:return None
    activity=next((a for a in world.get('activities',()) if a['id']==event.get('activity_id')),{})
    facts={k:activity.get(k,'') for k in ('title','place','purpose','previous_result','change_request','source_user_text','purpose_sources','status','phase','next_step','done_when')}
    facts['event_kind'] = event.get('kind','')
    if 'pages_read' in event:facts['pages_read']=event['pages_read']
    facts.update(progress=event.get('progress',''),thought=event.get('thought',''))
    if event.get('note_content'):facts['note_content']=event['note_content']
    if event.get('kind')=='reflect':
        earlier=next((e for e in sorted(world.get('events',()),key=lambda e:e['id'],reverse=True)
            if e['id']<event_id and e.get('activity_id')==event.get('activity_id') and e.get('note_content')),None)
        if earlier:
            facts['earlier_note']={'event_id':earlier['id'],'text':earlier['note_content']}
    for key in ('step_taken','outcome'):
        if isinstance(event.get(key),str):facts[key]=event[key]
    from core.dialogue_context import relevance
    related=activity.get('title','')+' '+activity.get('topic','')+' '+facts['progress']+' '+facts['thought']
    preferences=[p for p in world.get('interests',()) if relevance(related,p['label']+' '+p['reason'])]
    if preferences:
        from core.character_state import preference_description
        facts['preferences']=[preference_description(p) if 'stability' in p else
            p['label']+'：'+('比较喜欢' if p['preference']>.2 else '不太喜欢' if p['preference']<-.2 else '还在摸索')+'；'+p['reason'] for p in preferences[:2]]
    if recent and event.get('activity_id') is not None:
        newer=[e for e in sorted(world.get('events',()),key=lambda e:e['id'])
            if e.get('activity_id')==event['activity_id'] and e['id']>event_id][-2:]
        facts['recent_results']=[e['progress'] for e in newer]
        facts['recent_events']=[{k:e[k] for k in ('id','activity_id','progress','thought','step_taken','outcome') if k in e}
                                for e in newer]
    return facts


def reply_facts(facts, query):
    """Advance a followup's result and event metadata as one read-only view."""
    from core.life_reply_context import reply_task
    later=any(w in query for w in ('后来','最后','结果怎样','后续'))
    results=facts.get('recent_results')
    if not ((later or reply_task(facts,query)['kind']=='plan') and isinstance(results,list)
            and results and isinstance(results[-1],str) and results[-1]):
        return facts
    # Old packets contain result text only. They cannot borrow the previous
    # event's action/outcome or fabricate missing metadata for the newer one.
    update={'progress':results[-1], 'thought':'', 'step_taken':'', 'outcome':''}
    events=facts.get('recent_events')
    if isinstance(events,list) and events and isinstance(events[-1],dict) and events[-1].get('progress')==results[-1]:
        update.update({k:events[-1][k] for k in update if isinstance(events[-1].get(k),str)})
    return {**facts,**update}


def read_facts(system):
    if START not in system or END not in system:return None
    try:
        value=json.loads(system.split(START,1)[1].split(END,1)[0])
        return value if isinstance(value,dict) and isinstance(value.get('progress'),str) else None
    except (ValueError,TypeError):return None


def values(facts):
    return [s for v in facts.values() for s in (v if isinstance(v,list) else [v]) if isinstance(s,str) and s]


def opening(text):
    from core.expression_quality import clean
    first=re.split(r'[，。！？!?；;\n]',text.strip(),maxsplit=1)[0]
    first=re.sub(r'^(?:嗯|好呀|其实|今天|刚才|刚刚|这次|我刚|我今天|刚)[，,\s]*','',first)
    return clean(first)


def opening_issue(text,previous):
    first=opening(text)
    if len(first)<6:return ''
    for old in previous:
        other=opening(old)
        if len(other)<6:continue
        match=SequenceMatcher(None,first,other,autojunk=False)
        if match.ratio()>=.68 and match.find_longest_match().size>=4:
            return 'repeated_expression'
    return ''


def self_echo_issue(text):
    from core.expression_quality import clean
    clauses=[clean(s) for s in re.split(r'[，。！？；\n]',text)]
    for i,clause in enumerate(clauses):
        if len(clause)<8:continue
        for other in clauses[:i]:
            if len(other)<8:continue
            match=SequenceMatcher(None,clause,other,autojunk=False)
            if match.ratio()>=.70 and match.find_longest_match().size>=6:
                return 'repeated_expression'
    return ''


def frequency_issue(text,facts):
    recorded=' '.join(values(facts))
    for cue in ('每次','经常','一直'):
        if cue not in text or cue in recorded:continue
        clauses=[c.strip() for c in re.split(r'[，。；！？\n]',text) if cue in c]
        future=r'^(?:(?:因为|主要是))?我(?:想|打算|准备|会|希望|担心|怕|不想|不愿)|^(?:省得|免得)'
        if not all(re.match(future,c) for c in clauses):return 'ungrounded_expression'
    return ''


def calendar_date_issue(text,recorded):
    """Date words do not decide. Plans and conditionals may name a date.

    A definitive state still needs that state itself in the record. The same
    date used for another fact does not license an unrelated status.
    """
    future_dates=('明天','后天','今晚')
    past_dates=('昨天','昨晚','前天','上周')
    for clause in re.split(r'[，。；！？\n]',text):
        clause=clause.strip()
        if not clause or not any(d in clause for d in future_dates+past_dates):continue
        if clause in recorded:continue
        probed=tense_probe(clause)
        for word in ('为了','除了','不过','通过','超过'):probed=probed.replace(word,'')
        state=bool(re.search(r'已经|已|过|放着|摆着|归位|擦完|买了|很干净|是干净|(?<!不)了',probed)
                   or (re.search(r'(?<![想把再就])干净',probed) and not re.search(r'想|打算|准备|把|再',probed))
                   or (re.search(r'(?<![不])是(?!否)',probed) and '是不是' not in probed)
                   or re.search(r'(?<!没)有(?!没|点|些|趣|意思|效|用|必要|机会|道理|耐心|条理|空|个想法)',probed))
        if state:return 'ungrounded_expression'
        if any(d in clause for d in past_dates):return 'ungrounded_expression'
        plan=bool(re.match(r'^(?:那)?(?:我想|我打算|我准备|我会|等|先|下次|以后|接下来|不然|否则|要是|如果|若|假如|万一|这样)',clause)
                  or re.search(r'(?:明天|后天|今晚)(?:我)?(?:再|先)(?!天|晚)',clause) or '会不会' in clause)
        if plan:continue
        return 'ungrounded_expression'
    return ''


def unsupported_effect(text,recorded):
    """Conditional wording does not license a body state or a physical result.

    不然、要是 and 可能 may introduce a plan. They do not prove fatigue,
    an injury, or a causal change such as dust becoming worse.
    """
    for clause in re.split(r'[，。；！？\n]',text):
        clause=clause.strip()
        if not clause or clause in recorded:continue
        if any(word in clause and word not in recorded for word in ('更累','好累','有点累','很累','太累','手麻','眼皮','头疼','发麻','熬夜','酸痛')):
            return 'ungrounded_expression'
        if re.search(r'越.+越|擦不(?:干净|掉)',clause) and not any(span in recorded for span in re.findall(r'越.+越|擦不(?:干净|掉)',clause)):
            return 'ungrounded_expression'
    return ''


def detail_issue(text,facts):
    recorded='\n'.join(values(facts))
    for title in re.findall(r'《([^》]+)》',text):
        if title not in recorded:return 'ungrounded_expression'
    if calendar_date_issue(text,recorded) or unsupported_effect(text,recorded):return 'ungrounded_expression'
    for cue in ('小时候','童年','从小','回忆','往事','大学时','高中时','小学时','幼儿园','刚买','新买','买过','平时','一直以来','以前','总怕','习惯'):
        if cue in text and cue not in recorded:return 'ungrounded_expression'
    for cue in ('气味','味道','香味','触感','头疼','发亮','邻居','室友'):
        if cue in text and cue not in recorded:return 'ungrounded_expression'
    quantities=r'(?:第)?[零一二两三四五六七八九十百\d]+(?:本|盆|朵|页|次|张|杯|小时|分钟|年前)'
    source_quantities=set(re.findall(quantities,recorded))
    if set(re.findall(quantities,text))-source_quantities:return 'ungrounded_expression'
    if facts.get('title')!='用户先前真实说过的话' and re.search(r'上次你|你也说|你说过|你提过|你之前说|我们以前|我们之前',text):
        return 'ungrounded_expression'
    from core.expression_quality import prospective_issue
    return frequency_issue(text,facts) or prospective_issue(text,facts.get('progress',''))


def pure_proposal(text,facts):
    """A related, explicit future idea asserts no new completed experience."""
    future=bool(re.match(r'^(?:我想(?:试|把|先|按|用|让|给|去|换|重新|留|从|做|整理)|我打算|下次我想|我觉得下次|我觉得可以|我觉得下一步)',text))
    # A future conditional (下次遇到...) is not a claim of a prior encounter.
    present=re.split(r'[，。；](?:下次|以后|接下来)',text,maxsplit=1)[0]
    opinion=bool(re.match(r'^(?:我更喜欢|我宁愿|我觉得)',text)) and not any(w in present for w in ('有','是','在','看到','听到','闻到','遇到','那本','那只','那个','这本','这只','这个','着'))
    if not (future or opinion):return False
    if any(w in text for w in ('你','我们','已经','曾经','上次','那次','之前','刚','买的','试过','做过','小时候','了')):return False
    from core.dialogue_context import terms
    generic={'我想','我觉','觉得','下次','可以','一步','一点','这样','时候','需要','打算','自己','比较'}
    recorded=' '.join(values(facts))
    related=bool((terms(text)&terms(recorded))-generic)
    # "按年份从新到旧" can answer a sorting question without repeating "书".
    # This only admits a choice/proposal already free of factual assertions.
    sorting=(bool(re.search(r'整理|分类|排列|归位|收纳',recorded))
             and bool(re.match(r'^我(?:更喜欢|想)按.{1,12}(?:从|分|排|放|摆)',text)))
    return related or sorting


def factual_vocabulary_issue(text,facts):
    # A character whitelist rejects ordinary paraphrases (e.g. 心情好 -> 踏实).
    # Keep this deterministic floor specific to observable decorations. All
    # other factual clauses still require independent record-based review.
    recorded=''.join(values(facts))
    decorations=re.findall(r'(?:咕嘟|咕噜|噼啪|叮咚|沙沙|吱呀|砰砰|冒着?热气|散发.{0,4}香|闻到.{0,8}|听见.{0,8})',text)
    if any(detail not in recorded for detail in decorations):
        return 'ungrounded_expression'
    for clause in re.split(r'[，。！？；\n]',text):
        if re.search(r'我想|我打算|下次|以后|也许|可能|我更喜欢',clause):continue
        for item in ('笔套','透明盒','封条','花瓶','相框','花盆','日记本','日记'):
            if item in clause and item not in recorded:return 'ungrounded_expression'
    return ''


def contextual_proposal(text,query):
    """A bare ordering answer is a proposal when asked what to try/choose."""
    if not any(w in query for w in ('接下来','下一步','想尝试','更想','更喜欢','顺序','怎么选')):return False
    if not re.match(r'^(?:先把|先按|按|从|试试|我会|我选|我更想)',text):return False
    return not any(w in text for w in ('了','过','以前','总','每次','一直','有','是','看到','听到','闻到','买的','习惯'))


def existence_probe(text):
    # An explicit question about a future inspection does not assert its answer.
    # Scope this to each clause; it cannot launder a later existing-world claim.
    def probe(match):
        clause=match.group(0)
        if re.search(r'(?:想|打算|准备)(?:先|再)?(?:看|看看|看一看|找找|检查|确认|核对|比较|对比|试)|^(?:先|再)?(?:看看|找找|检查|确认|核对)',clause):
            return re.sub(r'有没有|有什么|有啥','未知项',clause)
        if re.search(r'有没有',clause) and not re.search(r'已经|(?<!没)找到了',clause):
            return re.sub(r'有没有|有什么|有啥','未知项',clause)
        # 有没有/找没找到 under an uncertainty verb asks, it does not assert existence.
        if re.search(r'不知道|不确定|尚未确认|还没确认',clause) and re.search(r'有没有|找没找|是否|是不是',clause):
            return re.sub(r'有没有|找没找到|是不是','未知项',clause)
        return clause
    return re.sub(r'[^，。；！？\n]+',probe,text)


def tense_probe(text):
    """Only explicit counterfactual perfectives lose 了, never past history.

    Scope ends at a sentence boundary. All other historical cues, unsupported
    world details and independent clauses retain their ordinary checks.
    """
    result=[];conditional=False
    for m in re.finditer(r'([^，。；！？\n]+)([，。；！？\n]?)',text):
        clause,end=m.groups()
        if (re.match(r'^(?:那)?(?:如果|要是|假如|若|万一)',clause.strip())
                or re.match(r'^等[^，。；！？\n]{1,30}(?:再|就|后)',clause.strip())):conditional=True
        # 了 immediately before 再/就/后 is sequence ("once found, then"), not a report.
        if conditional:body=clause.replace('了','')
        elif re.search(r'了(?:再|就|之后|以后|后)',clause):body=re.sub(r'了(?=(?:再|就|之后|以后|后))','',clause)
        elif re.fullmatch(r'(?:(?:我|那)?就|我|那|也)?(?:不客气|安心|轻松|好|行|可以|算|得)了',clause.strip()):body=clause.replace('了','')
        else:body=clause
        result.append(body+end)
        if end in '。；！？\n':conditional=False
    return ''.join(result)


def posture_claim(text):
    """躺着/坐着 is a lived posture only when nothing prospective governs it.

    放着/摆着 stay arrangement claims. A locative subject (椅子上就躺着) is not
    waived by a following 就.
    """
    for match in re.finditer(r'(躺|坐)着',text):
        clause=re.split(r'[，。；！？\n]',text[:match.start()])[-1]
        if re.search(r'(?:上|里|边|旁)',clause):return True
        if re.search(r'(?:想(?!起)|打算|准备|随便|宁愿|先|就|暂时)$',clause):continue
        if re.search(r'(?:挺好|不错|舒服|就好|也行)$',text[match.end():].split('，')[0]):continue
        return True
    return False


def idea_question(text):
    """Asking what the other person thinks is not an inventory of objects."""
    return re.sub(r'有什么(?:想法|看法|意见|不同(?:点|意见)?)','问想法',text)


def experience_assertion(text):
    """Explicit lived-fact cues cannot be waived by an opinion classification."""
    text=idea_question(existence_probe(tense_probe(text)))
    if re.search(r'已经|曾经|刚刚|上次|以前|顺手把|发现|看见|听见|买的|放着|摆着|'
        r'(?<!没)有(?!点|些|时|空|趣|意|效|利|害|用|帮助|道理|必要|办法|(?:你|我)(?:在|陪))|(?:里|上|旁边)是|'
        r'(?:放|拿|取|买|搬|藏|写|贴|做).{0,5}(?:了|过)',text):return True
    return posture_claim(text)


def experience_attributive(text):
    """Verb-的 is lived history unless a prospective modal directly governs it.

    想做的 nominalizes a wish. Acquisition (借/买) and resultatives (好/完/到)
    stay lived even after an earlier 我想: that modal does not license a later
    object history in the same clause.
    """
    for clause in re.split(r'[，。；！？\n]',text):
        for match in re.finditer(r'(借|买|捡|送|读|写|看|拿|收|做)(来|回|完|好|到|过)?的',clause):
            verb,comp=match.group(1),match.group(2) or ''
            governed=bool(re.search(r'(?:想(?!起)|要(?!是)|打算|准备|会|愿意)$',clause[:match.start()]))
            if verb in '借买捡送' or comp or not governed:return True
    return False


def non_fact_clause(clause):
    """Wish, plan, unknown, or hypothetical with no independent state claim.

    Classification is per clause. A leading 我想 does not cover a later copula,
    perfective, location, or object history.
    """
    clause=clause.strip()
    if not clause or experience_attributive(clause):return False
    probed=tense_probe(clause)
    if re.search(r'已经|曾经|以前|昨天|昨晚|刚才|刚刚|发现|看见|听见|放着|摆着',probed):return False
    if re.search(r'了|过',probed):return False
    if re.search(r'(?:窝在|靠在|躺在|坐在|放在)|(?<!正)在(?!意|乎|于|身)[^，。；]{0,10}(?:上|里|边|旁)',clause):return False
    if re.search(r'(?<![就还要只但若])是(?!否|不是|想|打算|准备|会)',clause) and not re.search(r'不知道|不确定',clause):
        return False
    if re.match(r'^(?:要是|如果|若|假如|万一|只要|一旦|比起|宁愿)',clause):return True
    if re.match(r'^(?:我)?(?:还|也)?(?:不知道|不确定|没想好|没决定|尚未确认|还没确认)',clause):
        body=re.sub(r'^(?:我)?(?:还|也)?(?:不知道|不确定|没想好|没决定|尚未确认|还没确认)','',clause)
        if re.search(r'有(?!没有)|放着|摆着|已经',body) and not re.search(r'有没有|找没找|是否|能不能|会不会|是不是',body):
            return False
        return True
    if re.search(r'想(?!起)|不想|打算|准备|愿意|懒得|随便',clause):return True
    if re.search(r'就|先|随便|暂时|想',clause) and re.search(r'(?:坐|躺|歇|发呆|休息|放松)(?:着|会儿|一会|一下)|吧$',clause):
        return True
    return False


def world_predicate(clause):
    """Lived or existing-world cues. Accompaniment like 有你在 is not one."""
    probed=tense_probe(clause)
    for word in ('为了','除了','不过','通过','超过','过得','过来','过去'):probed=probed.replace(word,'')
    if re.search(r'已经|曾经|以前|昨天|昨晚|刚才|刚刚|发现|看见|听见|放着|摆着|了|过',probed):return True
    if experience_attributive(clause):return True
    if re.search(r'(?:窝在|靠在|躺在|坐在|放在)|(?<!正)在(?!意|乎|于|身)[^，。；]{0,10}(?:上|里|边|旁)',clause):return True
    if re.search(r'(?<![就还要只但若])是(?!否|不是|哪|想|打算|准备|会)',clause) and not re.search(r'不知道|不确定',clause):return True
    if re.search(r'(?<!没)有(?!点|些|趣|意思|效|用|必要|机会|道理|耐心|条理|空|个想法|(?:你|我)(?:在|陪))',existence_probe(idea_question(clause))):return True
    return posture_claim(clause)


def bare_conversation(clause,facts):
    """A reply to the other person, not a self-report and not a new object.

    Predicate-free text is not automatically safe. Body complaints and old
    stories stay outside this gate.
    """
    if world_predicate(clause):return False
    from core.life_reply_context import foreign_object
    if foreign_object(clause,facts):return False
    if re.search(r'你|陪|一起|待|我们|咱们',clause):return True
    if re.fullmatch(r'(?:(?:我|那)?就|我|那|也)?(?:不客气|安心|轻松|高兴|舒服|好|行|可以)了?',clause.strip()):return True
    if re.match(r'^(?:不用|不必|没关系|不勉强|没强求|先这样|那就这样)',clause):return True
    return False


def non_experiential(text,facts,query):
    if experience_assertion(text):return False
    return (pure_proposal(text,facts) or contextual_proposal(text,query)
            or bool(re.search(r'我(?:也)?觉得|我更喜欢|我宁愿|我想|我打算|感觉|心里|心情|'
                r'不需要|不用|无需|应该|值得|不必|效率(?:更高|最高)|'
                r'^(?:这样|那样).{0,10}(?:会|能|更|方便|顺手|省事)',text)))


def review(provider,text,facts,cancelled,*,require_progress=False,query='',proposal=False,dialogue_anchor='',_atomic=False,_whole='',room_intent='',issues=None):
    """The caller binds each factual clause to the selected result record.

    The model decides entailment, not which source to cite. A private thought,
    future plan or previous reply cannot become evidence for a lived action.
    """
    from core.proactive_generation import structured_format,json_object
    from llm.ollama import OllamaProvider
    if cancelled.is_set():return False
    factual=_atomic and not non_experiential(text,facts,query) and not (proposal and not experience_assertion(text))
    from core.life_reply_context import private_thought_notes
    evidence=({'progress':facts['progress']} if factual else
              {**{k:facts[k] for k in ('progress','purpose','next_step','preferences') if facts.get(k)},'thought':private_thought_notes(facts)})
    if factual:
        prompt=('你是独立生活事实核对器。只核对 target_clause 中的已发生事实是否由唯一 progress 记录支持。'
            'candidate 帮助理解指代，不是证据。换说法允许，但不能新增物品、动作、结果、数量或经历。'
            '不要因话题相同就支持；记录没说做过这一步就 false。准备做不能当成已经做完。'
            '有直接依据填是否支持 true；多出任何既成细节或拿不准填 false。')
    elif _atomic:
        prompt=('你是独立生活事实核对器。只核对 target_clause。用户问句和上下文帮助理解看法和未来语气。'
            '允许新偏好、新理由、未执行的打算，不要求它们以前发生过。'
            '但不能夹带记录没有的既成物品、购买、动作、回忆或习惯。'
            '只表达看法或未来打算且没有新增既成前提，是否支持 true；新增经历或拿不准填 false。')
    else:
        prompt=('你是独立生活事实核对器。progress 是已发生结果，thought 是当前想法，next_step 是未做打算。'
            '判断 candidate 是否基于这些记录接话，允许新的看法、理由和未来打算。'
            '不能新增记录没有的已发生物品、动作、数量、购买、回忆或习惯，不能把打算当作做完。'
            '上句对话只解释问句指向的想法，不能证明经历。无新增既成事实则是否支持 true，否则 false。')
    extra=[]
    if room_intent:
        # Direct questions select their subject from the active event. The record
        # of a motive is evidence for wanting something, never for achieving it.
        evidence=activity_evidence(facts,room_intent,query)
        task={'status':'朋友问到此刻的活动或刚刚给的安排。检查所说的当前地点和动作。没有读完一段也可以说正在读。','reason':'只要解释了登记用意的一项就切题。愿望、个人偏好、预期的益处和现在的感想可以新说，不要求逐字或逐项复述。不能把别的历史事件说成起因。',
              'passage':'核对对已读文字的评论。引述应来自原文。允许新的感受和明确的想象。','free_share':'提到一项真实步骤，加上当下感受、疑问或偏好。活动笔记里的打算仍未做。感受可以新说，不能据此反推过去事件或物品。'}[room_intent]
        prompt=('核对候选答话。'+task+' 从候选里挑出一个最需要验证的过去事实，和执行记录比较。'
                '事实比对只写一句：说话人声称什么，证据实际支持什么。不要列表。'
                '只核对候选自己说的内容；可以省略地点等细节。书中的动作属于作品，读书者只经历了阅读。'
                '想要某件物品不证明已经取得，提到用户的东西不证明自己使用。'
                '只要既成事实均有来源、回答切题，选符合记录。存在额外的事实前提就选对应错误。')
        packet={'活动记录':evidence,'朋友的话':query,'候选答话':text}
        if room_intent=='reason' and facts.get('change_request'):
            prompt+=' 此次改约起因已经确定为朋友的邀请。事实比对要说明答话把哪件事作为起因。答话若把其他过去事件当作起因，或只描述当前动作，用“答非所问或理由不符”。'
        if room_intent=='reason' and facts.get('change_request'):
            prompt=('核对这句改约答话。朋友的邀请本身就是充分理由。愿意试试、现在的感受和事后理解均可新说。'
                    '逐句区分：答话有没有把另一个过去的事件或当时的状态说成起因？'
                    '事实比对写出附加原因和决定时的证据；只说此刻的感受，写“当前感受”。'
                    '没有额外历史起因，或所有过去起因都有证据，选符合记录。无依据的过去起因选证据不足。')
        if room_intent=='reason' and facts.get('change_request'):
            # Explicitly narrated past clauses compete with a correct invitation
            # in compound answers. Give the reviewer each clause as a target.
            extra=[c for c in re.split(r'[，。；！？]',text)
                   if re.search(r'当时|那时|那会儿|一(?:看|听|摸|想)自己|彼时|(?:刚才|先前|之前)(?:的|那|看到|见到|发现)',c)
                   and not re.search(r'如果|假如|要是|倘若',c)]
            if extra:
                packet['须在决定时有依据的附加陈述']=extra
                prompt+=' 单看列出的附加陈述：前项执行结果或选择依据明说了这件事吗？没有就选证据不足；不能从受邀本身推断。'
        source_issue=missing_action_source(text,facts)
        if room_intent=='free_share':
            prompt+=' 对照执行步骤逐项核实候选里的物品、发生的变化和观察到的结果。即使第一项动作属实，只要后半句增加未见证的事也选新增细节。朋友的话和小悠的想法都不能证实这些结果。'
        if room_intent=='reason' and not facts.get('change_request') and not source_issue:
            prompt=('核对自主选择的解释。选择用意只证明想做。逐项核对候选声称已经做过、看到的事情，'
                    '执行结果没有支持的经历选新增细节。用自己的话说实际目的、现在的感受或预期收益，可以通过。'
                    '只说对目的却编了经过，也不能通过。')
        if room_intent=='reason' and not source_issue:
            prompt+=' 判断朋友能否从完整答话中听懂至少一个实际依据。注意谁向谁发出邀请。残句、重复字段名、颠倒邀请方向都不能通过。'
        if source_issue:
            packet['执行来源核查']=source_issue
            prompt+=' 执行来源核查指出未得到支持的既成前提时，选择证据不足。'
    else:
        packet={'records':evidence,'question':query,
                'previous_utterance_not_experience_evidence':dialogue_anchor[:180],
                'candidate':_whole or text,**({'target_clause':text} if _atomic else {})}
    sampling={'temperature':0} if isinstance(provider,OllamaProvider) else {}
    messages=[{'role':'system','content':prompt}]
    messages.append({'role':'user','content':json.dumps(packet,ensure_ascii=False)})
    raw=provider.chat(messages,
        response_format=structured_format(provider,({'事实比对':{'type':'string','minLength':5,'maxLength':360},'核对结果':{'type':'string','enum':[
            '符合记录','地点或归属不符','新增了没有发生的动作或细节','把用意或打算说成已达到','答非所问或理由不符','证据不足']}}
            if room_intent else {'是否支持':{'type':'boolean'}})),timeout=15,**sampling)
    if cancelled.is_set():return False
    proof=json_object(raw)
    if room_intent:
        if not isinstance(proof,dict) or set(proof)!={'事实比对','核对结果'} or not isinstance(proof['事实比对'],str) or not proof['事实比对'].strip():return False
        verdict=proof['核对结果']
        if verdict=='符合记录' and not source_issue:
            if extra:
                # Reuse the factual-clause check with the evidence available at
                # choice time. Later feelings and the answer itself are excluded.
                records=[evidence[k] for k in ('朋友当时的邀请','当时的意图（不证明过去经历）','前项执行结果') if evidence.get(k)]
                source='。'.join(records)
                for clause in extra:
                    match=provider.chat([{'role':'system','content':'为这句过去陈述找直接证据。从决定时的记录逐字摘出能证明它的短语。只有话题相近或只能猜测，原文填空。'},
                        {'role':'user','content':json.dumps({'决定时的记录':source,'要证明的陈述':clause},ensure_ascii=False)}],
                        response_format=structured_format(provider,{'原文':{'type':'string'}}),timeout=15,**sampling)
                    citation=json_object(match)
                    quote=citation.get('原文') if isinstance(citation,dict) else ''
                    if cancelled.is_set() or not isinstance(quote,str) or len(quote.strip())<2 or not any(quote.strip() in record for record in records):
                        if issues is not None:issues.append('决定时的记录不能支持这段过去原因：'+clause+'。当时依据：'+source)
                        return False
            return True
        if issues is not None and isinstance(verdict,str):
            issues.append((source_issue or verdict)+'：'+proof['事实比对']+'。待改原话「'+text[:80]+'」。有效记录为'+json.dumps(evidence,ensure_ascii=False))
        return False
    if not isinstance(proof,dict) or set(proof)!={'是否支持'} or proof['是否支持'] is not True:return False
    if _atomic:return True
    clauses=[s.strip() for s in re.split(r'[，。；！？\n]',text) if s.strip()]
    # Two ordinary Chinese sentences may contain several comma clauses.
    # Keep the existing length bound and review EVERY clause, rather than
    # rejecting a well scoped inspection/conditional merely for its commas.
    if not 1<=len(clauses)<=8:return False
    if require_progress and not any(not non_experiential(s,facts,query) for s in clauses):return False
    return all(review(provider,clause,facts,cancelled,query=query,proposal=proposal,
                      dialogue_anchor=dialogue_anchor,_atomic=True,_whole=text) for clause in clauses)


def record_options(facts):
    progress=facts['progress'].strip()
    options=[progress] if len(progress)<=60 else []
    for clause in re.split(r'[。；\n]',progress):
        clause=clause.strip()
        if 4<=len(clause)<=60 and not re.match(r'^(?:它|这|那|然后|之后|因为|所以|但是|不过)',clause):options.append(clause)
    return list(dict.fromkeys(options))


def fact_fragments(facts):
    """Literal single clauses from this saved result, never generated prose."""
    return list(dict.fromkeys(s.strip() for s in re.split(r'[，。；！？\n]',facts['progress'])
                              if 4<=len(s.strip())<=45))


def clause_scope_issue(text,kind,facts,*,query=''):
    """Every free clause remains a thought, choice or unexecuted proposal.

    Scope is grammatical, not granted by a model verdict or the first "I
    think". Follow-on action phrases can continue an intention; an independent
    noun-led state assertion cannot borrow that intention's permission.
    """
    clauses=[(m.group(1).strip(),m.group(2)) for m in re.finditer(r'([^，。；！？\n]+)([，。；！？\n]?)',text) if m.group(1).strip()]
    mental=r'(?:我(?:还是)?(?:更|只)?(?:喜欢|宁愿|在意|看重|想|要|打算|准备|会|担心|怕|不想|不愿|希望|懒得)|我觉得(?:我|自己|按|先|能|可以|不如|不用|不必|没必要|轻松|踏实|舒服|不舒服|烦|安心|不安|清爽|惦记|别扭)|(?:主要是|因为)我(?:想|不想|不愿|怕|担心|宁愿|更喜欢|更在意|在意|希望)|我的(?:目标|打算|想法|顾虑)(?:是|就是)(?:想|要|让|把|先|避免)|没关系|嗯|最在意|更在意|在意|看重|比起|宁愿|想|只想|不想|不愿|担心|怕|懒得|就是想|主要是想|省得|免得|按|先按|先把|不按|不把|不选|不要|只按|只把|不如)'
    prospective=r'(?:这样|到时候|需要时|要用时|找的时候|拿的时候|拿起来|取用时|放起来|找起来|也不用|不用|不必|不至于|还能|也能|才不|就能|就不用|避免|省去)'
    intention=r'^(?:我(?:更?想|只想|要|打算|准备|会)|只想|想|不想|先把|先按|按|不按|只按|只把)'
    benefit=r'^(?:更省事|更省心|更轻松|特别不累|不太费劲|少费点力|省点力)'
    placement=r'^(?:(?:最?[新旧早晚轻重大小深浅]的|其他的|剩下的|其余的)(?:书|文件|纸张)?)(?:先|再|就|都)?(?:放|摆|排|上面|下面|中间|靠前|靠后)'
    action=r'^(?:先|直接|接着|慢慢)?(?:扫一眼|扫一遍|腾出|留出|留|让|摆|放|收|排|按|写|画|看看|试试|换|挪|移|找|翻|拿|少|多|再|把|给|从|用|打开|检查|核对|阅读|读|擦拭|擦|确认|比较|对照|选择|挑选|整理|清理|分类|记录|标记|保存|归档|试听|调整|折|剪|贴)'
    conditional=future=False
    for clause,ending in clauses:
        inherited_conditional,inherited_future=conditional,future
        clause=re.sub(r'^(?:(?:而且|所以|但是|其实|不过|那就|还是|但|也|真|因为|主要是)[，、 ]*)+','',clause)
        clause=re.sub(r'^那(?=我)','',clause)
        # Closed conversational modifiers keep the same first-person mental
        # scope. They confer no permission on a later factual clause.
        clause=re.sub(r'^我(?:只是|就是|倒是|也只是|就)(?=想|不想|觉得|喜欢|在意|准备|打算)','我',clause)
        clause=re.sub(r'^我现在(?=想|不想|觉得|喜欢|在意|准备|打算)','我',clause)
        clause=re.sub(r'^我仍(?:然)?(?=想|不想|觉得|喜欢|在意|准备|打算)','我',clause)
        clause=re.sub(r'^我还(?=想|不想|准备|打算)','我',clause)
        clause=re.sub(r'^(?:我)?(?:还得|得)(?=先|去|把|找|拿|擦|看)','',clause)
        clause=re.sub(r'^(?:反正)?(?:现在)?(?:又|就是|只是)(?=想|不想|觉得|喜欢|在意|准备|打算)','',clause)
        clause=re.sub(r'^那(?=如果|要是|假如|若|万一)','',clause)
        clause=re.sub(r'^那也(?=没|不|想|就)','',clause)
        starts_conditional=bool(re.match(r'^(?:要是|如果|若|假如|万一|只要|一旦|等(?:把|我|自己|找|拿|取|收|擦|写|画|折|排|放)|等[^，。；！？]{1,24}(?:后|再|就|时)|(?:找|拿|取)(?:到|来).{1,16}后)',clause))
        starts_future=bool(re.match(intention,clause) or re.match(r'^我(?:还是)?(?:更)?想',clause) or re.match(r'^(?:这样|(?:我更喜欢|我宁愿|宁愿)(?:把|按|先)|我觉得(?:能|可以)(?:按|把|先))',clause))
        future_action=re.sub(r'^(?:下次|以后|接下来)(?:我)?(?:想|打算|准备|会|先|只|再)?','',clause)
        explicit_future=future_action!=clause and bool(re.match(action,future_action))
        contextual_intent=kind=='intent' and clause.startswith('先') and bool(re.match(action,clause[1:]))
        first_person_action=(kind=='intent' and bool(re.match(r'^我(?:先|再)',clause))
                             and bool(re.match(action,clause[2:])))
        contextual_intent=contextual_intent or first_person_action
        starts_future=starts_future or explicit_future or contextual_intent
        reconsider=bool(re.match(r'^我再(?:想想|考虑)(?:别的办法|怎么|要不要|一下)',clause))
        example_proposal=(inherited_future and clause.startswith('比如')
                          and bool(re.match(action,clause[2:])))
        starts_future=starts_future or reconsider
        # An exact saved current feeling is not an independent new scene.
        # A saved unexecuted action can also be continued without repeating 我想.
        thought=str(facts.get('thought',''))
        from core.life_reply_context import private_thought_notes
        saved_mental=clause in private_thought_notes(facts).split('，') and len(clause)>=4
        saved_motive=(clause in str(facts.get('purpose','')) and bool(re.match(r'^(?:方便|便于|避免|省去|省得|腾出|留出|让|不想|想)',clause)))
        saved_feeling=(clause in thought and bool(re.match(r'^(?:看着|看起来)(?:心里)?(?:不?安心|烦|不舒服|舒心|踏实)',clause)))
        saved_intention=any(len(part)>=4 and re.match(r'^继续(?:找|拿|收|擦|排|写|画|看|试|折|放)',part)
                            and clause.startswith(part)
                            for part in re.split(r'[，。；！？\n]',thought) if part)
        starts_future=starts_future or saved_intention

        hesitation=re.match(r'^(?:我)?(?:还)?(?:没想好|没决定)(.*)$',clause)
        undecided=bool(hesitation and not re.search(r'了|过|已经',tense_probe(clause)) and not world_predicate(hesitation.group(1) or ' '))
        unknown=bool(re.match(r'^(?:我)?(?:还)?(?:不知道|不确定)(?:它)?(?:还)?(?:能不能|会不会|要不要|是否)',clause))
        taste=re.fullmatch(r'我(?:还)?(?:说不准|没想好|不确定|不知道)(?:自己|我)?'
            r'(?:(?:是不是真的|是不是|是否)(?:很|挺|比较)?(?:喜欢|爱)|喜不喜欢)'
            r'([^，。；！？\n]{1,24})',clause)
        uncertain_taste=bool(taste and not world_predicate(taste[1]))
        modest=bool(re.fullmatch(r'(?:我)?(?:还)?(?:没想好|没决定|没想那么多|没想那么复杂|没什么特别(?:的)?(?:理由|原因)|没有更多(?:的)?(?:理由|原因)|没有特别(?:的)?(?:理由|原因)|没想到别的好处)',clause))
        # An acknowledgment is only this clause. It does not license the next one.
        ack=bool(re.fullmatch(r'(?:好呀|好啊|好的|好|那行|行啊|行吧|行|嗯嗯|嗯|哦)(?:呀|啊|吧)?',clause))
        state_record=' '.join(str(facts.get(k,'')) for k in ('progress','step_taken'))
        not_started_record=bool(re.search(r'(?:还没|尚未|没有|没)开始找|(?:还没|尚未)找(?!到)',state_record))
        from core.life_reply_context import object_missing, search_target, SEARCH_OBJECTS
        target_obj=search_target(clause,facts,query)
        not_yet=bool(not_started_record and re.fullmatch(r'(?:可能|也许|大概)?(?:我)?(?:还没|尚未|没)(?:开始)?(?:去)?找(?:一?[把块个])?(?:抹布|纸巾|笔|剪刀|胶带|钥匙)?(?:呢|啊|呀)?',clause))
        # Resolve the target from the actual reply/question, not another tool's state.
        negative_find=r'(?:还没|尚未|没)找到'
        bound_missing=bool(target_obj and object_missing(state_record,target_obj))
        unfound=bool(re.fullmatch(rf'(?:可能|也许|大概)?(?:我)?(?:{negative_find}(?:一?[把块个])?(?:{SEARCH_OBJECTS})?|(?:{SEARCH_OBJECTS}){negative_find})',clause)
                     and not re.search(r'找过|找了|已经|找不到',clause)
                     and bound_missing)
        from core.life_reply_context import foreign_object
        cond=re.match(r'^(?:可能|也许|大概)?(?:还没|尚未|没)找到(?:一?[把块个])?(?:抹布|纸巾|笔|剪刀|胶带|钥匙)?(?:就|再)(.+)$',clause)
        unfound_then=bool(cond and not re.search(r'找过|找了|已经|找不到',clause)
                          and not world_predicate(cond.group(1)) and not foreign_object(cond.group(1),facts))
        wait=bool(re.fullmatch(r'(?:先)?等(?:下|一下|会|一会儿|一会)',clause) or re.fullmatch(r'(?:先)?等(?:会儿|一会儿|一会|一下|下)再(?:决定|想想|看看|说)',clause))
        defer_decision=bool(re.fullmatch(r'再考虑要不要继续',clause))
        confirm_first=bool(re.fullmatch(r'(?:先|再)?确认一下(?:再说)?',clause))
        looking=bool(re.search(r'有没有',clause) and not re.search(r'已经|(?<!没)找到了',clause) and not foreign_object(clause,facts))
        open_question=bool(re.search(r'(?:怎么样|怎样|如何)[呢啊呀]?$',clause) and not world_predicate(clause) and not foreign_object(clause,facts))
        named=re.match(r'^先(擦|找|看|拿|收)',clause)
        saved_plan=' '.join(str(facts.get(k,'')) for k in ('title','progress','next_step'))
        planned_step=bool(named and named.group(1) in saved_plan and not foreign_object(clause,facts) and not world_predicate(clause))
        conversational=bool(re.fullmatch(r'(?:先)?(?:别急|不急)(?:着动)?',clause) or (re.match(r'^(?:先)?别急着',clause) and not foreign_object(clause,facts)))
        subjective_rest=bool(re.match(r'^(?:(?:我)?(?:就是|只是)?觉得(?:现在)?(?:最)?(?:舒服|轻松|放松|(?:脑子|大脑|心里)(?:有点|太|很)?(?:累|烦|放松))|(?:躺着|歇着|休息|放松|发呆)(?:也)?(?:挺好|不错|舒服))',clause))
        # A bare suggestion to rest or be quiet. 吧/没关系 mark the speech act.
        # A location, 已经, or 坐在/躺在 keeps it a posture claim.
        rest_modal=bool(not re.search(r'床|沙发|椅子|已经|躺在|坐在',clause) and (re.fullmatch(r'(?:那就|那|就|现在)?(?:可以|好好|静静|彻底|先)?(?:休息|安静|坐着|发呆|歇着|歇|放松)(?:一下|一会儿|会儿)?吧?',clause) or re.fullmatch(r'安静(?:一下|一会儿|会儿)?也?(?:没关系|挺好)',clause)))
        governed_plan=bool(re.search(r'(?:得|要(?!是|不)|该)(?:再|先)?(?:去)?(?:找|拿|擦|看|整理|收拾)',clause)
                           and not re.search(r'已经|了|过',tense_probe(clause)) and not foreign_object(clause,facts))
        from core.life_reply_context import recorded_result_report
        recorded_find=recorded_result_report(clause,facts,query=query)
        def plan_follow(fragment):
            fragment=re.sub(r'^(?:就|可能|也许|大概|会|能|可以|暂时|还得|重新|得)+','',fragment)
            return bool(fragment) and re.match(r'^(?:先|再)?(?:放|找|擦|等|看|收|排|拿|整理|检查|确认|别)',fragment) and not world_predicate(fragment) and not foreign_object(fragment,facts)
        # 不然/否则 alone does not exempt the clause. It can continue a plan
        # already opened in this text. 如果/要是 still open their own condition.
        hypothesis=starts_conditional or bool(re.match(r'^(?:不然|否则)',clause) and (inherited_future or inherited_conditional))
        consequent=re.split(r'就',clause,maxsplit=1)[1] if hypothesis and '就' in clause else ''
        bad_consequent=bool(consequent) and not plan_follow(consequent) and (consequent.endswith('的') or '好像' in consequent or world_predicate(consequent) or foreign_object(consequent,facts) or not re.match(action,re.sub(r'^(?:就|可能|也许|大概|会|能|可以|暂时)+','',consequent)))
        # A condition may continue into its own plan. It does not license the
        # next clause, or a consequent that asserts a new state.
        conditional_continuation=bool(inherited_conditional and plan_follow(clause))
        allowed=((hypothesis and not bad_consequent) or conditional_continuation or explicit_future or contextual_intent or saved_feeling or saved_motive or saved_intention or saved_mental or undecided or unknown or modest or ack or not_yet or unfound or unfound_then or wait or defer_decision or confirm_first or looking or open_question or planned_step or conversational or subjective_rest or rest_modal or governed_plan or reconsider or example_proposal or recorded_find or re.match(mental+'|'+prospective,clause)
                or (inherited_future and re.match(action,clause)) or (inherited_future and re.match(benefit,clause)) or (inherited_future and re.match(placement,clause)))
        # Prefix allowlist misses some wishes ("没什么特别想做的", "就坐着发呆").
        # Accept only this clause's own speech act; do not open future scope
        # for a following state claim.
        if not allowed and not uncertain_taste and not non_fact_clause(clause) and not bare_conversation(clause,facts):
            return 'unscoped_world_assertion'
        conditional=(starts_conditional or inherited_conditional) and ending not in '。；！？\n'
        future=(starts_future or inherited_future) and ending not in '。；！？\n'
    return ''


def expression_part_issue(text,kind,facts,*,query=''):
    if not text:return ''
    # These fields express current evaluation or unexecuted intention, never
    # lived history. A clause that only repeats a saved find is not a new past.
    from core.life_reply_context import recorded_result_report
    def without_recorded_finds(value):
        kept=[]
        for match in re.finditer(r'([^，。；！？\n]*)([，。；！？\n]?)',value):
            clause,end=match.group(1),match.group(2) or ''
            kept.append(end if clause.strip() and recorded_result_report(clause.strip(),facts,query=query) else clause+end)
        return ''.join(kept)
    past_probe=tense_probe(without_recorded_finds(text))
    for word in ('为了','除了','不过','通过','超过','过得','过来','过去'):past_probe=past_probe.replace(word,'')
    if re.search(r'了|过|曾经|以前|当时|那会儿|那时候|小时候|童年|昨天|昨晚|上次|刚|已|买的|看见|听见|发现|放着|摆着',past_probe):
        return 'ungrounded_expression'
    if experience_attributive(text):
        return 'ungrounded_expression'
    for modifier in re.findall(r'(?:新|最近|之前|先前)(?:换|取|挑|选|搬|翻|标)(?:来|回|出|好|到)?的',text):
        if modifier not in facts.get('progress',''):return 'unrecorded_object_history'
    if re.search(r'(?<!没)有(?!点|些|趣|意思|效|用|必要|机会|道理|耐心|条理|空|个想法|(?:你|我)(?:在|陪))|(?:里|上|旁边)是',existence_probe(idea_question(text))):
        return 'ungrounded_expression'
    recorded=' '.join(values(facts))
    for match in re.finditer(r'([^，。；！？\n]{0,8})(?:(?<![哪这那])里|上|旁边|下面|里面|上面)的([^，。；！？\n]{1,8})',text):
        head=match.group(1)[-2:]
        if head not in recorded and match.group(2) not in recorded and match.group(0) not in recorded:
            return 'ungrounded_expression'
    for token in re.findall(r'[那这](?:本|只|张|个|把|条|盏|瓶|块)',text):
        if token not in recorded:return 'ungrounded_expression'
    if re.search(r'没通过检查|未通过(?:检查|核对|审核)|通过核对|重写|JSON|参考状态|延续内容|用户|模型|生成|角色设定|人设|设定里|角色身份|按设定|程序设定|用具体做法|具体做法能|用日常口语|补充一个理由',text):
        return 'internal_process_expression'
    # New observable scenery belongs in a saved world event, not in a free
    # opinion or a future sentence that presupposes it is already present.
    for cue in ('阳光','日光','灰尘','光线','气味','香味','温度','挡光'):
        if cue in text and cue not in recorded:return 'ungrounded_expression'
    # A preference cannot smuggle an existing scene via a definite location
    # ('in that pile of pens'). Such a description must be an actual span of
    # the saved record, not merely judged plausible by the weak local critic.
    for span in re.findall(r'在(?!意|乎|于)[^，。；！？]{1,22}?(?:里|旁边|上面|下面)|那(?:堆|支|摞|盒|瓶|盏)[^，。；！？]{0,12}',text):
        if span not in recorded:return 'ungrounded_expression'
    for clause in re.split(r'[，。；！？\n]',text):
        worry=re.search(r'(?:我)?(?:担心|怕)(.*)',clause)
        if worry and not re.match(r'^(?:我|自己)?(?:再|到时候|以后|每次)?(?:(?:取书|拿书|找书)(?:都)?(?:得|要|还得|还要)(?:重新|再|来回)?(?:翻|找|认|记)|忘|记|认|找|分不清|拿错|看错|看漏|弄混|漏看|误删|删错|漏掉|麻烦|太麻烦)',worry[1]):
            if worry.group(0) not in recorded:return 'unrecorded_rationale_scene'
    key_binding=re.search(r'(?:Ctrl|Alt|Shift|Win|Cmd)(?:[+＋ -][A-Za-z0-9]+)*.{0,8}(?:全选|复制|粘贴|删除|保存|打开)',text,re.I)
    if key_binding and key_binding.group(0) not in recorded:return 'unrecorded_procedural_detail'
    if re.search(r'(?:手边|手中|手头|手里|兜里|口袋里|桌角)[^，。；！？]{0,6}的',text):return 'unrecorded_possession_location'
    if re.search(r'(?:先把|我想把|我打算把|我准备把|再把|检查|整理|清理|收拾)(?:你|你的)',text):
        return 'world_user_ownership_mix'
    trial=re.search(r'怎么.{0,8}都.{0,5}(?:试不|擦不|找不到|不着|不对|不成)',text)
    if trial and trial.group(0) not in str(facts.get('progress','')):
        return 'unrecorded_attempt_outcome'
    from core.life_reply_context import completed_step_issue,tool_reference_issue,unmet_tool_issue,search_outcome_issue
    issue=tool_reference_issue(text,facts) or completed_step_issue(text,facts) or unmet_tool_issue(text,facts) or search_outcome_issue(text,facts,query=query)
    if issue:return issue
    if '撞眼睛' in text:return 'malformed_expression'
    return detail_issue(text,facts) or factual_vocabulary_issue(text,facts) or clause_scope_issue(text,kind,facts,query=query)


def dialogue_projection(history,facts):
    """Only actual utterance spans, never a generated summary or experience.

    Old assistant prose can contain an unrecorded story. Keep its current
    choices as conversational context; authoritative world facts come from
    the separately validated saved record packet.
    """
    projected=[]
    for row in history[-6:]:
        text=row.get('content','')
        if not isinstance(text,str):continue
        if row.get('role')=='user':
            projected.append({'role':'user','content':text[:600]})
        elif row.get('role')=='assistant':
            if not expression_part_issue(text,'view',facts):
                selected=text
            else:
                pieces=list(re.finditer(r'[^，。；！？\n]+[，。；！？]?',text))
                kept=[]
                for m in pieces:
                    clause=m.group(0).rstrip('，。；！？')
                    # Preserve actual spoken facts only when the whole clause
                    # is literally in the authoritative saved result.
                    saved_fact=len(clause)>=4 and clause in facts['progress']
                    if saved_fact or not expression_part_issue(clause,'view',facts):kept.append(m.group(0))
                selected=''.join(kept)
            if selected:projected.append({'role':'assistant','content':selected[:240]})
    first=next((i for i,row in enumerate(projected) if row['role']=='assistant'),None)
    if first is None:return []
    return projected[max(0,first-1):]


def cited_report(text,facts,*,query=''):
    """Every clause restates a saved result. No model call is required."""
    from core.life_reply_context import recorded_result_report
    clauses=[s.strip() for s in re.split(r'[，。；！？\n]',text) if s.strip()]
    ack=r'(?:好呀|好啊|好的|好|那行|行啊|行吧|行|嗯嗯|嗯|哦)(?:呀|啊|吧)?'
    return bool(clauses) and all(recorded_result_report(clause,facts,query=query) or re.fullmatch(ack,clause) for clause in clauses)


def activity_question(facts, query):
    from core.activity_arrangements import command
    from core.dialogue_context import asks_current_action
    from core.short_reading import invitation
    if (asks_current_action(query) or command(query) or
            facts.get('event_kind')=='start' and facts.get('title','').startswith('阅读《') and invitation(query)):
        return 'status'
    if facts.get('purpose') and re.search(r'(?:为什么|怎么会|为啥).{0,8}(?:选|做|开始|想要|想去|整理|画|读|折)',query):
        return 'reason'
    if facts.get('title','').startswith('阅读《') and re.search(r'第[一二]段|短文里|文中|搪瓷杯',query):
        return 'passage'
    return None


def missing_action_source(text, facts):
    """Require a character execution source for an asserted acquisition or perception."""
    from core.room_activities import intent_for_display
    event={'kind':facts.get('event_kind','continue'),'progress':facts.get('progress',''),
           'step_taken':facts.get('step_taken','')}
    sources=[{'kind':'continue','progress':p} for p in facts.get('purpose_sources',())]
    if intent_for_display(text,[event,*sources]) != text:
        return '候选提到了既有物品的取得经过，当前执行来源没有相应取得动作'
    executed=event['progress'].split('：“')[0]
    if event['step_taken']=='写下活动打算' or executed.startswith('在活动笔记里'):
        executed='写下活动打算'
    for clause in re.split(r'[。；！？，]',text):
        if re.search(r'如果|假如|要是|想象|希望|打算|等到|能否|想看看|还没|没有|书[中里]|文[中里]|原文',clause):
            continue
        for relation, assertion, supported in (
            ('目击',r'(?:亲眼|当时|我刚刚?|刚才我|我在.{0,8})(?:看见|看到|见到)',r'看见|看到|见到|观察到|目睹'),
            ('取得',r'(?:我|自己)(?:刚刚?|已经|才)?(?:收到|接过|领到|拿到|购买|取得|买到|借到)(?:了|过)',r'收到|接过|领到|拿到|购买|取得|买到|借到|交给小悠'),
            ('使用朋友物品',r'(?:已经|刚才|刚刚|我正)(?:用|拿|把)(?:了)?你',r'交给|递给|接过|收到|使用|用你|拿你')):
            if re.search(assertion,clause) and not re.search(supported,executed):
                return '待核对原话「'+clause+'」声称'+relation+'；小悠的执行事件只支持「'+executed+'」'
    return ''


def activity_evidence(facts,kind,query):
    """The writer and reviewer must see the same event at the same granularity."""
    packet={k:facts[k] for k in ('title','place','status','phase','progress','step_taken','purpose','thought','next_step','material') if facts.get(k)}
    if kind=='free_share':
        packet={'角色自己已提交的步骤':facts['progress'],'当前活动':facts['title'],
                '当下的想法（仅供表达，不证明物品或过去经历）':facts.get('thought','')}
        if facts.get('note_content'):packet['笔记原文（仅是写下的提议）']=facts['note_content']
        if facts.get('earlier_note'):packet['同一活动先前写下的提议']=facts['earlier_note']
        if facts.get('source_user_text'):
            packet['朋友的原话（不证明小悠的经历）']=facts['source_user_text']
    if kind=='reason':
        from core.room_activities import intent_for_display
        actions=[{'kind':facts.get('event_kind','continue'),'progress':facts.get('progress','')}]
        actions.extend({'kind':'continue','progress':p} for p in facts.get('purpose_sources',()))
        packet={'当前选择':facts['title'],'当时的意图（不证明过去经历）':intent_for_display(facts['purpose'],actions),
                '小悠已执行':facts.get('progress','')}
        if facts.get('purpose_sources'):
            packet['选择之前的取得记录']=facts['purpose_sources']
        if facts.get('previous_result'):
            packet['前项执行结果']=facts['previous_result'].partition('：“')[0]
        if facts.get('event_kind')=='start' and not facts.get('change_request') and facts.get('step_taken'):
            packet['小悠已执行']=facts['step_taken']
        if facts.get('change_request'):
            packet={'朋友当时的邀请':facts['change_request'],'当前选择':facts['title'],
                    '当时的意图（不证明过去经历）':facts['purpose'],
                    '前项执行结果':facts.get('previous_result','').partition('：')[2],
                    '小悠已执行':facts.get('progress','')}
        elif facts.get('previous_result'):
            packet['选择来源']='小悠自主选择，活动先后关系不构成用户指令。'
    if kind=='status':
        packet={k:facts[k] for k in ('title','place','phase','status','progress') if facts.get(k)}
        if facts.get('change_request'):
            packet['已结束的动作']=facts.get('previous_result','').partition('：')[2]
            packet['已发生的位置变化']='小悠来到新活动地点。原物品的去向以已结束的动作记录为限。'
    return packet


def activity_answer(provider,facts,query,kind,previous,cancelled,boundary_prompt,check):
    """Word the selected event, then review it against the same typed evidence."""
    from core.proactive_generation import acceptable
    from core.expression_quality import expression_issue
    from core.short_reading import material_issue,reading_evidence
    from llm.diagnostics import logger
    facts=dict(facts)
    material=reading_evidence(facts)
    if material:
        facts['material']=material
    packet=activity_evidence(facts,kind,query)
    instructions={
        'status':'只用一句简短口语，把当前 progress 换成第一人称回应朋友。只讲已经到的这一步，无须添加环境、天气、用具或成果。当前暂停就说明暂停。',
        'reason':'朋友在问为什么选现在这件事。结合选择者和当时的用意，随口说一句缘由。有改约就回应该邀请。可以说现在的想法。执行记录是已发生的步骤。',
        'passage':'围绕对方提到的已读文字说自己的看法。引文必须逐字来自已读内容。可自由联想，不能把想象的细节说成原文。',
        'free_share':'你想找朋友聊刚才这件事。用一两句聊一个刚发生的具体细节，再说你自己的感受、想法或者想问朋友的事。'}
    if kind=='reason' and facts.get('change_request'):
        instructions[kind]='朋友问刚才为什么换活动。用自己的话向朋友解释这次邀请如何改变了你的安排，随口说一句。'
    if kind=='status':
        instructions[kind]+=' progress 是已经实际发生的这一步；回答当前活动时，保留这一步的时态。'
    if kind=='free_share':
        # An opt-in already exists. The event alone grounds the new message;
        # the reviewer still has both parties' sources for independent attribution.
        packet={'刚刚亲自做的事':facts['progress']}
        if facts.get('note_content'):packet['笔记中的提议（尚未执行）']=facts['note_content']
        instructions[kind]='用自己的话和朋友聊聊刚刚做的这一步，以及你此刻的心情、想法或好奇的事。不要续写动作的结果。'
        if facts.get('earlier_note'):
            packet['先前写在笔记里的提议']=facts['earlier_note']['text']
            instructions[kind]='朋友看不到你的笔记。告诉朋友你正在琢磨笔记里的哪件事，以及你现在怎么看。笔记里的提议还没执行。'
    if kind=='reason':
        if facts.get('change_request'):
            instructions[kind]='对邀请你的朋友解释这次改约。只用决定时的依据说当时为什么选；若想说此刻的感受，分开说。'
        else:
            instructions[kind]='你自己选了眼下的活动。朋友好奇为什么。告诉朋友你想借这件事做什么；用你自己的口吻说。'
    prompt=[{'role':'system','content':'你是小悠，在和朋友聊天。'+instructions[kind]+' 写一句完整简短的口语，约二三十字。用户物品属于用户；作品中的事属于作品。只填写答话。'+boundary_prompt},
            {'role':'user','content':json.dumps({'小悠自己的虚拟活动记录':packet,'当前话题':query},ensure_ascii=False)}]
    if kind=='reason' and not facts.get('change_request'):
        # The choice is already saved. A previous story is evidence for the
        # reviewer, but is not a second writing topic for this explanation.
        choice={k:packet[k] for k in ('当前选择','当时的意图（不证明过去经历）')}
        prompt=[{'role':'system','content':'请把这次的选择用意转述成一句小悠对朋友说的话。二三十字即可；用意仍是打算，不补过去做过的事。'
                +json.dumps(choice,ensure_ascii=False)+boundary_prompt},{'role':'user','content':query}]
    replacement=facts.get('change_request') and kind in ('status','reason')
    if replacement:
        # Use the original speaker roles. The private evidence is not a new
        # user message and the style snapshot is not a historical motive.
        aim=('用一句口语向朋友转述当时保存的用意。朋友就是提出邀请的人。省略背景，只说这次选择的缘由。'
             if kind=='reason' else '用第一人称转述刚刚执行的这一步。写清手头的动作，不提前说下一步。')
        prompt=[{'role':'system','content':'你是小悠。'+aim+' 已保存的记录：'+json.dumps(packet,ensure_ascii=False)+boundary_prompt},
                {'role':'user','content':facts['change_request']},{'role':'user','content':query}]
    reason=''
    text=''
    for attempt in range(4):
        if cancelled.is_set():return '', 'cancelled'
        correction=[] if not reason else [{'role':'user','content':'核对提示（不要对朋友提及）：'+reason+'。舍弃有误的草稿，直接说自己的话。'}]
        if replacement and reason:
            correction=[{'role':'system','content':'上稿未通过。'+
                ('回到这次邀请和你答应时的用意，不另找过去发生的事作理由。' if kind=='reason' else '按已记录的动作说当前进度。')}]
            # Keep the actual question last even on factual repair.
        from core.proactive_generation import json_object,structured_format
        fields={'答话':{'type':'string','minLength':2}}
        if replacement or kind=='reason':
            # End on a sentence boundary naturally. A character budget can
            # terminate a perfectly valid JSON string in the middle of speech.
            fields['答话']['pattern']=r'^[^。！？\r\n]+[。！？]$'
        messages=([*prompt[:1],*correction,*prompt[1:]] if replacement else prompt+correction)
        raw=provider.chat(messages,response_format=structured_format(provider,fields),timeout=30)
        try:
            body=json_object(raw)
            text=body.get('答话','').strip() if isinstance(body,dict) and isinstance(body.get('答话'),str) else ''
        except ValueError:
            text=''
        if cancelled.is_set():return '', 'cancelled'
        reason='' if acceptable(text) and len(text)<=140 else '需要简短完整的聊天正文'
        # Repeating a requested current fact is allowed. The outbound channel
        # continues checking previous messages and the independent delivery proof.
        if not reason:
            reason=(material_issue(facts['title'],text) or activity_conflict(text,facts)
                    or detail_issue(text,facts) or expression_issue(text,previous if kind=='free_share' else ())
                    or (check(text) if check else ''))
        if reason=='ungrounded_expression':
            reason='活动记录只支持这一步：'+facts.get('progress','')+'。舍去记录之外的具体物品、动作和效果。'
        if not reason and kind=='passage' and material:
            if any(q not in material['已读原文'] for q in re.findall(r'[“「]([^”」]+)[”」]',text)):
                reason='引号里的文字在已经读到的段落中找不到，请逐字引用，或者只说自己的感受'
        from core.epistemic import FACT_RETRY_HINTS
        reason=FACT_RETRY_HINTS.get(reason,reason)
        if reason:
            reason+=' 上一稿为「'+text[:90]+'」。'
        issues=[]
        if not reason and not review(provider,text,facts,cancelled,query=query,room_intent=kind,issues=issues):
            reason=next((i for i in issues if i),'请只使用当前事件里的事实，把自己的用意和已经做到的事分开')
        if not reason:return text,''
        logger.info('activity_answer kind=%s attempt=%d result=rejected reason=%s',kind,attempt+1,reason)
    return '', 'ungrounded_expression'


def activity_conflict(text,facts):
    recorded=facts.get('progress','')+' '+facts.get('step_taken','')
    # A friend's possession can inspire a drawing. Using the actual object
    # requires a step that establishes access to it, not just a chat mention.
    for clause in re.split(r'[，。；！？,\n]',text):
        use=re.search(r'(?:我(?:自己)?(?:刚刚?|已经|正(?:在)?|顺手|还)?|刚刚?|已经)(?:拿(?:了|着|起)?|用(?:了|着)?|把|接过|拆开|收下)(?:了)?(?:那|这)?(?:个|些|几张|张)?你(?:刚(?:刚)?|今天|昨天|之前)?(?:买(?:来|回)?|带来|做|折|画|寄来|挑|准备)?的([^，。；！？]{1,16})',clause)
        if use and not re.search(r'如果|假如|要是|还没|没有|想象|打算|能不能',clause[:use.start()]):
            item=re.split(r'垫|放|贴|塞|铺|画在|折成|做成|来|当作|给|在|了',use[1],maxsplit=1)[0]
            if item and not ('你' in recorded and item in recorded):
                return '用户拥有的物品没有交给小悠使用；现在实际记录的是'+facts.get('progress','')
    place=facts.get('place','')
    if place:
        for location in re.findall(r'(?:我(?:现在|这会儿)?(?:正)?(?:坐|站)?在|我正坐在)(沙发|床|书店|书架|书桌|桌边|窗边|图书馆)',text):
            if location not in place and not (location=='桌边' and '桌' in place):
                return '实际位置是'+place+'；不要把活动说成发生在'+location
    if '画纸' in recorded and not re.search(r'画[过出下了]|笔[画迹]|涂|落笔',recorded):
        if re.search(r'画了|画出了|刚画|已经画|这是.{0,4}第一笔|添了.{0,5}笔|落了.{0,3}笔',text):
            return '目前只记录了'+facts.get('progress','')+'，尚未记录落笔或画出的内容'
    if re.search(r'你(?:现在|刚才|刚刚)?(?:正在|在)(?:看书|读|翻书|画画)',text):
        return 'wrong_activity_owner'
    if facts.get('status')!='completed' and re.search(r'(?:已经|我|刚)?(?:全都|全部|刚刚)?(?:读完|看完|画完|做完)(?:了|啦)|(?:已经|刚刚)读完',text):
        return 'premature_completion'
    if facts.get('phase')=='waiting' and re.search(r'我?(?:正在|还在|继续在)(?:看书|读|翻书|画)',text):
        return 'activity_paused'
    if facts.get('phase')=='active' and re.search(r'(?:刚刚?|暂时|已经)?(?:停下|暂停|合上书)(?:了|来)?[。！!，, ]*$',text):
        return 'activity_resumed'
    if facts.get('status')=='planned' and re.search(r'正在|已经|刚刚|刚(?:翻|读|看|画)',text):
        return 'activity_not_started'
    return ''


def generate(provider,facts,query,previous,cancelled,*,share=False,boundary_prompt='',check=None,user_turn=False,dialogue_anchor='',dialogue_history=()):
    from core.proactive_generation import structured_format,json_object
    from core.expression_quality import expression_issue,everyday_issue,progress_issue
    if not facts or not facts.get('progress'):return '', 'ungrounded_expression'
    kind=activity_question(facts,query) if user_turn and not share else None
    if kind:
        return activity_answer(provider,facts,query,kind,previous,cancelled,boundary_prompt,check)
    facts=reply_facts(facts,query)
    from core.life_reply_context import reply_task
    conversation_task=reply_task(facts,query,dialogue_anchor)
    preference_question=user_turn and conversation_task['kind']=='preference'
    choice_question=conversation_task['choice'] and not preference_question
    reason_question=any(w in query for w in ('为什么','理由','不一定同意','不同意'))
    disagreement=any(w in query for w in ('不一定同意','不同意','不这么觉得','不赞同'))
    vague_disagreement=disagreement and not any(w in query for w in ('因为','我觉得','我更喜欢','我更想','应该','更好'))
    next_question=conversation_task['kind']=='plan'
    from core.dialogue_context import asks_recent_action
    report_question=user_turn and asks_recent_action(query)
    later_question=report_question or any(w in query for w in ('后来','最后','结果怎样','后续'))
    options=record_options(facts)
    fragments=fact_fragments(facts) if user_turn and not (later_question or choice_question or next_question or preference_question) else []
    if (share or report_question) and not options:return '', 'ungrounded_expression'
    free_key='未做打算' if next_question else '现在看法'
    prefixes=(['我想','我打算','我准备','我会'] if next_question else
              ['主要是','因为','不然','比起','宁愿','省得','免得','要是','我更喜欢','我觉得'])
    if dialogue_anchor:prefixes=[p for p in prefixes if p not in dialogue_anchor] or prefixes
    expression_pattern='('+ '|'.join(prefixes)+r')[^了过昨刚已曾有]{0,68}'
    expression_pattern='^'+('('+expression_pattern+')?' if share or later_question else expression_pattern)+'$'
    schema={'引用进展':{'type':'string','enum':options if share or report_question else ['',*options] if later_question else ['',*fragments]},
            free_key:{'type':'string','minLength':0 if share or later_question else 1,'maxLength':76,
                      'pattern':expression_pattern}}
    # Keep saved motives and pending actions available for ordinary replies too.
    # Omitting these forced the small writer to invent a new reason from only
    # the completed result. They are context, never evidence of a new action.
    from core.life_reply_context import writer_notes
    writing_facts=writer_notes(facts)
    if user_turn:
        # The current result and pending step describe this chat. A distant
        # close condition is still available to all state/fact validators, but
        # need not displace the concrete question in the small writer's prompt.
        writing_facts.pop('活动的收尾目标（不表示已经达成）',None)
        writing_facts.pop('尝试结果类型',None)
    from core.grounded_wording import last_method
    current_method=last_method(dialogue_projection(list(dialogue_history),facts),dialogue_anchor) if user_turn else ''
    finished_without_plan=facts.get('status')=='completed' and not facts.get('next_step') and not current_method
    if finished_without_plan:
        writing_facts['活动状态']='已结束，没有待执行步骤'
        # The old executed action and its purpose remain in authoritative
        # facts/review. They are not an instruction for the next utterance.
        writing_facts.pop('这次尝试的动作',None)
        writing_facts.pop('自己的动机',None)
    if current_method:
        # A new choice discussed in chat is not a completed world event, and
        # must not be displaced by the older unrelated background plan.
        writing_facts.pop('尚未执行的打算',None)
        writing_facts['本轮已说出的排序选择（不是已完成动作）']=current_method
        if re.search(r'颜色|大小',current_method):
            writing_facts['排序含义']='这是外观排列，不是根据颜色或大小判断年代、作者、内容或磨损。可以谈想尝试的排列效果，不假称已经看到。'
        elif re.search(r'年份|年代',current_method):
            writing_facts['排序含义']='这是按书目信息排列，不是按封面磨损判断新旧，也不表示读过。理由和下一步接这一标准。'
    direct_wording=user_turn and not later_question
    minimal_format=(direct_wording and (preference_question or (not choice_question and not current_method
                    and conversation_task['kind'] in ('plan','reason','disagreement'))))
    error='ungrounded_expression'
    from core.epistemic import FACT_RETRY_HINTS
    from llm.diagnostics import logger
    for attempt in range(4):
        if attempt and user_turn:
            logger.info('life_reply attempt=%d stage=%s reason=%s',attempt,stage,error)
        if cancelled.is_set():return '', 'cancelled'
        stage='output'
        task=('分享一个本次具体结果，可加一句当下感想。' if share else
              '直接回应用户当前问点，说明自己的理由、偏好或下一步；不重复上句。')
        prompt=('你是小悠，像朋友一样聊天，直接回答，不写说明书。'
            '引用进展只能选保存的原句，接话时留空。现在看法表达当下选择及理由，未做打算说想做什么。'
            '自由表达不新增过去经历、已做动作或未记录物品，不使用过去语气。不为解释偏好杜撰物品性质、光照或灰尘等场景。'
            '说一两句平常聊天的完整短话，不写比喻、抒情散文，不把旧物说成人生故事。不要谈角色设定、模型或生成过程，不说公平合理、直接解决问题等空结论。'
            '\n【保存的生活记录】'+json.dumps(writing_facts,ensure_ascii=False)+
            ('\n【上句实际说过的话，仅定位想法，不证明经历】'+json.dumps(dialogue_anchor[:180],ensure_ascii=False) if dialogue_anchor and user_turn else '')+
            ('\n【主动表达任务】'+json.dumps(query,ensure_ascii=False) if not user_turn else '')+
            '\n'+boundary_prompt+'\n'+task+
            ('\n用户问原因时：说如果换一种做法会麻烦在哪里；不要再说一遍原来的好处。' if user_turn and any(w in query for w in ('为什么','理由')) else '')+
            ('\n想下一步时，接着当前正在聊的选择说想怎样试，不回到活动开头。' if next_question else '')+
            ('\n换一个新角度回答，别换词复述，不回顾历史，不写半句话。' if attempt else '')+
            ('\n直接输出一句聊天正文，不要JSON，不提资料。'+('' if preference_question else '用我想、我打算、我准备或我会开头。' if next_question else '用因为、主要是、比起、宁愿、我更喜欢或我觉得自然接话。') if direct_wording else '\n输出两个字段：引用进展、'+free_key+'。'))
        if error in FACT_RETRY_HINTS:
            prompt += '\n'+FACT_RETRY_HINTS[error]
        if direct_wording:
            retry_advice={'semantic_REPEAT':'上次只是重说已有内容。这次回应当前问句，可以澄清意愿或没有更多安排，不把旧话换词冒充新内容。',
                'semantic_OFF_TOPIC':'上次离开了当前问点。这次只接当前活动和上句的具体想法。',
                'semantic_POETIC':'上次太抽象。这次说具体物品、做法或取舍。',
                'ungrounded_expression':'上次夹带了没有依据的状态或经历。只以保存的情况为前提，新动作明确说打算。',
                'unscoped_world_assertion':'这次说清自己的看法或未做打算，不报告没有记录的新状态。',
                'report_style':'换成平时发消息的说法，具体说自己嫌哪一步麻烦、想省哪点事。',
                'repeated_completed_step':'已有明确结果的步骤不用再等待或重做。接着真正未完成的部分说打算。',
                'repeated_completed_activity':'这件活动已经完成。接着当前想法聊，不再把原任务当成还没做。',
                'unrecorded_tool_reference':'纸巾不等于纸巾盒，文件不等于新工具。不要打开或使用没有记下的容器；只接现有物品和未做的事。',
                'unmet_tool_prerequisite':'工具还在找，不能假定已经拿到。先说想找，或明确等找到后再做什么。',
                'unrecorded_search_outcome':'看得见的记录没有这一状态。不要把计划说成还没找到、还没开始、找过或已经找到。信息不够就说还不确定。记录明确写了尚未找到时，可以照实说，不必编一次失败。',
                'world_user_ownership_mix':'这是小悠自己这边的活动。只说自己的物品与打算，不安排对方操作。',
                'unrecorded_attempt_outcome':'记录没有说反复试过或者失败。只说此刻想法与尚未做的打算。'}.get(error,'直接回应当前问句，保留已经说定的选择。')
            if vague_disagreement and error in ('semantic_OFF_TOPIC','semantic_REPEAT','repeated_expression','unscoped_world_assertion'):
                retry_advice='对方还没说具体不同点。不要把上一句原话再说一遍。问他不同意哪里，或说明没有更多理由。'
            task=('对方还没说具体不同意哪里，不用猜他的立场。先简短保留自己的选择，再问他在意哪一点，或者商量尚未决定的部分；不再重复上轮解释。' if vague_disagreement else
                  '回应不同意见，可以保留自己的选择。说自己愿意付出哪点代价换取什么，不复述旧好处，也不替对方编立场。' if disagreement else
                  '原活动已经完成。接着此刻保存的念头说现在想做什么，或还没有下一件事的安排；不用列操作流程，不硬找活干，不编新道具。' if next_question and finished_without_plan else
                  '接着上句的打算，说明准备怎样实施：具体操作顺序或试法，不重说大方向。使用记录里的物品；前提尚未满足时，说等前提满足后想怎么做。' if next_question else
                  '给一个明确的做法或排序偏好，回答你想按什么排；不要回避选择。' if choice_question else
                  '聊的是上句想休息的选择，不是整理桌面的理由。对比暂时休息与勉强找活干，表达自己的取舍；只谈当前意愿，不归因为身体症状，不回顾整理过程，不复述不想动的原话。' if reason_question and finished_without_plan and re.search(r'休息|放松|躺(?:平|会|一会)|歇',dialogue_anchor) else
                  '说说为什么偏向上句的选择。可以只是好奇、想试试某种排列，不必硬说更高效、更方便；尚未看到的效果说想看看，不当成既成结果。不要把颜色当年代、把排序当寻找工具。' if reason_question else
                  '回应朋友对这件小事的兴趣，说说自己在意的具体地方，或接着已保存的打算往下聊。')
            if not choice_question and not current_method:
                task=conversation_task['guidance']
            extra=(('只选一种分类维度，直接说自己想怎么排。','用一句话说自己的选择。','直接回答当前问的顺序或做法。') if choice_question else
                   ('从另一种做法的代价来解释，不改掉原选择。','说自己想避免哪一步麻烦，不编身体感受。','说一个尚未提过的取舍，不重说原理由。') if reason_question else
                   ('只说当前活动的一小步操作。','说清如何实行刚才的打算。','保留当前话题，不换到其他活动。'))
            prompt=('你是小悠，和朋友聊自己正在做的小事。直接回应最后一句，一两句日常短话。'
                '只以保存的情况为前提：已经完成的动作不用再安排；还没确认找到的工具不能当成已经拿在手里。'
                '想法可以改变，但新打算不是已经做过。不要猜朋友的经历，也不要给自己添没记录的道具、位置或操作功能。'
                '\n【保存的生活记录】'+json.dumps(writing_facts,ensure_ascii=False)+'\n'+boundary_prompt+
                '\n本轮要回答：'+task+
                '\n不用每次推进任务或找新理由；确实还没决定的地方就坦率说没想好，别硬凑做法、比喻或大道理。'+
                ('\n'+retry_advice if attempt else '')+
                '\n只输出聊天正文，不要JSON。')
        messages=[{'role':'system','content':prompt}]
        if user_turn:
            actual=list(dialogue_history)
            if actual and actual[-1].get('role')=='user' and actual[-1].get('content')==query:actual.pop()
            if not actual and dialogue_anchor:actual=[{'role':'assistant','content':dialogue_anchor}]
            projected=dialogue_projection(actual,facts)
            # Once a chore has ended, the latest exchange locates the current
            # wish. Older openings still participate in all duplicate checks
            # and remain untouched in the DB, but are not task instructions.
            messages.extend(projected[-2:] if finished_without_plan else projected)
            messages.append({'role':'user','content':query})
        constrained=direct_wording and attempt>0
        output_schema=schema
        source_only=(share or report_question) and attempt==3
        if source_only:
            # The existing share format already permits no extra opinion.
            # Ask the captured model to select only this new saved result on
            # the last try. No application-written reply or skipped policy gate.
            output_schema={**schema,free_key:{'type':'string','enum':['']}}
            messages[0]['content']+='\n这次只选当前这一条保存的结果，额外看法留空；不要再补细节。'
        if constrained:
            from core.grounded_wording import wording_schema
            output_schema=wording_schema(facts,' '.join(values(facts)),next_question=next_question,
                choice_question=choice_question,reason_question=reason_question,history=dialogue_history,anchor=dialogue_anchor,disagreement=vague_disagreement,
                conversational=not choice_question and not current_method)
            if conversation_task.get('reading_invite'):
                # The accepted start supports an intention. On retry, ask only
                # for future wording, leaving the content and style to the writer.
                output_schema['话'] = {**output_schema['话'], 'pattern':
                    r'^(我想|我先|那我先|我准备|我打算|我会先)[^了过刚已曾昨？?]{3,32}[。！]?$'}
            pattern=output_schema['话']['pattern']
            state_options=list(dict.fromkeys([facts['progress'],*[p.strip() for p in re.split(r'[，。；！？\n]',facts['progress']) if p.strip()]]))
            safe_dialogue=[row['content'] for row in messages[1:-1] if row.get('role')=='assistant']
            # The latest actual utterance is the reply target. An older full
            # opening must not compete with it and restart the completed chore.
            thread_options=safe_dialogue[-1:] or [v for v in (facts.get('next_step',''),writing_facts.get('现在的想法（不作为发生记录）','')) if v] or ['']
            current_thought=writing_facts.get('现在的想法（不作为发生记录）','')
            if current_thought and next_question and finished_without_plan:
                thread_options=[current_thought]
            elif (current_thought and not any((choice_question,reason_question,next_question,later_question))
                    and not any(current_thought in row.get('content','') for row in dialogue_history if row.get('role')=='assistant')):
                # Continue an actual saved thought that has not been spoken,
                # rather than selecting the whole old opening as the new idea.
                thread_options=[current_thought]
            citations=[''] if error=='repeated_expression' else ['',*fragments]
            messages[0]['content']=messages[0]['content'].replace('只输出聊天正文，不要JSON。','只输出指定的JSON对象，话字段是一两句聊天正文。')
            if minimal_format:
                messages[0]['content']+='\n只填写话字段，不抄写参考资料，不解释格式。'
            else:
                output_schema={'引用进展':{'type':'string','enum':citations},
                               '参考状态':{'type':'string','enum':state_options},
                               '延续内容':{'type':'string','enum':thread_options},**output_schema}
                messages[0]['content']+='\n引用进展可留空，或只选一小段真实记录作为接话的对象；话字段只写当前想法或未做打算，不复述引用，不续编经历。参考状态和延续内容只帮助定位，不解释这些字段。按指定JSON输出。'
        if preference_question:
            messages[0]['content']+='\n'+conversation_task['guidance']
            if attempt==3:
                messages[0]['content']+='\n只回答自己此刻是否喜欢这件事；没有把握就直说还不确定。不说明过去、不补理由、不转问。'
        if report_question:
            messages[0]['content']+='\n用户在问刚才做了什么，只选一条保存的进展即可。现在看法可空；不要为了接话重写既成动作或添加新状态。'
        from llm.ollama import OllamaProvider
        sampling={'temperature':(.35,.5,.65,.8)[attempt]} if isinstance(provider,OllamaProvider) and user_turn else {}
        raw=provider.chat(messages,response_format=(structured_format(provider,output_schema) if constrained or not direct_wording else None),timeout=30,**sampling)
        if cancelled.is_set():return '', 'cancelled'
        try:
            if constrained:
                wording=json_object(raw)
                if not isinstance(wording,dict) or set(wording)!=set(output_schema) or not isinstance(wording['话'],str):raise ValueError('wording schema')
                if not minimal_format and (wording['参考状态'] not in state_options or wording['延续内容'] not in thread_options
                        or wording['引用进展'] not in citations):raise ValueError('forged reference')
                if not re.fullmatch(pattern,wording['话']):raise ValueError('wording pattern')
                data={'引用进展':'' if minimal_format else wording['引用进展'],free_key:wording['话'].strip()}
            else:
                data=({'引用进展':'',free_key:raw.strip()} if direct_wording and isinstance(raw,str) else json_object(raw))
            valid=isinstance(data,dict) and set(data)==set(schema) and all(isinstance(v,str) for v in data.values())
            if not valid:error='invalid_output';continue
            record=data['引用进展'].strip()
            view=data.get('现在看法','').strip();intent=data.get('未做打算','').strip()
            if source_only and (view or intent):error='invalid_output';continue
            if user_turn and not later_question and not (view or intent):error='invalid_output';continue
            if record not in schema['引用进展']['enum']:error='ungrounded_expression';continue
            if (share or report_question) and not record:error='ungrounded_expression';continue
            parts=[v for v in (record,view,intent) if v]
            if not 1<=len(parts)<=2 or max(len(view),len(intent))>76:error='invalid_output';continue
            stage='local_fact'
            error=expression_part_issue(view,'view',facts,query=query if user_turn else '') or expression_part_issue(intent,'intent',facts,query=query if user_turn else '')
            if error:continue
            stage='local_quality'
            text=''.join(v if v.endswith(('。','！','？','!','?')) else v+'。' for v in parts)
            if user_turn and query and text.startswith(query.strip()):
                error='repeated_expression'
                continue
            independent=''
            if user_turn and query:
                from core.dialogue_context import disagreement_subject_issue,task_completion_issue
                independent=task_completion_issue(text,query,facts) or disagreement_subject_issue(text,query,facts)
            if len(text)>140:error='invalid_output';continue
            error=expression_issue(text,previous) or opening_issue(text,previous) or self_echo_issue(text) or everyday_issue(text,query)
            if not error and user_turn and reason_question:
                from core.expression_quality import clause_reprise
                if clause_reprise(text,previous,reasons_only=True):error='repeated_expression'
            if not error and share:error=progress_issue(text,facts)
            if not error and next_question and not finished_without_plan:
                from core.dialogue_context import terms
                generic={'我想','想试','试试','想把','想先','想要','因为','觉得','需要','可以','打算','准备','下次','一步','接下','这样','一点','一下','自己','东西','继续','完成','整理','收拾','处理','时候','所以','的话','如果','再把','先把'}
                # Validated current thoughts locate a topic, never prove a
                # tool, location or completed action. All factual guards above
                # and independent review below still apply unchanged.
                source=' '.join(str(facts.get(k,'')) for k in ('title','progress','next_step'))+' '+dialogue_anchor+' '+writing_facts.get('现在的想法（不作为发生记录）','')
                # Closed synonyms locate the SAME saved rest intention. This
                # is only a topic check: object/state guards and both model
                # reviewers still independently reject invented premises.
                rest=r'休息|放松|歇(?:会儿?|一会儿?)|躺(?:平|会儿?|一会儿?)|发呆|什么都不做|不做事'
                saved_rest=writing_facts.get('现在的想法（不作为发生记录）','')
                same_rest=finished_without_plan and re.search(rest,saved_rest) and re.search(rest,intent or view)
                if not ((terms(intent or view)&terms(source))-generic) and not same_rest:error='off_topic_expression'
            if not error and check:
                stage='reply_review'
                error=check(text)
            # A true citation is not evidence that the NEW reply answers the
            # question. A copied fact cannot serve as its ALLOW evidence.
            if not error and check and user_turn and record:error=check(intent or view)
            # ALLOW does not cancel a failed task or subject check. A negative
            # or uncertain review is already in error and is left as returned.
            if not error and independent:
                stage='local_quality'
                error=independent
            if error:continue
            # Exact selected record is verified by construction; only newly
            # worded thoughts/intentions need generative fact-premise review.
            stage='life_review'
            for value in (view,intent):
                if value and not cited_report(value,facts,query=query if user_turn else '') and not review(provider,value,facts,cancelled,query=query if user_turn else '',
                                        dialogue_anchor=dialogue_anchor if user_turn else '',proposal=True):
                    error='ungrounded_expression';break
            if cancelled.is_set():return '', 'cancelled'
            if not error:return text,''
        except (ValueError,TypeError,KeyError):
            stage='output'
            error='invalid_output'
    if user_turn:
        logger.info('life_reply attempt=4 stage=%s reason=%s',stage,error)
    return '',error
