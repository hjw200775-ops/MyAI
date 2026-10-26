"""Observable defects when casual chat has no selected life evidence.

No stored state, sentence trimming, fabricated reply or model verdict override.
The caller excludes requested creative writing, rich tasks and vision.
"""
import re


def completed_user_work(user_records):
    latest=str(user_records[-1]) if user_records else ''
    return any(not re.search(r'没|未|还不',part) and re.search(r'(?:整理|收拾|清理).{0,12}(?:完了|好了|干净了)',part)
               for part in re.split(r'[，。；！？\n]',latest))


def issue(text,user_records=()):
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
