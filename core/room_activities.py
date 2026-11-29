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
