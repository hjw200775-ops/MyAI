"""A bounded reading session on the existing virtual activity/event timeline."""
import re

from core.epistemic import fiction_requested, state_of
from core.virtual_world import VirtualWorld, fingerprint

# Original miniature for the room's bookshelf. Each step consumes one passage.
TITLE = "雨后的窗台"
PASSAGES = (
    "雨停了，窗台上的搪瓷杯还在接屋檐滴下来的水。",
    "最后一滴水落进杯底，麻雀才跳上窗沿，把自己的影子踩散了。",
)
STEP = 70  # seconds between passages
GOAL = "读完《雨后的窗台》的两个自然段"
REQUEST = re.compile(
    r"^(?:(?:小悠|要不|那就|请|你|可以|能不能|想请你|麻烦你|去|先|自己|帮我|挑一本)[，,、 ]*)*"
    r"(?:看|读|阅读)(?:一小会儿?|一会儿?|会儿?|一小段|一段|几页|一篇|点|下|一下|一本|一小本)?"
    r"(?:书|短文|散文|故事|文章|文字|小短文)(?:[吧呀哦啊呢吗，,。！？!？；;～~\s]|$)")
QUIET_RESULT = re.compile(r"(?:不用|不必|别|不要)(?:再|主动)?(?:跟我说|告诉我|分享|回复|汇报|打扰)")


def material_issue(title, *fields):
    """Check paragraph addresses only for the edition actually on this shelf."""
    for field in fields:
        if not isinstance(field,str):
            continue
        for sentence in re.split(r'[。！？；\n]',field):
            work=title
            for ref in re.finditer(r'《([^》]+)》|第([零〇一二两三四五六七八九十百千0-9]+)(?:个)?(自然段|段|章|页)',sentence):
                if ref[1]:
                    work=ref[1]
                    continue
                if TITLE not in work or re.search(r'(?:没有|并无|不存在|如果有|假如有)(?:所谓的)?$',sentence[:ref.start()]):
                    continue
                number=ref[2]
                if ref[3] in ('章','页'):
                    return '书架上的《'+TITLE+'》只按自然段定位，没有记录章节或页码'
                if number not in ('一','二','两') and not (number.isdecimal() and 1<=int(number)<=len(PASSAGES)):
                    return '《'+TITLE+'》全文只有两个自然段，不能引用第'+number+'段'
    return ''


def reading_evidence(facts):
    if TITLE not in facts.get('title','') and TITLE not in facts.get('progress',''):
        return None
    count=facts.get('pages_read',0)
    if facts.get('title','')=='阅读《'+TITLE+'》':
        count=max(count,max((i for i,p in enumerate(PASSAGES,1) if p in facts.get('progress','')),default=0))
    return {'作品':TITLE,'总段数':len(PASSAGES),'已读段数':count,'已读原文':''.join(PASSAGES[:count])}


def invitation(text):
    if not text or fiction_requested(text) or state_of(text) in ("hypothesis", "quotation"):
        return None
    # A shared reading invitation can be expressed as two sentences. Asking
    # about past reading alone does not start a new activity.
    shared = re.fullmatch(
        r"(?:小悠[，, ]*)?(?:有空(?:的时候|时)?[，, ]*)?我想听你(?:聊聊|说说)(?:最近)?(?:读|看)(?:过|的|过的)*书"
        r"[。！!，, ]+你(?:也)?可以(?:自己)?挑一本(?:看看|读读)?[。！! ]*", text.strip())
    if shared:
        return "shared"
    text = text.strip()
    if not REQUEST.match(text):
        return None
    intent = re.search(r"请|要不|那就|帮我|麻烦|能不能|可以|去|先|吧|读完|看完|一会|会儿|几页", text)
    if not intent:
        return None
    if QUIET_RESULT.search(text):
        return "private"
    return "requested" if re.search(r"告诉我|跟我(?:说|聊)|分享|说给我|聊聊|读后感", text) else "optional"


def initialize(c):
    c.execute("""CREATE TABLE IF NOT EXISTS virtual_reading (
        activity_id INTEGER PRIMARY KEY REFERENCES virtual_activity(id) ON DELETE CASCADE,
        source INTEGER UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
        expectation TEXT NOT NULL, pages_read INTEGER NOT NULL DEFAULT 0 CHECK(pages_read>=0))""")


