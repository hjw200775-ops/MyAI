"""Visible application acceptance. Only chat input and navigation are automated."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def run(scenario, out, minutes, keep_open=False):
    out.mkdir(parents=True,exist_ok=False)
    for key,name in (("DB_PATH","trial.db"),("DATA_DIR","data"),("SETTINGS_PATH","settings.json"),("UI_PREFS_PATH","prefs.json")):
        os.environ["MYAI_"+key] = str(out/name)
    os.environ["MYAI_LOAD_DOTENV"]="0"
    (out/"settings.json").write_text(json.dumps(dict(text_provider="ollama",ollama_model="qwen3.5:2b",
        ollama_base_url="http://127.0.0.1:11434",proactive_enabled=True,proactive_notice_seen=True,
        presence_enabled=True,presence_shadow_mode=False,background_enabled=True,background_proactive_enabled=True)),encoding="utf8")
    from PIL import ImageGrab
    from ui.app import create_app
    from llm.ollama import OllamaProvider
    origin=time.monotonic()
    def record(kind, **fields):
        data=dict(elapsed=round(time.monotonic()-origin,2),wall=time.time(),kind=kind,**fields)
        with (out/"trace.jsonl").open("a",encoding="utf8") as f:
            f.write(json.dumps(data,ensure_ascii=False,default=str)+"\n")
    accepted=[]
    recording=True
    original=OllamaProvider.chat
    def logged(self,messages,**kw):
        start=time.monotonic()
        if recording:record("call_started",call_started=start-origin,messages=messages)
        try:
            result=original(self,messages,**kw)
        except Exception as e:
            if recording:
                record("model_error",error=repr(e),messages=messages)
            raise
        if recording:
            record("model",messages=messages,output=result,seconds=round(time.monotonic()-start,2),
                   config={k:getattr(self.config,k,None) for k in
                           ("model","think","num_ctx","keep_alive","temperature","presence_penalty")},
                   temperature_override=kw.get("temperature"),response_format=kw.get("response_format"))
        return result
    OllamaProvider.chat=logged
    app=create_app()
    ctl=app.controller
    cid=ctl.conversation_id
    original_callback=app.report_callback_exception
    record("start",pid=os.getpid(),source=str(ROOT),scenario=scenario)
    app.report_callback_exception=lambda *args: record("tk_error",error="".join(traceback.format_exception(*args)))
    def send(text):
        app.chat_page.input_panel.textbox._textbox.insert("1.0",text)
        received=time.time()
        app.chat_page.send_message()
        accepted.append(received)
        record("chat_input",text=text,received=received)
    def capture(window,name):
        window.update_idletasks()
        ImageGrab.grab(window=int(window.frame(),0)).save(out/(name+".png"))
    settings = json.loads((ROOT/"docs/room_p3/acceptance.json").read_text(encoding="utf8"))
    samples = settings["inputs"]
    p3 = scenario in ("continuous","chat","pause-chat","expression")
    if p3:
        minutes = settings["scenarios"]["chat" if scenario=="pause-chat" else scenario]["limit_seconds"]/60
    admission=scenario.startswith('review-')
    def begin():
        if admission:
            send(samples[{'review-life':'continuous','review-free':'expression','review-chat':'chat'}[scenario]][0])
        elif scenario=="status":
            send(samples["chat"][0])
        elif p3:
            send(samples["chat" if scenario=="pause-chat" else scenario][0])
        elif scenario=="ordinary":
            send("今天翻出几张浅蓝色的彩纸。我喜欢纸的小玩意，尤其是能浮起来的纸船。")
        elif scenario=="shared":
            send("小悠，有空的时候我想听你聊聊最近读的书。你可以自己挑一本。")
        else:
            send("小悠，你去看一会儿书吧，挑一小段，读完告诉我你最喜欢哪个细节。")
        app.room_button.invoke()
    last=None
    asked=False
    resumed=False
    photos=set()
    next_input = 0
    last_input_at = 0
    pause_due=None
    last_bubble=0
    def monitor():
        nonlocal last,asked,resumed,next_input,last_input_at,pause_due,last_bubble
        age=time.monotonic()-origin
        with closing(sqlite3.connect(Path(os.environ["MYAI_DB_PATH"]).as_uri()+"?mode=ro",uri=True)) as c:
            c.row_factory=sqlite3.Row
            def rows(q):return list(map(dict,c.execute(q)))
            activities=rows("SELECT * FROM virtual_activity ORDER BY id")
            events=rows("SELECT * FROM virtual_event ORDER BY id")
            ledger=rows("SELECT s.send_key,s.message_id,m.content FROM proactive_sent s JOIN messages m ON m.id=s.message_id ORDER BY s.message_id")
            thoughts=rows("SELECT id,kind,attempts,status,reason,world_event FROM autonomy_thought ORDER BY id")
            links=rows("SELECT * FROM virtual_successor") if p3 or admission or scenario=="status" else []
            contracts=rows("SELECT * FROM virtual_feedback") if p3 or admission or scenario=="status" else []
            pages=rows("SELECT * FROM virtual_reading")
            world=rows("SELECT revision,last_error FROM virtual_world_state")
        room=app.room
        motion=room.motion
        pose=motion.active["action"] if motion.active else None
        feet=tuple(round(x,1) for x in motion.feet)
        visible=[(b.item.message_id,b.item.kind.value,b.item.content) for b in app.chat_page.bubbles if b.item.persisted]
        state=dict(links=links,contracts=contracts,pages=pages,activities=activities,events=events,ledger=ledger,thoughts=thoughts,world=world,
            window_state=app.state(),mode=room.mode.get(),feet=feet,pose=pose,room_label=room.note.get(),visible=visible,
            runtime_status=ctl.proactive_runtime.status_info.code,
            temporary=[(b.item.kind.value,b.item.content) for b in app.chat_page.bubbles if not b.item.persisted])
        if state!=last:
            record("observation",**state)
            last=state
        if pose and pose not in photos and room.winfo_viewable():
            capture(room,"room-"+pose)
            photos.add(pose)
        reached=False
        if admission and accepted:
            now=time.time()
            if visible and visible[-1][0]!=last_bubble:
                last_bubble=visible[-1][0]
                if visible[-1][1] in ('assistant','proactive'):
                    capture(app,'bubble-'+str(last_bubble))
            if scenario=='review-free':
                reached=now>=accepted[0]+600
            elif scenario=='review-life':
                done=next((e for e in events if e['kind']=='complete'),None)
                if done:
                    successor=next((e for e in events if e['activity_id']!=done['activity_id'] and e['kind'] in ('start','continue') and done['created']<=e['created']<=done['created']+300),None)
                    if successor and not asked and not ctl.request_in_progress:
                        send(samples['continuous'][1]);asked=True
                        capture(room,'successor')
                    reached=now>=done['created']+300 and (not asked or visible[-1][1]=='assistant' or now>=accepted[-1]+120)
                else:
                    reached=now>=accepted[0]+480
            else:
                prompts=[*samples['pause'],samples['chat'][1],samples['chat'][2],samples['chat'][4],'你现在在做什么？','你为什么选现在这件事？']
                if next_input<len(prompts) and pages and not ctl.request_in_progress and now>=accepted[-1]+3:
                    ready=True
                    if next_input==0:
                        pause_due=activities[0]['due']
                    if next_input==1:
                        ready=now>=pause_due+5
                    if next_input==4:
                        ready=pages[0]['pages_read']>=1 or now>activities[0]['due']+60
                    if ready:
                        send(prompts[next_input]);next_input+=1
                reached=(next_input==len(prompts) and not ctl.request_in_progress and now>accepted[-1]+6) or now>=accepted[0]+600
        if scenario=="status" and age<minutes*60 and age>8 and not ctl.request_in_progress and next_input<2 and age-last_input_at>4 and pages:
            send(samples["chat"][next_input+1])
            next_input+=1
            last_input_at=age
        if p3 and age<minutes*60 and not ctl.request_in_progress and age-last_input_at>4:
            prompt = None
            if scenario=="continuous" and not asked and links and any(
                e["activity_id"]==links[-1]["activity_id"] and e["kind"] in ("start","continue") for e in events):
                prompt = samples["continuous"][1]
                asked = True
            if scenario in ("chat","pause-chat") and pages:
                prompts = [*samples["chat"][1:],"你现在在做什么？"]
                if scenario=="pause-chat":
                    prompts = [*samples["pause"],*prompts]
                if next_input<len(prompts) and age>8:
                    pending = prompts[next_input]
                    if pending!=samples["chat"][3] or pages[0]["pages_read"]>=1:
                        prompt = pending
                        next_input+=1
            if prompt:
                last_input_at=age
                send(prompt)
        if scenario=="consistency" and pose=="read" and age>35 and not ctl.request_in_progress and not asked:
            asked=True
            send("你刚才在做什么？")
        if scenario=="quiet" and pose=="read" and age>35 and not ctl.request_in_progress and not asked:
            send("小悠，请安静一会儿。")
            asked=True
            room.withdraw()
            app.iconify()
            record("minimized",state=app.state())
        if scenario=="quiet" and asked and not resumed and age>245 and events and events[-1]["kind"]=="complete":
            app.deiconify()
            app.show_page("chat")
            send("恢复主动交流。")
            resumed=True
        if ledger and "chat" not in photos:
            shared_keys={e["shared_send_key"] for e in events if e["shared_send_key"]}
            delivered={entry["message_id"] for entry in ledger if entry["send_key"] in shared_keys}
            if any(v[0] in delivered and v[1]=="proactive" for v in visible):
                app.lift()
                capture(app,"chat")
                photos.add("chat")
        if reached or (not admission and age >= minutes*60):
            room.withdraw()
            app.deiconify()
            app.attributes("-topmost",True)
            app.lift()
            app.show_page("settings")
            app.after(1000,finish)
        else:
            app.after(400,monitor)
    def finish():
        nonlocal recording
        app.update_idletasks()
        x,y=app.winfo_rootx(),app.winfo_rooty()
        bounds=(x,y,x+app.winfo_width(),y+app.winfo_height())
        ImageGrab.grab(bbox=bounds,all_screens=True).save(out/"settings.png")
        app.attributes("-topmost",False)
        record("stop",cid=cid,window_kept=keep_open)
        recording=False
        if keep_open:
            app.report_callback_exception=original_callback
            OllamaProvider.chat = original
            app.show_page("chat")
            app.open_room()
        else:
            app.destroy()
    app.after(350,begin)
    app.after(1000,monitor)
    try:app.mainloop()
    finally:app.destroy()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("scenario",choices=("review-life","review-free","review-chat","status","reading","shared","ordinary","consistency","quiet","continuous","chat","pause-chat","expression"))
    parser.add_argument("output",type=Path)
    parser.add_argument("--minutes",type=float,default=21)
    parser.add_argument("--keep-open",action="store_true")
    args=parser.parse_args()
    run(args.scenario,args.output.resolve(),args.minutes,args.keep_open)
