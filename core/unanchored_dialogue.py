"""Observable defects when casual chat has no selected life evidence.

No stored state, sentence trimming, fabricated reply or model verdict override.
The caller excludes requested creative writing, rich tasks and vision.
"""
import re


def completed_user_work(user_records):
    latest=str(user_records[-1]) if user_records else ''
    return any(not re.search(r'没|未|还不',part) and re.search(r'(?:整理|收拾|清理).{0,12}(?:完了|好了|干净了)',part)
               for part in re.split(r'[，。；！？\n]',latest))


def activity_result_claim(clause):
    """Observable self/elliptical execution cues, not a topic or user plan."""
    if re.match(r'^(?:你|您|如果|要是|假如|万一)',clause):
        return False
    if re.search(r'^(?:我)?(?:还没|没有|尚未|未曾|不曾)',clause):
        return False
    return bool(re.search(
        r'^(?:我(?:也|还)?(?:刚才|刚刚|刚)?|刚才|刚刚|刚|顺手)?'
        r'(?:试了(?:下|一下)?|尝试了|对折了|折了|搁到.+了|放到.+了)|'
        r'^(?:我(?:也|还)?)?(?:刚才|刚刚|刚)(?:还)?在(?:整理|收拾|研究|做|写|画|折|看|听)|'
        r'^(?:我(?:也|还)?)?(?:刚才|刚刚|刚)(?:还)?正(?:在)?(?:帮|替).{1,24}(?:修|搬|收拾|整理)|'
        r'(?:结果[:：]?|(?:另一个)?任务|目标)(?:已经|已)?完成',clause))


def uncertain_recent_action(clause):
    """Only a complete admission of uncertainty, never a following claim."""
    return bool(re.fullmatch(r'(?:我)?(?:还|现在|目前)?(?:没法|无法|不能|不太能)'
                            r'(?:确认|确定|说清|说)(?:自己|我)?(?:刚才|刚刚)(?:在)?'
                            r'(?:做了什么|做什么|做过什么)',clause))


def own_experience_issue(text, *, no_life_records=False):
    """Catch observed first-person and elliptical activity claims."""
    for clause in re.split(r'[，。；！？,;!?\n]', text):
        clause = clause.strip()
        if re.match(r'^(?:如果|要是|假如|万一|等|我想|我打算|我希望|我准备|想|打算|希望|准备)', clause):
            continue
        if re.search(r'没(?:有)?|未曾|不曾|不记得', clause):
            continue
        if activity_result_claim(clause):
            return 'unrecorded_own_history'
        if re.match(r'^(?:我(?:也|还)?)?(?:刚才|刚刚|方才|刚|昨天|昨晚|今天)(?:我)?'
                    r'听(?:了|过|到|完|着|那首|这首|一首|的|[《「“])', clause):
            return 'unrecorded_own_history'
        if re.search(r'我(?:也|还)?(?:上次|以前|昨天|之前|最近)(?:自己)?(?:烤|做|煮|炖|翻|看|读|整理)', clause):
            return 'unrecorded_own_history'
        if re.match(r'^(?:上次|以前|昨天|之前)自己(?:烤|做|煮|炖|翻|看|读|整理)', clause):
            return 'unrecorded_own_history'
        # A dated first-person or subjectless report can be volunteered even
        # in an ordinary greeting; it does not require a question about life.
        if re.match(r'^(?:(?:我|我这边)(?:也|还)?\s*|(?:就是|只是)\s*)?'
                    r'(?:今早|今天|今儿|昨晚|昨天|上午|下午|今晚)'
                    r'(?:上午|下午|晚上)?(?:一直|还|刚好)?(?:正在|在|忙着)'
                    r'(?:整理|收拾|研究|炖|煮|烤|试做|写|摆弄)',clause):
            return 'unrecorded_own_history'
        if no_life_records and re.search(
                r'(?:偶尔|经常|平时|就是|最近|刚才|刚刚|我在).{0,5}(?:翻翻|翻看|翻过|看过|查看|整理|烤过|做过)', clause):
            return 'unrecorded_own_history'
    return ''


