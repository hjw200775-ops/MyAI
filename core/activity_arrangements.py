"""Small references between existing room activities, events and chat messages."""
import re

from core.virtual_world import VirtualWorld, fingerprint

CANCEL = re.compile(r"(?:不用|不必|别|不要)(?:再|主动)?(?:跟我说|告诉我|分享|反馈|汇报)|取消(?:之前的)?(?:反馈|约定)")
REQUEST = re.compile(r"(?:看完|读完|做完|完成|结束|好了|折完|画完).{0,16}(?:告诉我|和我聊|跟我聊|跟我说|分享|让我看看)|我想听你(?:聊聊|说说).{0,12}书")
PROMISE = re.compile(r"(?:等我|我)?(?:看完|读完|完成后|做好后|画完|折完|做完).{0,12}(?:再来找你聊|告诉你|跟你聊|和你聊|跟你说|分享给你|给你看看)")
CONTROL = {
    "cancel": r"(?:先)?(?:取消阅读|别读了|不用再读了|不读这本了)",
    "pause": r"(?:先)?(?:暂停|停一下)(?:刚才的)?(?:阅读|读书|看书)",
    "resume": r"(?:继续|恢复)(?:刚才的)?(?:阅读|读书|看书)",
    "draw": r"(?:先)?(?:放下书|暂停阅读)[，,]\s*(?:去)?(?:桌边|书桌旁)?(?:画一会儿?|画画|画张画)",
}


def command(text):
    for kind, pattern in CONTROL.items():
        if re.fullmatch(r"(?:小悠[，, ]*)?(?:请)?" + pattern + r"(?:吧)?[。！! ]*", text.strip()):
            return kind
    return None


def initialize(c):
    c.execute("""CREATE TABLE IF NOT EXISTS virtual_feedback (
        activity_id INTEGER REFERENCES virtual_activity(id) ON DELETE CASCADE,
        message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
        digest TEXT NOT NULL, kind TEXT NOT NULL, PRIMARY KEY(activity_id,message_id))""")
    c.execute("""CREATE TABLE IF NOT EXISTS virtual_successor (
        activity_id INTEGER PRIMARY KEY REFERENCES virtual_activity(id) ON DELETE CASCADE,
        previous_event INTEGER NOT NULL REFERENCES virtual_event(id) ON DELETE CASCADE)""")


def record(c, cid, mid, *, activity=None):
    from core.epistemic import fiction_requested, state_of
    row = c.execute("SELECT * FROM messages WHERE conversation_id=? AND id=?", (cid,mid)).fetchone()
    if not row or row["image_path"]:
        return
    text = row["content"]
    if fiction_requested(text) or state_of(text) in ("quotation","hypothesis") or any(mark in text for mark in ("如果","假如","“","「")):
        return
    if row["role"] == "user":
        kind = "cancelled" if CANCEL.search(text) or command(text) in ("cancel","draw") else "requested" if REQUEST.search(text) else ""
    else:
        kind = "promised" if PROMISE.search(text) and not re.search(r"不用|不必|不会|不要|不想",text) else ""
    if not kind or not c.execute("SELECT 1 FROM sqlite_master WHERE name='virtual_feedback'").fetchone():
        return
    if activity is None:
        item = c.execute("""SELECT a.* FROM virtual_activity a WHERE origin_cid=? AND status IN ('active','planned','completed')
            AND NOT EXISTS(SELECT 1 FROM virtual_life_quarantine q WHERE q.activity_id=a.id)
            ORDER BY updated DESC,id DESC LIMIT 1""",(cid,)).fetchone()
        if not item or not VirtualWorld.source_valid(c,item['source'],cid,item['source_digest']):
            return
        activity = item["id"]
    # An assistant may not reinstate a user's cancellation.
    if kind == "promised" and arrangement(c,activity) == "cancelled":
        return
    c.execute("INSERT OR IGNORE INTO virtual_feedback VALUES(?,?,?,?)",(activity,mid,fingerprint(row),kind))
    if kind in ("requested","promised"):
        c.execute("""UPDATE virtual_event SET wants_share=1 WHERE activity_id=? AND kind='complete'
            AND shared_send_key IS NULL""",(activity,))


def arrangement(c, aid):
    for row in c.execute("""SELECT f.kind,f.digest,m.* FROM virtual_feedback f JOIN messages m ON m.id=f.message_id
            JOIN virtual_activity a ON a.id=f.activity_id AND a.origin_cid=m.conversation_id
            WHERE f.activity_id=? ORDER BY m.id DESC""",(aid,)):
        if row["digest"] != fingerprint(row):
            continue
        if row["role"] == "user" and not VirtualWorld.source_valid(c,row['id'],row['conversation_id'],row['digest']):
            continue
        return row["kind"]
    return None


def connect_previous(c, aid, cid, events):
    for item in reversed(events):
        if item["kind"] in ("complete","abandon") and item.get("activity_id") != aid:
            row = c.execute("SELECT * FROM virtual_event WHERE id=? AND origin_cid=?", (item["id"],cid)).fetchone()
            if row and VirtualWorld.source_valid(c,row['source'],cid,row['source_digest']):
                c.execute("INSERT INTO virtual_successor VALUES(?,?)",(aid,item['id']))
                return

