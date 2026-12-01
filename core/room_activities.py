"""Furniture used by familiar short activities in the room."""
# Only map recognizable activity titles. An intended next step is not underway.
TARGETS = (
    (("读书", "阅读", "看书", "书架", "翻书"), "bookshelf"),
    (("抱玩偶", "抱猫玩偶", "抱着玩偶"), "cat_plush"),
    (("休息", "小憩", "午睡"), "bed"),
    (("工作", "写作", "写代码", "整理桌面", "整理书桌", "折纸", "叠纸", "纸船", "纸飞机", "手工", "作画", "画画", "绘画", "写诗"), "desk"),
    (("浇水", "浇花"), "plant"),
    (("喝茶", "品茶"), "mug"),
    (("开灯", "关灯"), "lamp_off"),
)


def furniture(title, place=""):
    targets = {item for words, item in TARGETS if any(word in title for word in words)}
    if not targets and any(word in place for word in ("书桌", "工作台", "桌边", "桌旁")):
        if any(word in title for word in ("纸", "折", "笔记", "绘", "素描", "调色", "草稿")):
            return "desk"
    return next(iter(targets)) if len(targets) == 1 else None


def short_step(title, place):
    target = furniture(title, place)
    if target in ("plant", "mug", "lamp_off"):
        return True
    return target == "desk" and any(word in title for word in
        ("整理桌面", "整理书桌", "折纸", "叠纸", "纸", "手工", "素描", "调色", "草稿", "画画"))


def intent_for_display(purpose, events):
    """Strip unverified historical modifiers from an intention, retaining its object.

    Only character execution records can establish prior acquisition. Book text,
    private notes and another speaker's actions cannot supply that provenance.
    """
    import re
    evidence = [event['progress'].partition('：“')[0] for event in events
                if event.get('kind') in ('start', 'continue', 'complete')
                and event.get('step_taken') != '写下活动打算'
                and not event['progress'].startswith('在活动笔记里')]
    modifier = re.compile(r'(?:刚刚?|新近|新|之前|上次|先前|已经|曾经)?'
                          r'(?:买(?:来|回|到)?|购买|领(?:到|来)|获(?:得|赠)|收到|取回|捡到|借来|拿到)(?:了|过)?的')
    def grounded(match):
        # Check the object as well as the acquisition; a different purchase is
        # not evidence for this one. A later question/conditional is not proof.
        prefix=purpose[:match.start()]
        if re.search(r'(?:你|用户|朋友|对方|想|要|准备|打算)(?:刚刚?|新近|新|之前|已经)?$',prefix):
            return match.group()
        obj = re.split(r'[，。；、！？\s]|装饰|整理|折成|做成|用来|放在|来做', purpose[match.end():], 1)[0]
        if not obj:
            return match.group()
        verb = re.sub(r'^(?:刚刚?|新近|新|之前|上次|先前|已经|曾经)', '',match.group()[:-1])
        for line in evidence:
            for clause in re.split(r'[，。；！？]',line):
                if re.search(r'想|如果|打算|准备|没有|没能|用户|朋友|对方|你',clause):
                    continue
                if re.search(re.escape(verb)+r'(?:了|过)?(?:一[个本盒包张卷]|几张)?'+re.escape(obj),clause):
                    return match.group()
        return ''
    return modifier.sub(grounded, purpose)


def sourced_motive(purpose,events):
    """Project the usable intent without certifying a past act by repetition."""
    import re
    from core.grounded_dialogue import missing_action_source
    intent=intent_for_display(purpose,events)
    steps='。'.join(e['progress'].partition('：“')[0] for e in events
                  if e.get('kind') in ('start','continue','complete') and e.get('step_taken')!='写下活动打算'
                  and not e['progress'].startswith('在活动笔记里'))
    if not missing_action_source(intent,{'progress':steps,'purpose_sources':[steps]}):
        return intent
    return '，'.join(part for part in re.split(r'[，。；]',intent) if part and
                    not missing_action_source(part,{'progress':steps,'purpose_sources':[steps]}))


def activity_place(title, proposed):
    # The room follows this same furniture ID. Record its location at activation
    # so dialogue and motion cannot pick different destinations for one event.
    places={'bookshelf':'书架旁','desk':'书桌旁','bed':'床边','plant':'盆栽旁',
            'cat_plush':'玩偶旁','mug':'茶杯旁','lamp_off':'床边小灯旁'}
    return places.get(furniture(title,proposed),proposed)


def registered_note_step(snapshot, activity):
    """Resume the two actions of a validated note after its first short wake."""
    if not activity or activity.get('stage')!=1 or activity.get('phase')!='active':
        return None
    last=next((e for e in reversed(snapshot.get('events',())) if e.get('activity_id')==activity['id']),None)
    if not last or last.get('kind')!='start' or last.get('step_taken')!='写下活动打算':
        return None
    first=activity.get('next_step','')
    following=last.get('following_proposal','')
    if not following or len(following)>100:
        return None
    return dict(action='continue',activity_id=activity['id'],title=activity['title'],
                topic=activity['topic'],place=activity['place'],purpose=activity['purpose'],
                step_taken=first,progress=first+'。',next_step=following,done_when=activity['done_when'],
                thought=activity['purpose'],question='',share=False,interest=None,next_minutes=15)


def executed_event(plan, previous, *, notebook=False):
    """Describe the room transition, using the saved step for existing tasks."""
    action=plan['action']
    if action=='start':
        # Activation registers this location as the active room destination.
        if not notebook and furniture(plan['title'],plan['place']):
            step='转到'+activity_place(plan['title'],plan['place'])
            return {**plan,'step_taken':step,'progress':step+'，开始'+plan['title']+'。'}
        # No furniture executor for this choice. Opening a work entry is real;
        # its proposed physical effects are not. Keep the first intention
        # separately from the record of opening the entry.
        return {**plan,'progress':'打开了活动笔记，登记了接下来想写的内容。',
                'step_taken':'写下活动打算','next_step':plan['step_taken'],'done_when':'把两条提议记入活动笔记'}
    if notebook and action in ('continue','complete'):
        return {**plan,'step_taken':'在笔记里写下一条提议',
                'progress':'写下了最后一条提议，完成了这份活动笔记。' if action=='complete' else '在活动笔记里写下了一条提议。'}
    if action in ('continue','complete') and previous is not None:
        step=plan['step_taken']
        # transition_issue has already checked the action against the stored
        # next step. Additional consequences in the proposed prose are unproved.
        return {**plan,'progress':step+'。'}
    state={'abandon':'已放下当前活动。','rest':'暂时休息。','blocked':'这一步暂未做成。','reflect':'停下来想了想当前活动。'}
    return {**plan,'progress':state[action]} if action in state else plan