def _event(c, row, action, progress, now, next_step, due, share=False, *, initial_step="翻开短文", goal=GOAL):
    from core.life_continuity import save_plan
    aid = row["id"]
    eid = c.execute("""INSERT INTO virtual_event(activity_id,origin_cid,source,source_digest,
        kind,progress,thought,question,created,wants_share) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (aid,row["origin_cid"],row["source"],row["source_digest"],action,progress,"","",now,int(share))).lastrowid
    prior = c.execute("SELECT next_step,done_when FROM virtual_activity_plan WHERE activity_id=?", (aid,)).fetchone()
    taken = "" if action == "abandon" else progress if action=="rest" or progress=="重新翻到刚才停下的地方。" else prior["next_step"] if prior else initial_step
    outcome = {"complete":"finished","abandon":"blocked"}.get(action, "progressed")
    save_plan(c, aid, eid, dict(action=action, step_taken=taken, outcome=outcome,
        next_step=next_step, done_when=prior["done_when"] if prior else goal, next_minutes=(due-now)/60))
    status = {"complete":"completed","abandon":"abandoned"}.get(action, "active")
    c.execute("UPDATE virtual_activity SET status=?,stage=stage+1,updated=?,due=? WHERE id=?",
              (status,now,due,aid))
    c.execute("UPDATE virtual_world_state SET revision=revision+1,updated=?,next_due=?,last_error='' WHERE id=1",
              (now,due))
    return eid


def start(world, cid, message, expectation, now):
    """Register the actual chat invitation once. Replacing a task is a recorded abandonment."""
    from core.life_projection import reconcile
    from core.life_recovery import clear_claim
    source = message["id"]
    digest = fingerprint(message)
    with world.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        if not world.source_valid(c, source, cid, digest):
            return False
        if c.execute("SELECT 1 FROM virtual_reading WHERE source=?", (source,)).fetchone():
            return False
        reconcile(c)
        current = c.execute("""SELECT * FROM virtual_activity a WHERE status IN ('active','planned')
            AND NOT EXISTS(SELECT 1 FROM virtual_life_quarantine q WHERE q.activity_id=a.id)""").fetchall()
        for row in current:
            if not world.source_valid(c, row["source"], row["origin_cid"], row["source_digest"]):
                continue
            _event(c,row,"abandon","暂时放下手上的活动，先回应新的阅读邀请。",now,"",now)
        aid = c.execute("""INSERT INTO virtual_activity(origin_cid,source,source_digest,title,topic,place,
            purpose,status,stage,created,updated,due) VALUES(?,?,?,?,?,?,?,'active',0,?,?,?)""",
            (cid,source,digest,"阅读《"+TITLE+"》","阅读","书架旁",GOAL,now,now,now+STEP)).lastrowid
        c.execute("INSERT INTO virtual_reading(activity_id,source,expectation) VALUES(?,?,?)",
                  (aid,source,expectation))
        from core.activity_arrangements import record
        record(c,cid,source,activity=aid)
        row = c.execute("SELECT * FROM virtual_activity WHERE id=?", (aid,)).fetchone()
        _event(c,row,"start","翻开了短文《"+TITLE+"》，正从第一段看起。",now,"读第一段",now+STEP)
        clear_claim(c)
        return True


def control(world, cid, message, action, now):
    """Apply a conversation-local directive without consuming an extra passage."""
    from core.life_recovery import clear_claim
    from core.life_projection import reconcile
    digest = fingerprint(message)
    with world.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        if not world.source_valid(c,message["id"],cid,digest):
            return False
        reconcile(c)
        row = c.execute("""SELECT a.*,r.pages_read FROM virtual_activity a JOIN virtual_reading r ON r.activity_id=a.id
            WHERE a.origin_cid=? AND a.status='active' AND NOT EXISTS
            (SELECT 1 FROM virtual_life_quarantine q WHERE q.activity_id=a.id)""",(cid,)).fetchone()
        if not row or not world.source_valid(c,row["source"],cid,row["source_digest"]):
            return False
        if c.execute("SELECT 1 FROM virtual_event WHERE source=? AND origin_cid=?",(message["id"],cid)).fetchone():
            return False
        last = c.execute("SELECT kind FROM virtual_event WHERE activity_id=? ORDER BY id DESC LIMIT 1",(row["id"],)).fetchone()
        paused = bool(last and last[0]=="rest")
        evidence = {**dict(row),"source":message["id"],"source_digest":digest}
        next_step = ("读第一段","读第二段")[row["pages_read"]]
        if action == "pause" and not paused:
            _event(c,evidence,"rest","暂时合上了书，保留原来的阅读位置。",now,next_step,now+STEP)
        elif action == "resume" and paused:
            _event(c,evidence,"continue","重新翻到刚才停下的地方。",now,next_step,now+STEP)
        elif action == "cancel":
            _event(c,evidence,"abandon","按新安排结束了这次阅读，书留在原来的位置。",now,"",now)
        elif action == "draw":
            previous = _event(c,evidence,"abandon","按新安排放下了书。",now,"",now)
            aid = c.execute("""INSERT INTO virtual_activity(origin_cid,source,source_digest,title,topic,place,
                purpose,status,stage,created,updated,due) VALUES(?,?,?,?,?,?,?,'active',0,?,?,?)""",
                (cid,message["id"],digest,"桌边画画","画画","书桌旁","按刚才的邀请先放下书，画一会儿。",now,now,now+120)).lastrowid
            c.execute("INSERT INTO virtual_successor VALUES(?,?)",(aid,previous))
            current = c.execute("SELECT * FROM virtual_activity WHERE id=?",(aid,)).fetchone()
            _event(c,current,"start","来到书桌旁，摊开了画纸。",now,"在纸上画出第一笔",now+120,
                   initial_step="摊开画纸",goal="在纸上完成一幅小草图")
        else:
            return False
        clear_claim(c)
        return True


def advance(world, now):
    """Execute one source-checked page transition per due wake, including after sleep."""
    with world.connection() as c:
        query = """SELECT a.*,r.pages_read,r.expectation FROM virtual_activity a
            JOIN virtual_reading r ON r.activity_id=a.id WHERE a.status='active' AND a.due<=?
            AND NOT EXISTS(SELECT 1 FROM virtual_life_quarantine q WHERE q.activity_id=a.id)"""
        if not c.execute(query,(now,)).fetchone():
            return False
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(query,(now,)).fetchone()
        if row and not VirtualWorld.source_valid(c,row["source"],row["origin_cid"],row["source_digest"]):
            from core.life_recovery import quarantine
            quarantine(c, now)
            return False
        if not row:
            return False
        last = c.execute("SELECT kind FROM virtual_event WHERE activity_id=? ORDER BY id DESC LIMIT 1",(row["id"],)).fetchone()
        if last and last["kind"] == "rest":
            return False
        idx = row["pages_read"]
        if not 0 <= idx < len(PASSAGES):
            return False
        from core.activity_arrangements import arrangement
        contract = arrangement(c,row["id"])
        page = PASSAGES[idx]
        done = idx + 1 == len(PASSAGES)
        # The cursor and evidence live in the same transaction as completion.
        c.execute("UPDATE virtual_reading SET pages_read=? WHERE activity_id=?", (idx+1,row["id"]))
        progress = ("读完了短文《"+TITLE+"》：“"+"".join(PASSAGES)+"”" if done
                    else "读到短文的第一段：“"+page+"”")
        _event(c,row,"complete" if done else "continue",progress,now,
               "" if done else "读第二段",now+(180 if done else STEP),
               share=done and (row["expectation"]!="private" or contract in ("requested","promised")) and contract!="cancelled")
        return True


def active(c):
    return c.execute("""SELECT 1 FROM virtual_reading r JOIN virtual_activity a ON a.id=r.activity_id
        WHERE a.status='active' AND NOT EXISTS(SELECT 1 FROM virtual_life_quarantine q WHERE q.activity_id=a.id)""").fetchone()


def reading_share(provider, cancelled, *, optional=False):
    from core.proactive_generation import acceptable, json_object, provider_failure_reason, structured_format
    # Both fields are selected/written by the model. Quoting a source clause
    # verbatim prevents a paraphrase from silently changing the subject.
    excerpts = [clause for page in PASSAGES for clause in re.split(r"[，。]", page) if len(clause) >= 4]
    fields = {"引文": {"type": "string", "enum": excerpts},
              "感想": {"type": "string", "minLength": 4, "maxLength": 54}}
    messages = [{"role": "system", "content":
        "你是小悠，朋友想听你的读后感。挑一句最喜欢的原文，在感想里只聊这几个字给你什么印象、为什么喜欢。"
        "像和朋友聊天，一句就好。不要再讲一遍情节，不补画面细节，不谈人生，不写比喻。两个字段会一起发给朋友。"},
        {"role": "user", "content": "《"+TITLE+"》\n"+"".join(PASSAGES)}]
    if optional:
        fields["分享"] = {"type":"boolean"}
        messages[0]["content"] = "你是小悠，刚自己读完短文。你自己决定此刻想不想和朋友分享。如果想，挑一句原文，说一句自己的具体感受；也可以选择不分享。"
    if cancelled.is_set():
        return "", "cancelled"
    try:
        raw = provider.chat(messages, response_format=structured_format(provider, fields), timeout=35)
    except Exception as exc:
        return "", provider_failure_reason(provider, exc)
    if cancelled.is_set():
        return "", "cancelled"
    try:
        body = json_object(raw)
        if not isinstance(body, dict) or set(body) != set(fields) or body["引文"] not in excerpts:
            return "", "ungrounded_expression"
        if optional:
            if type(body.get("分享")) is not bool:
                return "", "invalid_output"
            if not body["分享"]:
                return "", "role_choice"
        reaction = body["感想"]
        if not isinstance(reaction, str) or not 4 <= len(reaction.strip()) <= 54:
            return "", "invalid_output"
        if re.search(r"我(?:也|还)?(?:曾经|以前|昨天|上次|当年|刚才|刚刚|刚)(?:把|泼|倒|跑|踩|拿|捡|放|养|走|碰)", reaction):
            return "", "ungrounded_expression"
        text = "“"+body["引文"]+"”——"+reaction.strip()
        return (text, "") if acceptable(text) else ("", "invalid_output")
    except (TypeError, ValueError):
        return "", "invalid_output"


def expected_result(c, event):
    from core.activity_arrangements import arrangement, REQUEST
    row = c.execute("""SELECT e.activity_id,r.expectation,m.content FROM virtual_event e
        LEFT JOIN virtual_reading r ON r.activity_id=e.activity_id LEFT JOIN messages m ON m.id=r.source
        WHERE e.id=? AND e.kind='complete'""",(event,)).fetchone()
    if not row:
        return False
    latest = arrangement(c,row['activity_id'])
    if latest:
        return latest in ('promised','requested')
    return row['expectation']=='requested' or bool(row['expectation']=='shared' and REQUEST.search(row['content'] or ''))
