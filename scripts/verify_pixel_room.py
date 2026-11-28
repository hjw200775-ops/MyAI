"""Exercise the visible Windows UI with isolated data. Optional localhost chat."""
import argparse
from collections import Counter
import ctypes
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def verify(folder, output, live_chat):
    for key, value in {"DB_PATH": "memory.db", "DATA_DIR": "data", "SETTINGS_PATH": "settings.json",
                       "UI_PREFS_PATH": "ui_prefs.json"}.items():
        os.environ["MYAI_" + key] = str(folder / value)
    os.environ["MYAI_LOAD_DOTENV"] = "0"
    (folder / "settings.json").write_text(json.dumps(dict(text_provider="ollama", ollama_model="qwen3.5:2b",
        ollama_base_url="http://127.0.0.1:11434", proactive_enabled=False, proactive_notice_seen=True)))
    phase = "startup"
    sockets = Counter()
    writes = Counter()
    requests = Counter()
    write_origins = Counter()
    def audit(event, args):
        if event == "socket.connect":
            sockets[phase] += 1
            if phase != "chat" or args[1][:2] != ("127.0.0.1", 11434):
                raise RuntimeError("Unexpected network connection")
        if event == "urllib.Request":
            requests[(phase, args[0])] += 1
            if phase != "chat" or not args[0].startswith("http://127.0.0.1:11434/"):
                raise RuntimeError("Unexpected HTTP request")
    sys.addaudithook(audit)
    connect = sqlite3.connect
    def traced(*args, **kwargs):
        conn = connect(*args, **kwargs)
        def trace(sql):
            verb = sql.lstrip().split(" ", 1)[0].upper()
            if verb in {"INSERT", "UPDATE", "DELETE", "REPLACE", "ALTER", "CREATE", "DROP"}:
                writes[(phase, verb)] += 1
                if phase in {"room", "follow", "typing"}:
                    frames = [(Path(f.filename).name, f.name) for f in traceback.extract_stack()]
                    if any(f in {"room_activity.py", "pixel_room.py", "room_scene.py"} or
                           (f, n) == ("main_window.py", "open_room") for f, n in frames):
                        origin = "room"
                    elif ("autonomous_runtime.py", "pump") in frames:
                        origin = "companion pump"
                    elif (phase == "typing" or ("chat_view.py", "note_edit") in frames) and ("controller.py", "invalidate_proactive") in frames:
                        origin = "chat typing"
                    else:
                        origin = str(frames[-7:-1])
                    write_origins[(phase, origin)] += 1
        conn.set_trace_callback(trace)
        return conn
    sqlite3.connect = traced
    from PIL import ImageGrab
    from ui.app import create_app
    from ui.pixel_room import PixelRoom, FOLLOW, FREE
    from ui.room_activity import read_activity
    import memory

    app = create_app()
    errors = []
    app.report_callback_exception = lambda *args: errors.append("".join(traceback.format_exception(*args)))
    def wait(condition, timeout=12):
        start = time.monotonic()
        while time.monotonic()-start < timeout:
            app.update()
            if errors:
                raise RuntimeError(errors[0])
            if condition():
                return
            time.sleep(.012)
        raise AssertionError(f"UI timed out at {sys._getframe(1).f_lineno}")
    def settle(seconds):
        stop = time.monotonic()+seconds
        wait(lambda: time.monotonic() >= stop, seconds+3)
    def sql_state():
        with memory.database_connection() as conn:
            names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            return {n: hashlib.sha256(repr([tuple(r) for r in conn.execute('SELECT * FROM "'+n+'" ORDER BY rowid')]).encode()).hexdigest()
                    for n in names}
    def open_room():
        app.room_button.invoke()
        room = app.room
        wait(lambda: room.failed or (room.running and room.viewport and room.viewport[2] > 10))
        assert not room.failed, room.note.get()
        return room
    def pointer(room, key):
        item = room.scene.items[key]
        for y in range(item["y"], item["y"] + item["height"]):
            for x in range(item["x"], item["x"] + item["width"]):
                if room.motion.hit(x+.5, y+.5) is item:
                    return (x+.5, y+.5)
        raise AssertionError("No clickable pixels for " + key)
    def click(room, point):
        ox, oy, w, h = room.viewport
        x, y = point
        room.canvas.event_generate("<Button-1>", x=round(ox+x*w/384), y=round(oy+y*h/256))
    def screenshot(room, factor, name):
        # Set the target canvas dimensions in actual device pixels, independently of desktop DPI.
        target_w, target_h = round(384*factor), round(256*factor)
        chrome = room.winfo_height()-room.canvas.winfo_height()
        room.geometry(f"{target_w}x{target_h + chrome}")
        wait(lambda: room.viewport[2:] == (target_w, target_h))
        room.lift()
        settle(.12)
        hwnd = int(room.frame(), 0)
        image = ImageGrab.grab(window=hwnd)
        assert image.getbbox() and image.getextrema()[0][1] - image.getextrema()[0][0] > 120
        image.save(output / name)
        return {"canvas": [target_w, target_h], "window_capture": image.size,
                "dpi": ctypes.windll.user32.GetDpiForWindow(hwnd), "file": name}
    report = {"targets": {}, "screenshots": [], "reopens": []}
    def save():
        (output / "native-ui.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        settle(.35)
        runtime = app.controller.proactive_runtime
        assert runtime and not runtime.closed
        cid = app.controller.conversation_id
        before = sql_state()
        phase = "room"
        room = open_room()
        report["screenshots"].append(screenshot(room, 1, "room-100.png"))
        # Rapid changes supersede both the previous destination and its action.
        click(room, pointer(room, "bed"))
        click(room, pointer(room, "cat_plush"))
        wait(lambda: room.motion.active)
        assert room.motion.active["id"] == "cat_plush"
        room.canvas.focus_force()
        room.canvas.event_generate("<KeyPress-Escape>")
        assert room.motion.active is None and room.motion.visible(room.scene.items["cat_plush"])
        click(room, (128, 232))
        wait(lambda: not room.motion.path)
        assert abs(room.motion.feet[0]-128) < 1
        for key, item in room.scene.items.items():
            if not item.get("action"):
                continue
            click(room, pointer(room, key))
            wait(lambda: room.motion.active)
            assert room.motion.active["id"] == key
            assert room.motion.feet == tuple(item["approach"])
            report["targets"][key] = {"action": item["action"], "feet": room.motion.feet,
                                      "hidden": [k for k,i in room.scene.items.items() if not room.motion.visible(i)]}
            if key == "desk":
                report["screenshots"].append(screenshot(room, 1.5, "room-work-150.png"))
            if key == "lamp_off":
                assert room.motion.lit
                click(room, pointer(room, key))
                wait(lambda: room.motion.active)
                assert not room.motion.lit
            save()
        room.canvas.focus_force()
        room.canvas.event_generate("<KeyPress-d>")
        settle(.16)
        room.canvas.event_generate("<KeyRelease-d>")
        assert room.motion.active is None and room.motion.visible(room.scene.items["cat_plush"])
        assert room.motion.feet[0] > room.scene.items["cat_plush"]["approach"][0]
        # Native Tk text input while the room remains mapped.
        phase = "typing"
        text = app.chat_page.input_panel.textbox._textbox
        app.lift()
        text.focus_force()
        wait(lambda: app.focus_get() == text)
        feet = room.motion.feet
        for letter in "wasd":
            text.event_generate("<KeyPress-" + letter + ">")
            text.event_generate("<KeyRelease-" + letter + ">")
        settle(.18)
        assert app.chat_page.input_panel.get_text() == "wasd" and feet == room.motion.feet
        text.delete("1.0", "end")
        settle(.2)
        report["chat_focus"] = "wasd"
        phase = "room"
        for _ in range(5):
            room.withdraw()
            wait(lambda: not room.running)
            assert room.job is None and room.reader is None
            room.deiconify()
            wait(lambda: room.running and room.job)
            room.destroy()
            assert room.job is None and not room.photos and not room.scene.images
            room = open_room()
            assert room.motion.active is None
            assert app.room is room and cid == app.controller.conversation_id
            report["reopens"].append({"canvas_items": len(room.canvas.find_all()),
                                      "photos": len(room.photos), "draw_jobs": int(room.job is not None)})
        assert len({r["canvas_items"] for r in report["reopens"]}) == 1
        broken = PixelRoom(app, lambda: None, folder / "missing-room")
        assert broken.failed and "scene.json" in broken.note.get()
        broken.destroy()
        after = sql_state()
        changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        report["changed_tables_including_background"] = changed
        assert set(changed) <= {"proactive_control", "autonomy_state", "autonomy_thought",
                                "sqlite_sequence"}, changed
        assert not sockets["room"]
        report["side_effects"] = {"tables_checked": len(before),
                                  "free_room_sql_mutations": 0, "room_network_connections": 0}
        # Feed the actual runtime via synthetic test fixtures in this temporary DB only.
        phase = "fixture"
        def change(sql, params=()):
            with memory.database_connection() as c:
                return c.execute(sql, params).lastrowid
        aid = change("""INSERT INTO virtual_activity
            (origin_cid,source,source_digest,title,topic,place,purpose,status,stage,created,updated,due)
            VALUES(?,NULL,'','读书','阅读','书桌','测试','active',1,1,1,0)""", (cid,))
        def event(kind):
            change("""INSERT INTO virtual_event
                (activity_id,origin_cid,source_digest,kind,progress,thought,question,created,wants_share)
                VALUES(?,?,'',?,'合成步骤','合成想法','',2,0)""", (aid,cid,kind))
        event("plan")
        report["activity"] = [asdict(read_activity(runtime.world))]
        assert report["activity"][-1]["target"] is None
        event("continue")
        phase = "follow"
        room.set_mode(FOLLOW)
        wait(lambda: room.motion.active)
        assert room.motion.active["action"] == "read"
        report["activity"].append(asdict(room.control.applied))
        phase = "fixture"
        change("UPDATE virtual_world_state SET revision=revision+1 WHERE id=1")
        phase = "follow"
        active = room.motion.active
        settle(4.5)
        assert room.motion.active is active and room.motion.remaining is None
        room.set_mode(FREE)
        click(room, pointer(room,"cat_plush"))
        wait(lambda: room.motion.active)
        phase = "fixture"
        change("UPDATE virtual_activity SET title='浇水' WHERE id=?", (aid,))
        phase = "follow"
        wait(lambda: room.control.cached.target == "plant")
        assert room.motion.active["id"] == "cat_plush"
        report["free_mode_cached"] = asdict(room.control.cached)
        phase = "fixture"
        change("UPDATE virtual_activity SET title='喝茶' WHERE id=?", (aid,))
        phase = "follow"
        room.set_mode(FOLLOW)
        wait(lambda: room.motion.active)
        assert room.motion.active["id"] == "mug"
        report["activity"].append(asdict(room.control.applied))
        for kind in ("blocked", "complete"):
            phase = "fixture"
            event(kind)
            phase = "follow"
            wait(lambda: room.control.applied.target is None and room.motion.active is None)
            expected = "暂歇" if kind == "blocked" else "没有"
            wait(lambda: expected in room.control.applied.title)
            report["activity"].append(asdict(room.control.applied))
        report["sql_origins"] = [{"phase": p, "origin": origin, "statements": n}
                                 for (p,origin),n in write_origins.items()]
        assert all(origin in {"companion pump", "chat typing"} for _,origin in write_origins), write_origins
        assert not sockets["follow"]
        assert not any(p in {"room", "typing", "follow"} for p, _ in requests)
        report["side_effects"].update(follow_sql_mutations=0, follow_network_connections=0)
        if live_chat:
            phase = "chat"
            text.insert("1.0", "小悠，下午好。")
            app.chat_page.send_message()
            def answered():
                return any(b.item.persisted and b.item.kind.value == "assistant" for b in app.chat_page.bubbles)
            wait(answered, 180)
            report["chat"] = {"conversation_id": cid, "reply": next(b.item.content for b in app.chat_page.bubbles
                               if b.item.persisted and b.item.kind.value == "assistant"),
                              "room_mapped": bool(room.winfo_viewable())}
        report["requests"] = [{"phase": p, "url": u, "count": n} for (p,u),n in requests.items()]
        report["tk_errors"] = errors
        report["status"] = "PASS"
    except BaseException:
        report["failure"] = traceback.format_exc()
        report["tk_errors"] = errors
        report["mutation_counts"] = {str(k):v for k,v in writes.items()}
        raise
    finally:
        phase = "shutdown"
        app.destroy()
        save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live-chat", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="myai-room-") as tmp:
        verify(Path(tmp), args.output.resolve(), args.live_chat)
