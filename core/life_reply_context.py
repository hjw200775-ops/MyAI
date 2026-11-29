"""Read-only views of saved life state for the writer, never truth authority."""
import re


def asks_current_preference(query):
    """A direct question about the character's current tastes."""
    return bool(re.search(r'(?:^|[，。；！？?])\s*你(?:自己)?(?:是)?(?:很|挺|比较|也|更)?'
                          r'(?:喜欢|爱)[^，。；！？?]{1,24}(?:吗|么)[？?。]?$', query.strip()))


def reply_task(facts,query,anchor=''):
    """One conversational task for writer and reviewer; no world mutation.

    Asking how to relax is still a question about an intention, not evidence
    that a new physical step is required. No rule here certifies any fact.
    """
    finished=facts.get('status')=='completed' and not facts.get('next_step')
    disagree=any(w in query for w in ('不同意','不一定同意','不赞同','不这么觉得'))
    vague=disagree and not any(w in query for w in ('因为','我觉得','我更喜欢','我更想','应该','更好'))
    reason=any(w in query for w in ('为什么','理由'))
    choice=(any(w in query for w in ('按什么','什么顺序','更想按'))
            or bool(re.search(r'怎么(?:摆|放(?!松))',query))
            or ('书' in facts.get('title','') and '放松' not in query
                and any(w in query for w in ('更喜欢','更想怎么'))))
    plan=any(w in query for w in ('接下来','下一步','想尝试','准备','打算','想怎么','怎么放松'))
    kind='disagreement' if vague else 'reason' if reason else 'preference' if asks_current_preference(query) else 'plan' if plan else 'continue'
    common=('回应当前这句话，不要求每句话增加新的事实。正常承接可以保留同一想法；'
            '只把旧选择或旧理由换词再播、没有回答本次问点，仍是重复。'
            '愿望和未来计划不证明动作已执行或道具已存在；不编过去经历、身体感受或现有物品。')
    from core.short_reading import invitation
    if facts.get('status')=='active' and facts.get('title','').startswith('阅读《') and invitation(query):
        return dict(kind='plan',choice=False,finished_without_plan=False,reading_invite=True,guidance=(
            '对方刚邀请你读一小段，目前才翻开。只用一句自然的口语回应接下来的阅读打算。'
            '说清会先读哪一段就够了；此时还没有读后感，不讨论任何书中细节或故事情节。'))
    if vague:
        aim=('对方尚未说明具体不同点，可以保留自己的想法并问清不同点，也可以坦率说明没有更多理由。'
             '不要替对方编立场。只把上一句原话再说一遍不算回应。问的是对方哪里不同意，不要改问另一件要做的事。')
    elif reason:
        aim=('解释当前意愿或取舍，也可以坦率说明只是想这样、没有特别或更多理由。'
             '不强迫创造新的理由或经历；不能把原选择换个说法冒充解释，也不能把旧理由假装成新理由。')
    elif kind=='preference':
        aim=('回答此刻的兴趣；整理某处不表示喜欢在那里做某事。可以说明自己的当前兴趣，'
             '也可以坦率说还不确定。不引用整理进展，不编过往经历。')
    elif plan and finished:
        aim=('原活动已完成且没有待办。休息、犹豫、暂时没有下一件事都是完整回答。'
             '用户问怎样放松也不要求列操作步骤，不重新安排收拾、找物品或使用新道具。')
    elif plan:
        aim=('接着尚未完成的活动回应打算，可以说明还缺什么、犹豫或想先等一等。'
             '若提出具体做法，必须保留未满足的前提；找工具的计划不证明已拿到工具，'
             '也不证明已经找过、还没开始或还没找到。可见信息不够时说还不确定。'
             '记录明确写了尚未找到，才可以照实说还没找到，不必说成找过一次失败。')
    else:
        aim=('承接用户刚说的态度、问题或意见，可以简短回应或澄清。'
             '不重新开场，不自动找新任务，不重播整段旧话，不替对方编计划或行踪。')
        if re.search(r'随便聊|聊两句|聊聊',query) and facts.get('progress'):
            aim+='对方是在邀请接着聊。可以在不编造经历、物品或已经发生的事的前提下，提出一个具体看法或一个具体话题。只答应聊天、只问想聊什么、或只用休息代替聊天，都还没完成这次邀请。'
        if re.search(r'找到|找没|有没有',query) and re.search(r'找|寻找',str(facts.get('next_step',''))):
            aim+='询问寻找时，看得见的信息不够就说还不确定。不能说已经找到，也不要把计划说成找过、还没开始或还没找到。记录里明确有尚未找到，才可以照实说。不要把用户的问句原样再说一遍。'
    return {'kind':kind,'choice':choice,'finished_without_plan':finished,'guidance':common+aim}


