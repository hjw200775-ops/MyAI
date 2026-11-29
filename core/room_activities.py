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


def activity_place(title, proposed):
    # The room follows this same furniture ID. Record its location at activation
    # so dialogue and motion cannot pick different destinations for one event.
    places={'bookshelf':'书架旁','desk':'书桌旁','bed':'床边','plant':'盆栽旁',
            'cat_plush':'玩偶旁','mug':'茶杯旁','lamp_off':'床边小灯旁'}
    return places.get(furniture(title,proposed),proposed)


def executed_event(plan, previous):
    """Describe the room transition, using the saved step for existing tasks."""
    action=plan['action']
    if action=='start':
        # Activation registers this location as the active room destination.
        if furniture(plan['title'],plan['place']):
            step='转到'+activity_place(plan['title'],plan['place'])
            return {**plan,'step_taken':step,'progress':step+'，开始'+plan['title']+'。'}
        # No furniture executor for this choice. Opening a work entry is real;
        # its proposed physical effects are not. Keep the first intention
        # separately from the record of opening the entry.
        return {**plan,'progress':'在活动笔记里为“'+plan['title']+'”记下打算：'+plan['step_taken'],'step_taken':'写下活动打算'}
    if action in ('continue','complete') and previous is not None:
        step=plan['step_taken']
        # transition_issue has already checked the action against the stored
        # next step. Additional consequences in the proposed prose are unproved.
        return {**plan,'progress':step+'。'}
    state={'abandon':'已放下当前活动。','rest':'暂时休息。','blocked':'这一步暂未做成。','reflect':'停下来想了想当前活动。'}
    return {**plan,'progress':state[action]} if action in state else plan
