"""Compositional wording constraints; no stored facts, model calls or replies.

These constrain a fresh local-model attempt, not render a fallback sentence.
Object phrases are literal saved records; methods are actual dialogue choices.
"""
import re

AXIS=r'(?:作者(?:名字|姓名)?(?:拼音)?|书名(?:拼音)?|出版年份|年份|年代|封面颜色(?:深浅)?|颜色深浅|大小|常用程度|主题|类型)'
DIRECTION=r'(?:从新到旧|从旧到新|从深到浅|从浅到深|从大到小|从小到大)?'


def last_method(history,anchor):
    actual=' '.join(str(row.get('content','')) for row in history if row.get('role')=='assistant')+' '+anchor
    methods=[m.group(1) for m in re.finditer(r'按('+AXIS+DIRECTION+r')(?:来)?(?:排|放|摆|分)',actual)
             if not re.search(r'不想|不愿|不按|比起',actual[max(0,m.start()-5):m.start()])]
    return methods[-1] if methods else ''


def wording_schema(facts,recorded,*,next_question,choice_question,reason_question,history,anchor,disagreement=False,conversational=False):
    if conversational:
        # Shape only. Conversational intent does not require a verb prefix,
        # comparison or forced clarification question. Existing independent
        # fact, state, repetition and semantic reviews still inspect the body.
        return {'话':{'type':'string','minLength':1,'maxLength':76,'pattern':r'^[^\n]{1,76}$'}}
    forbidden='了过昨刚已曾《》'+''.join(c for c in '那这红蓝绿黄黑白紫金银厚薄破缺划痕尘灰晕疼痛伤血抖' if c not in recorded)
    if (next_question and facts.get('status')=='completed' and not facts.get('next_step')
            and re.search(r'休息|放松|躺平|歇会',facts.get('thought','')) and not last_method(history,anchor)):
        # Do not introduce an unsupported duration while saying "rest a bit".
        forbidden+=''.join(c for c in '零二两三四五六七八九十百0123456789' if c not in recorded)
    character='[^'+re.escape(forbidden+'，。；！？')+r'\n'+']'
    body='(?:'+character+'|不过|通过|为了|除了|超过)'
    choices=('我想|我更想|我打算|我准备|我会|先按|先把|想' if next_question else
             '我想|我只是想|我就是想|我更想|我不想|我还没想好怎么|我还没决定要不要|我更喜欢|宁愿|我宁愿|想|不想|按|先按|比起|因为我|主要是我|我怕|我担心|省得')
    # A current intention must not decode as an invented recollection (我想起).
    # Past/fact validation still runs independently after this form constraint.
    after_want='[^'+re.escape(forbidden+'起，。；！？')+r'\n'+']'
    other=choices.replace('我想|','')
    lead='(?:我想'+after_want+body+'{0,31}|(?:'+other+'|我更在意|最在意)'+body+'{1,32})'
    continuation=('我想|我打算|我准备|再看看|再把|再用|再擦|再检查' if next_question else
                  '我想|我不想|不想|想|省得|免得|因为我想|因为我不想|我更喜欢|我更在意')
    if next_question and facts.get('status')=='completed' and not facts.get('next_step'):
        # A finished activity has no implementation checklist. Permit mental
        # uncertainty in the decoder; all factual/repetition reviews still run.
        other+='|我还没想好|我还没决定|我不想|不想'
        lead='(?:我想'+after_want+body+'{0,31}|(?:'+other+'|我更在意|最在意)'+body+'{1,32})'
        continuation+='|我不想|不想|想|先歇|先休息|先放松'
        if re.search(r'休息|放松|躺平|歇会',facts.get('thought','')) and not last_method(history,anchor):
            # Tighten the form for a saved rest wish: task imperatives such
            # as 先把/再把 must not steer decoding back into the finished chore.
            rest_action='休息|歇|放松|躺|发呆|什么都不做|不做事|不安排'
            lead='(?:(?:我想|我更想|我打算|我准备|想)(?:先|暂时)?(?:'+rest_action+')'+body+'{0,25}|(?:我还没想好|我还没决定)'+body+'{0,25})'
            continuation='我想|我不想|不想|想'
    pattern='^'+lead+'(?:，(?:'+continuation+')'+body+'{1,25})?[。]?$'
    if (reason_question and not next_question and facts.get('status')=='completed'
            and not facts.get('next_step') and re.search(r'休息|放松|躺(?:平|会|一会)|歇',anchor)):
        # A contrast expresses a new tradeoff; causal recollections and a
        # fabricated fatigue diagnosis are not required to justify resting.
        pattern='^(?:我宁愿|宁愿|比起)'+body+'{1,32}(?:，(?:我想|我不想|不想|想|也不想|也不愿)'+body+'{1,25})?[。]?$'
    if (disagreement and facts.get('status')=='completed' and not facts.get('next_step')
            and re.search(r'休息|放松|躺平|歇会',facts.get('thought',''))):
        # With no stated alternative there is no stance to rebut. Let the
        # model ask a new, focused question instead of recycling its reason.
        pattern='^(?:我还是想|我仍想|我更想)(?:先)?(?:休息|歇|放松|躺|发呆)'+body+'{0,18}，(?:我想听听|我想知道|想听听)'+body+'{1,24}[。？]?$'
    book='书' in facts.get('title','')+' '+facts['progress']
    if choice_question and book and not next_question:
        lead=r'(?:(?:我更喜欢|我想|想|宁愿|我宁愿)(?:先)?|先)?'
        # Answer the requested choice first. Free extra motives here polluted
        # later why-questions with invented autobiographical premises.
        pattern='^'+lead+'按'+AXIS+DIRECTION+r'(?:来)?(?:排|摆|放|分)[。]?$'
    return {'话':{'type':'string','minLength':1,'maxLength':76,'pattern':pattern}}