def tool_atom(obj):
    # Preserve the object boundary: finding a notebook is not finding a pen,
    # and finding a tissue box says nothing about its contents.
    return {'笔':r'笔(?!记本|筒|迹|画)','纸巾':r'纸巾(?!盒)'}.get(obj,re.escape(obj))


SEARCH_OBJECTS=r'抹布|纸巾(?!盒)|笔(?!记本|筒|迹|画)|剪刀|胶带|钥匙'


def search_target(clause,facts,query=''):
    """Resolve a reply's object; the query supplies a referent, never a fact."""
    def named(value):
        return list(dict.fromkeys(re.findall(SEARCH_OBJECTS,str(value))))
    names=named(clause)
    if names:return names[0] if len(names)==1 else ''
    for part in reversed(re.split(r'[，。；！？\n]',query)):
        if re.search(r'找到了?(?:吗|没|没有)|找没找到|找到没有|有没有找到|是否找到',part):
            names=named(part)
            if names:return names[0] if len(names)==1 else ''
    names=list(dict.fromkeys(re.findall(rf'(?:找|寻找)(?:一?[把块个支张])?({SEARCH_OBJECTS})',str(facts.get('next_step','')))))
    if names:return names[0] if len(names)==1 else ''
    names=named(' '.join(str(facts.get(k,'')) for k in ('progress','step_taken')))
    return names[0] if len(names)==1 else ''


def private_thought_notes(facts):
    """Keep exact present mental/intent clauses, never use thoughts as scenes."""
    from core.grounded_dialogue import experience_assertion
    parts=[]
    for part in re.split(r'[，。；！？\n]',str(facts.get('thought',''))):
        part=part.strip()
        if not part or experience_assertion(part) or re.search(r'已|了|曾经|以前|上次|昨天|归位|放着|摆着|还在',part):continue
        if re.match(r'^(?:(?:今天|现在)?(?:有点|有些)(?:想|不想|累|困|烦|开心|犹豫)|(?:其实|突然|倒是|还是|只是)?想|我(?:更|有点|只是|就是)?(?:想|不想|喜欢|在意|担心|怕|打算|准备|希望|累|困)|不想|担心|怕|打算|准备|希望|需先|需要|得先|心里|心情|感觉|看着|继续(?:找|拿|收|擦|排|写|画|看|试|折|放))',part):
            parts.append(part)
    return '，'.join(parts)


def writer_notes(facts):
    result={
        '活动':facts.get('title',''),
        '活动状态':facts.get('status',''),
        '保存的当前状况':facts.get('progress',''),
        '这次尝试的动作':facts.get('step_taken',''),
        '尝试结果类型':facts.get('outcome',''),
        '前一项虚拟活动的实际结果':facts.get('previous_result',''),
        '自己的动机':facts.get('purpose',''),
        '现在的想法（不作为发生记录）':private_thought_notes(facts),
        '尚未执行的打算':facts.get('next_step',''),
        '活动的收尾目标（不表示已经达成）':facts.get('done_when',''),
        '已有偏好':facts.get('preferences',[]),
    }
    # Only quote exact record spans. No model summary or inferred completion:
    # one mixed result can contain both finished work and an unmet condition.
    clauses=[s.strip() for s in re.split(r'[，。；！？\n]',facts['progress']) if s.strip()]
    pending=[s for s in clauses if re.search(r'还没|尚未|未能|没有|没能|没擦|没收|没找|没放|没写|没画|没做|没完成',s)]
    affirmed=[s for s in clauses if not re.search(r'不|未|没',s) and re.search(r'已经|已|完成|归位|整理好|摆好|收好',s)]
    if affirmed:result['记录中明确的肯定结果']=affirmed
    if pending:result['记录中仍未满足的条件']=pending
    return {k:v for k,v in result.items() if v}


