"""Non-modal native room, with canvas-local input and a visible-window lifetime."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import time
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageTk

from .room_activity import Activity, ActivityControl, read_activity
from .room_scene import ROOM_ASSETS, RoomMotion, Scene

KEYS = {"a": "left", "s": "down", "w": "up", "d": "right",
        "left": "left", "right": "right", "up": "up", "down": "down"}
FREE, FOLLOW = "自由互动", "跟随活动"
HINT = "点击地面或物品 · WASD / 方向键移动 · Esc 停止"


class PixelRoom(tk.Toplevel):
    def __init__(self, master, world_provider, asset_root=ROOM_ASSETS):
        super().__init__(master)
        self.title("小悠的房间")
        self.geometry("680x540")
        self.minsize(384, 344)
        self.transient(master)
        self.world_provider = world_provider
        self.job = self.future = self.reader = None
        self.world = None
        self.read_epoch = 0
        self.next_read = 0
        self.running = self.failed = False
        self.photos = {}
        self.handles = {}
        self.last_frame = self.viewport = None
        self.mode = tk.StringVar(self, FOLLOW)
        self.note = tk.StringVar(self, HINT)
        self.bar = ctk.CTkFrame(self, corner_radius=0)
        self.bar.pack(fill="x")
        self.selector = ctk.CTkSegmentedButton(self.bar, values=[FREE, FOLLOW],
                                                variable=self.mode, command=self.set_mode)
        self.selector.pack(side="left", padx=10, pady=6)
        ctk.CTkButton(self.bar, text="回到聊天", width=82, command=self.destroy).pack(side="right", padx=10)
        self.footer = ctk.CTkLabel(self, textvariable=self.note, fg_color=("#f6f0f4", "#302b37"),
                                   anchor="w", padx=10, wraplength=600)
        self.footer.pack(side="bottom", fill="x")
        self.canvas = tk.Canvas(self, highlightthickness=0, background="#e7dfe7", takefocus=True)
        self.canvas.pack(fill="both", expand=True)
        try:
            self.scene = Scene(asset_root)
            self.motion = RoomMotion(self.scene)
            self.control = ActivityControl(self.motion)
            self.control.switch(True)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            self.show_error(exc)
            return
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<KeyPress>", self.key_down)
        self.canvas.bind("<KeyRelease>", self.key_up)
        self.canvas.bind("<FocusOut>", lambda _: setattr(self.motion, "direction", None))
        self.bind("<Map>", self.on_map)
        self.bind("<Unmap>", self.on_unmap)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def show_error(self, exc):
        self.failed = True
        self.stop()
        for binding in ("<Button-1>", "<KeyPress>", "<KeyRelease>"):
            self.canvas.unbind(binding)
        self.selector.configure(state="disabled")
        import logging
        logging.getLogger(__name__).error("Room resource load failed: %s", exc)
        self.note.set("房间素材暂时无法打开")
        self.canvas.delete("all")
        self.canvas.create_text(18, 24, anchor="nw", width=340, text="请检查房间素材，再关闭并重新进入。")

    def on_map(self, event):
        if event.widget is self and not self.running and not self.failed:
            self.running = True
            self.last_tick = time.monotonic()
            self.next_read = 0
            self.job = self.after_idle(self.tick)

    def on_unmap(self, event):
        if event.widget is self:
            self.stop()

    def stop(self):
        self.running = False
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None
        if self.reader:
            self.reader.shutdown(wait=False, cancel_futures=True)
        self.reader = self.future = None
        self.world = None
        if hasattr(self, "control"):
            self.control.switch(self.control.follow)

    def destroy(self):
        self.stop()
        super().destroy()
        self.photos.clear()
        if hasattr(self, "scene"):
            self.scene.images.clear()

    def set_mode(self, mode):
        self.mode.set(mode)
        self.control.switch(mode == FOLLOW)
        self.next_read = 0
        self.read_epoch += 1
        self.canvas.focus_set()

    def click(self, event):
        self.canvas.focus_set()
        if self.viewport is None:
            return
        ox, oy, w, h = self.viewport
        x = (event.x - ox) * self.scene.size[0] / w
        y = (event.y - oy) * self.scene.size[1] / h
        if not (0 <= x < self.scene.size[0] and 0 <= y < self.scene.size[1]):
            return
        item = self.motion.hit(x, y)
        if self.control.follow:
            self.set_mode(FREE)
        if item:
            self.motion.interact(item)
        else:
            self.motion.navigate((x, y))

    def key_down(self, event):
        key = event.keysym.lower()
        if key != "escape" and key not in KEYS:
            return
        if key in KEYS and self.motion.direction == KEYS[key]:
            return "break"
        if self.control.follow:
            self.set_mode(FREE)
        self.motion.cancel()
        if key in KEYS:
            self.motion.direction = KEYS[key]
            self.motion.message = "散步中"
        return "break"

    def key_up(self, event):
        if self.motion.direction == KEYS.get(event.keysym.lower()):
            self.motion.direction = None

    def sample(self, now):
        world = self.world_provider()
        if world is not self.world:
            self.world = world
            self.read_epoch += 1
            self.next_read = 0
            self.control.receive(Activity(title="正在读取活动" if world else "活动运行时未连接"))
        if world is None:
            self.control.receive(Activity(title="活动运行时未连接"))
        if self.future is not None and self.future.done():
            try:
                activity = self.future.result()
            except (sqlite3.Error, OSError):
                activity = Activity(title="活动暂时无法读取")
            self.future = None
            if self.request_epoch == self.read_epoch:
                self.control.receive(activity)
        if world and self.future is None and now >= self.next_read:
            if self.reader is None:
                self.reader = ThreadPoolExecutor(1, thread_name_prefix="room-snapshot")
            self.request_epoch = self.read_epoch
            self.future = self.reader.submit(read_activity, world)
            self.next_read = now + 2

    def tick(self):
        self.job = None
        if not self.running:
            return
        now = time.monotonic()
        try:
            self.sample(now)
            self.motion.advance(min(now - self.last_tick, .1), self.control.follow)
            self.last_tick = now
            self.draw()
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            self.show_error(exc)
            return
        message = self.motion.message
        if self.control.follow:
            current = self.control.applied
            message = (current.title if current else "正在读取活动") + " · " + message
        elif message == "待机":
            message = HINT
        if self.note.get() != message:
            self.note.set(message)
        self.job = self.after(33, self.tick)

    def draw(self):
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        sw, sh = self.scene.size
        scale = min(cw / sw, ch / sh)
        w, h = max(1, round(sw * scale)), max(1, round(sh * scale))
        viewport = ((cw-w)//2, (ch-h)//2, w, h)
        layers = self.motion.sprites()
        if viewport == self.viewport and layers == self.last_frame:
            return
        if viewport != self.viewport:
            self.photos.clear()
        self.viewport, self.last_frame = viewport, layers
        ox, oy = viewport[:2]
        sprites = [(-2000, "background", self.scene.background, 0, 0, sw, sh), *layers]
        visible = set()
        for _, key, src, x, y, width, height in sprites:
            # Round shared logical edges together at fractional zoom.
            left, top = round(x*scale), round(y*scale)
            size = (max(1, round((x+width)*scale)-left), max(1, round((y+height)*scale)-top))
            token = (src, size)
            if token not in self.photos:
                image = self.scene.image(src).resize(size, Image.Resampling.NEAREST)
                self.photos[token] = ImageTk.PhotoImage(image, master=self.canvas)
            if key not in self.handles:
                self.handles[key] = self.canvas.create_image(0, 0, anchor="nw")
            handle = self.handles[key]
            self.canvas.coords(handle, ox+left, oy+top)
            self.canvas.itemconfigure(handle, image=self.photos[token], state="normal")
            self.canvas.tag_raise(handle)
            visible.add(key)
        for key in self.handles.keys() - visible:
            self.canvas.itemconfigure(self.handles[key], state="hidden")