def recent_action_issue(text, facts):
    """A direct life-status answer cannot borrow completion from a plan."""
    from core.proactive_policy import life_claim_issue
    from core.life_reply_context import recorded_result_report
    problem = life_claim_issue(text, facts)
    if problem:
        return problem
    facts = facts or {}
    split = r'[，。；！？,;.!?\n]'
    recorded = {part.strip() for part in re.split(split, facts.get('progress',''))}
    for clause in re.split(split, text):
        clause = clause.strip()
        if clause in recorded or recorded_result_report(clause, facts):
            continue
        # Subjectless completion is still a claim, even without “我刚才”.
        if (re.search(r'(?:已经|都已|已)(?:归位|收好|摆好|整理好|清理好|做好|做完|完成)|'
                      r'(?:归位|收好|摆好|整理完|清理完|做完|完成)了$',clause)
                and not re.search(r'^(?:还没|没有|尚未|我(?:还没|没有|尚未)|如果|要是|假如)',clause)):
            return 'unrecorded_own_history'
    return ''


def issue(text,user_records=(),*,no_life_records=False):
    if completed_user_work(user_records) and re.search(r'你(?:打算|准备|想)(?:要)?怎么(?:整理|分类|收拾|清理)',text):
        return 'rescheduling_finished_user_work'
    if re.match(r'^\s*[（(][^（）()]{1,100}[）)]',text):return 'stage_direction'
    if re.search(r'[（(](?:轻笑|微笑|低头|抬头|放下|拿起|歪头|轻叹|挑眉|手指|指尖)[^（）()]{0,65}[）)]',text):
        return 'stage_direction'
    known='\n'.join(str(s) for s in user_records)
    for clause in re.split(r'[，。；！？\n]',text):
        clause=clause.strip(' “"')
        if not clause or re.match(r'^(?:如果|要是|假如|万一|等)',clause):continue
        # A question asks for information; it is not a claim the user did it.
        if re.search(r'有没有|是不是|是否|了吗|过吗|吗$',clause):continue
        positive=not re.search(r'没(?:有)?|未(?:曾)?|不曾|不记得',clause)
        if positive and re.search(r'(?:别|不要)像我(?:第一次|以前|上次)',clause):return 'unrecorded_own_history'
        if positive and re.search(r'我(?:有时(?:候)?|偶尔|平时|经常|常常|总是)(?:都|也|会|在){0,2}(?:用|做|吃|玩|读|画|整理|摆弄|研究|尝试|搭配|折腾)',clause):
            return 'unrecorded_own_history'
        if no_life_records and positive and re.match(r'^(?:我)?最近(?:正在|在|正|忙着)(?:瞎|随便)?(?:做|试|尝试|折腾|搭配|研究|整理|炖|煮|画|读|写|摆弄|折)',clause):
            return 'unrecorded_own_history'
        if no_life_records and positive and re.match(r'^(?:我)?(?:正)?在(?:整理|收拾|炖|煮|烤|做|研究|试|折腾|搭配|画|读|写|摆弄|折)',clause):
            return 'unrecorded_own_history'
        if no_life_records and positive and re.match(r'^(?:有时候|偶尔|平时|经常|或者).{0,12}(?:整理|收拾|烤|做)(?:了|过|一下|着)',clause):
            return 'unrecorded_own_history'
        if no_life_records and positive and re.search(r'我(?:也|还)?(?:曾经?|已经)?(?:炖|煮|烤|做|整理|收拾)(?:过|了|好)', clause):
            return 'unrecorded_own_history'
        own=re.search(r'我(?:也|还|曾经|以前)?(?:刚|今天|昨天|昨晚|上周|上次|之前|以前|曾经|买|看|听|读|写|做|去|整理|删除)',clause)
        if positive and own and re.search(r'了|过|昨天|昨晚|上周|上次|之前|以前|曾经|刚',clause):
            return 'unrecorded_own_history'
        dated=re.search(r'昨天|昨晚|前天|上周|上次|之前|以前|曾经|今天.{0,30}(?:顺手|删了|完成了|整理了)',clause)
        if positive and dated:
            # Only a literal user span may be recalled here. Own-world facts
            # require the separate selected-life route, never user experiences.
            span=clause[dated.start():].rstrip('”"')
            if len(span)>=4 and span not in known:return 'unrecorded_history'
    return ''