def completed_step_issue(text,facts):
    """Reject scheduling a literally completed action again without new use.

    This is a narrow state floor, not a semantic verifier or inferred summary.
    Explicitly taking/using/rearranging the object can make returning it valid.
    """
    # The title alone is not the completed scope. A finished activity with no
    # remaining condition can be scheduled again only as the same whole task.
    # An explicit unfinished item stays open even when the title is similar.
    progress=str(facts.get('progress',''))
    fully_done=(facts.get('status')=='completed' and not facts.get('next_step')
                and not re.search(r'还没|尚未|未能|没有|没能|没擦|没收|没找|没放|没写|没画|没做|没完成',progress))
    if fully_done:
        activity=re.fullmatch(r'(?:整理|清理|收拾|打扫)(桌面|书桌|书架|房间|地板)',facts.get('title',''))
        if activity:
            subject=activity[1]
            for step in re.split(r'[，。；！？\n]',text):
                action=re.search(r'整理|清理|收拾|打扫',step)
                prefix=step[:action.start()] if action else ''
                denied=bool(re.search(r'(?:不想|不愿|不打算|不用|不必|不要|不再|无需|别).{0,8}$',prefix))
                scheduled=bool(action and (not prefix or re.search(r'把|先|再|准备|打算|想|要|会',prefix)))
                if subject in step and scheduled and not denied and not re.search(r'重新|再来一遍|再做一遍',step):
                    return 'repeated_completed_activity'
    placement=r'(?:(?:放入|放进|扔进|归入|收进|塞进)(?:对应)?(?:位置|文件夹)|(?:放|扔|收|拖|塞)进去)'
    action=r'(?:归位|归档|收好|摆好|'+placement+r')'
    for clause in re.split(r'[，。；！？\n]',facts['progress']):
        # Only positive, explicitly recorded completion; a goal or a failed
        # attempt supplies no completed action. Preserve 新/旧 subject identity.
        if re.search(r'不|没|未',clause):continue
        match=re.search(r'(.+?)(?:已经|已)('+action+r')',clause)
        before=re.search(r'(?:已经|已)把(.+?)('+action+r')',clause)
        if before:subject_text,done=before.groups()
        elif match:subject_text,done=match.groups()
        else:continue
        subjects=[re.sub(r'^(?:(?:但|而且)(?:桌面)?|桌面|书桌上|书桌|台面|书架上)*','',s.strip())
                  for s in re.split(r'和|及|、',subject_text)]
        for subject in subjects:
            if not subject or subject in ('东西','物品','它','它们','我','你'):continue
            steps=re.split(r'[，。；！？\n]',text)
            for index,step in enumerate(steps):
                if recorded_result_report(step,facts):continue
                predicate=(placement if re.fullmatch(placement,done) else
                           r'(?:归位|收好|摆好|整理|收拾|找回|找齐|找出来)' if done in ('归位','收好','摆好') else re.escape(done))
                direct=subject in step
                # Resolve only a singular local pronoun whose preceding clause
                # names this exact subject; never merge old/new file identities.
                local_pronoun=(index>0 and subject in steps[index-1]
                    and bool(re.search(r'把它(?!们)',step))
                    and not re.search(r'和|、|另一|其他',steps[index-1]))
                if not (direct or local_pronoun) or not re.search(predicate,step):continue
                if re.search(r'(?:检查|确认|核对|看看).{0,8}(?:是否|是不是|有没有|对不对)',step):continue
                # A new rearrangement must concern this very object/action.
                # An unrelated "重新" elsewhere cannot waive completion.
                if re.search(r'(?:重新|再摆|再排).{0,6}(?:把)?'+re.escape(subject),step):continue
                if re.search(re.escape(subject)+r'.{0,4}(?:重新|移动|挪|取出|拿出|移开)',step):continue
                if re.search(r'(?:用|拿|取)'+re.escape(subject)+r'.{0,8}(?:擦|写|看|读|画|试)',text):continue
                return 'repeated_completed_step'
    return ''


CONTAINERS=r'(?:纸巾盒|笔筒|收纳盒|抽屉|工具箱|口袋|纸箱|柜子|鼠标|键盘|手机|椅子|椅背|椅脚|靠背|扶手|凳子|杯子|水杯|热茶|咖啡|牛奶|饮料|饼干|蛋糕|热水|沙发|毯子|枕头|台灯|耳机|剪刀|胶带|钥匙|文件夹|文件(?!夹)|文档|图标|抹布|纸巾(?!盒)|笔(?!记本|筒|迹|画))'


def foreign_object(text,facts):
    """A container or tool named in the clause but not in the saved record."""
    recorded=' '.join(str(facts.get(k,'')) for k in ('title','place','purpose','progress','thought','next_step','step_taken','done_when'))
    known=set(re.findall(CONTAINERS,recorded))
    for match in re.finditer(CONTAINERS,text):
        if match.group(0) not in known:
            return match.group(0)
    return ''


