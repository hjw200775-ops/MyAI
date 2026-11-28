"""Interpret the existing VirtualWorld projection for a read-only room view."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Activity:
    identity: int | None = None
    title: str = "目前没有正在进行的活动"
    target: str | None = None
    light: bool | None = None


# Only map recognizable activity titles. An intended next step is not underway.
TARGETS = (
    (("读书", "阅读", "看书"), "bookshelf"),
    (("抱玩偶", "抱猫玩偶", "抱着玩偶"), "cat_plush"),
    (("休息", "小憩", "午睡"), "bed"),
    (("工作", "写作", "写代码"), "desk"),
    (("浇水", "浇花"), "plant"),
    (("喝茶", "品茶"), "mug"),
    (("开灯", "关灯"), "lamp_off"),
)


def read_activity(world):
    # The runtime owns this instance. A single SQLite read transaction keeps the
    # source-checked projection consistent if another connection commits mid-read.
    with world.connection() as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=200")
        conn.execute("BEGIN")
        snapshot = world.snapshot(conn)
    rows = snapshot["activities"]
    row = next((a for a in rows if a["status"] == "active"), None)
    if row is None:
        return Activity(title="活动已计划，等待开始" if any(a["status"] == "planned" for a in rows)
                        else "目前没有正在进行的活动")
    title = row["title"]
    if row.get("phase", "active") != "active":
        return Activity(row["id"], f"活动暂歇 · {title}")
    targets = {item for words, item in TARGETS if any(word in title for word in words)}
    target = targets.pop() if len(targets) == 1 else None
    return Activity(row["id"], title, target, "开灯" in title if target == "lamp_off" else None)


class ActivityControl:
    def __init__(self, motion):
        self.motion = motion
        self.follow = False
        self.cached = None
        self.applied = None

    def switch(self, follow):
        self.motion.cancel()
        self.follow = follow
        self.applied = None

    def receive(self, activity):
        self.cached = activity
        if not self.follow or self.applied == activity:
            return
        self.applied = activity
        self.motion.cancel()
        if activity.target:
            self.motion.interact(self.motion.scene.items[activity.target])
            self.motion.desired_light = activity.light