def tool_reference_issue(text,facts):
    """Access to an existing container requires that whole saved object.

    纸巾 does not establish 纸巾盒. Searching for, making or buying a future
    container is a proposal; opening or reaching into one presupposes it.
    A plan in next_step is deliberately not evidence of possession.
    """
    recorded=' '.join(str(facts.get(k,'')) for k in ('progress','step_taken','place'))
    containers=CONTAINERS
    known=set(re.findall(containers,recorded))
    pending=str(facts.get('next_step',''))
    for clause in re.split(r'[，。；！？\n]',text):
        for match in re.finditer(containers,clause):
            obj=match.group(0)
            if obj in known:continue
            prefix=clause[:match.start()]
            # Explicit existence exploration is not access to a known object.
            if re.search(r'(?:找|买|做|折|准备)(?:个|一个|只|一只|把|一把|张|一张|块|一块)?$',prefix):continue
            if re.search(r'(?:看看|检查|找找).{0,6}(?:有没有|能不能找到)$',prefix):continue
            # A named pending search is checked separately for a future
            # prerequisite. It does not establish present possession.
            if obj in ('抹布','纸巾','笔','剪刀','胶带','钥匙') and re.search(r'(?:找|寻找)(?:一?[把块个支张])?'+tool_atom(obj),pending):continue
            if re.search(r'(?:伸进|伸入|从|打开|拉开|塞进|放进|扔进|翻|在|把|按住|拿|用|刷|试试|喝|吃|盖|靠).{0,8}$',prefix):
                return 'unrecorded_tool_reference'
    if '床' not in recorded and re.search(r'起床|下床|躺回床|床上',text):
        return 'unrecorded_posture_premise'
    return ''


def unmet_tool_issue(text,facts):
    """A pending search cannot silently become possession in a later reply."""
    pending=str(facts.get('next_step',''))
    progress=str(facts.get('progress',''))
    for obj in re.findall(r'(?:找|寻找)(?:一?[把块个支张])?(抹布|纸巾(?!盒)|笔(?!记本|筒|迹|画)|剪刀|胶带|钥匙)',pending):
        found=any(re.search(r'(?:找到|拿到|取到|有|拿起|摆好|收好).{0,8}'+tool_atom(obj),clause) and not re.search(r'没|未',clause)
                  for clause in re.split(r'[，。；！？\n]',progress))
        if found:continue
        # Searching or an explicit future prerequisite must precede using it.
        atom=tool_atom(obj)
        for use in re.finditer(r'(?:拿|用|取)(?:一?[把块个支张])?'+atom,text):
            prefix=text[:use.start()]
            if re.search(r'(?:先找|找(?:到|来)|等(?:拿到|取到|找到))'+atom,prefix):continue
            return 'unmet_tool_prerequisite'
        # 去拿 without naming the tool still needs that tool to be obtainable.
        # 还没找 does not license it; an earlier 先找/找到再 does.
        for clause in re.split(r'[，。；！？\n]',text):
            if not re.search(r'去拿|拿来|拿起',clause):continue
            if re.search(atom,clause):continue
            if re.findall(CONTAINERS,clause):continue
            prior=text[:text.find(clause)]
            if re.search(r'(?:先找|找(?:到|来)|等(?:拿到|取到|找到))'+atom,prior):continue
            return 'unmet_tool_prerequisite'
    return ''


def recorded_result_report(clause,facts,*,query=''):
    """A clause that only restates one positively saved completion.

    A search plan is not a result. Extra time, place, color or another action
    keeps the ordinary checks.
    """
    if recorded_find_report(clause,facts,query=query):return True
    clause=clause.strip()
    recorded=' '.join(str(facts.get(k,'')) for k in ('progress','step_taken'))
    for part in re.split(r'[，。；！？\n]',recorded):
        if re.search(r'不|没|未',part):continue
        found=re.search(r'(.+?)(?:已经|已)(归位|收好|摆好|整理好)',part)
        if not found:continue
        subject=re.sub(r'^(?:把|将)+','',found.group(1)).strip()
        action=found.group(2)
        if len(subject)<2 or subject in ('东西','物品','它','它们','我','你'):continue
        if re.fullmatch(rf'(?:我)?(?:已经|已)?(?:把|将)?{re.escape(subject)}(?:已经|已)?{re.escape(action)}了?',clause):
            return True
    return False


def object_missing(recorded,obj):
    """The negative state has to name this object, not some other one.

    A bare 还没找到 inside the record refers to an object only when that
    record names exactly one object. Another object's miss does not transfer.
    """
    atom=tool_atom(obj)
    negative=r'(?:还没|尚未|没)找到'
    if re.search(rf'{negative}(?:了)?(?:一?[把块个])?{atom}|{atom}{negative}|找不到(?:一?[把块个])?{atom}',recorded):
        return True
    names=set(re.findall(r'抹布|纸巾(?!盒)|笔(?!记本|筒|迹|画)|剪刀|胶带|钥匙',recorded))
    bare=any(re.fullmatch(r'(?:还没|尚未|没)找到|找不到',part.strip()) for part in re.split(r'[，。；！？\n]',recorded))
    return bool(bare and names=={obj})


def object_found(recorded,obj):
    """A positive find of this object. A negative state of the same object wins."""
    if object_missing(recorded,obj):return False
    atom=tool_atom(obj)
    return bool(re.search(rf'(?<![没未不])(?:已经|已)?找到(?:了)?(?:一?[把块个])?{atom}|{atom}(?:已经|已)找到',recorded))


def recorded_find_report(clause,facts,*,query=''):
    """A clause that only restates a positive find already saved.

    The object has to be the one named as found in progress or step_taken.
    This is not a sentence list: extra time, place, color or another action
    keeps the clause under the ordinary past and scope checks.
    """
    recorded=' '.join(str(facts.get(k,'')) for k in ('progress','step_taken'))
    objs=r'抹布|纸巾(?!盒)|笔(?!记本|筒|迹|画)|剪刀|胶带|钥匙'
    match=re.fullmatch(rf'(?:我)?(?:(?:已经|已)找到了?|找到了)(?:一?[把块个])?({objs})了?|({objs})(?:已经|已)找到了?',clause.strip())
    bare=re.fullmatch(r'(?:我)?(?:已经|已)找到了?',clause.strip())
    if match:
        obj=match.group(1) or match.group(2)
        return object_found(recorded,obj)
    if not bare:return False
    # Several found objects do not make an explicit question ambiguous; one
    # found object must not override a question about a different missing one.
    target=search_target(clause,facts,query)
    return bool(target and object_found(recorded,target))


def search_outcome_issue(text,facts,*,query=''):
    """A saved plan to look is not evidence the search was done or failed.

    No search plan by itself proves a negative result, a start, or a miss.
    还没找到 needs a visible not-found state. It does not need a failed
    attempt. 还没开始, 找过, 找不到 and 已经找到 each need their own visible
    wording. A conditional such as 没找到再等 reports neither. One leading
    我想 does not license a later clause.
    """
    recorded=' '.join(str(facts.get(k,'')) for k in ('progress','step_taken'))
    for clause in re.split(r'[，。；！？\n]',text):
        if re.match(r'^(?:要是|如果|若|假如|万一|一旦)',clause.strip()):continue
        if re.search(r'不知道|不确定|尚未确认|还没确认|找没找|有没有找到|是否找到|找到没有',clause):continue
        not_started=bool(re.search(r'(?:还没|尚未|没有|没)开始找|(?:还没|尚未)找(?!到)',clause))
        attempted=bool(re.search(r'找过|找不到|已经找|找了(?!再|就|后|之后)',clause))
        not_yet_found=bool(re.search(r'(?:还没|尚未|没)找到',clause)) and not attempted
        succeeded=bool(re.search(r'(?:已经|已)找到|(?<!没)找到了(?!再|后|就|之后)',clause))
        if not any((not_started,attempted,not_yet_found,succeeded)):continue
        future=bool(re.search(r'(?:等|一旦|要是|如果)[^，。；]{0,12}找到|找到了?(?:再|后|之后|就)',clause))
        planned=bool(re.search(r'(?:先找|想找|想先找|打算找|准备找|会找|继续找|去找|得(?:再|先)?找)',clause))
        if not_yet_found and re.search(r'(?:再|就|的话|后)',clause):continue
        if (future or planned) and not attempted and not succeeded:continue
        obj=search_target(clause,facts,query)
        if not obj:return 'unrecorded_search_outcome'
        atom=tool_atom(obj)
        names=set(re.findall(SEARCH_OBJECTS,recorded))
        scoped=' '.join(part for part in re.split(r'[，。；！？\n]',recorded)
                        if re.search(atom,part) or (names=={obj} and not re.search(SEARCH_OBJECTS,part)))
        if not_started:
            if not re.search(r'(?:还没|尚未|没有|没)开始找|(?:还没|尚未)找(?!到)',scoped):
                return 'unrecorded_search_outcome'
        elif not_yet_found:
            if not object_missing(recorded,obj):return 'unrecorded_search_outcome'
        elif succeeded:
            if not object_found(recorded,obj):return 'unrecorded_search_outcome'
        elif attempted and not re.search(r'找过|找不到|已经找|找了',scoped):
            return 'unrecorded_search_outcome'
    return ''
