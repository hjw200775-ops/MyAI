"""MainWindow：标题区 + 左侧导航 + 页面容器，并负责主线程轮询与事件分发。

布局（grid）：
    row 0  TitleBar（跨两列）
    row 1  Sidebar | 页面容器（ChatPage / MemoryPage / VisionPage / SettingsPage 叠放，tkraise 切换）
"""
from __future__ import annotations

import sqlite3
import customtkinter as ctk

from . import platform_win, theme
from .chat_view import ChatPage
from .controller import POLL_INTERVAL_MS, ChatController
from .dialogs import ConnectionListener
from .pages import MemoryPage, SettingsPage, VisionPage
from .sidebar import Sidebar
from .theme import SIZE, SPACING, ctk_color
from .titlebar import TitleBar
from .ui_prefs import UIPrefs, UIPrefsService

WINDOW_TITLE = theme.APP_VERSION_LABEL


def resolve_appearance(mode: str) -> str:
    """把 dark / light / system 解析为实际生效的 'dark' 或 'light'。"""
    if mode in ("dark", "light"):
        return mode
    return "dark" if ctk.get_appearance_mode().lower() == "dark" else "light"


class MainWindow(ctk.CTk):
    def __init__(self, controller: ChatController, prefs_service: UIPrefsService, prefs: UIPrefs):
        super().__init__(fg_color=ctk_color("background"))
        self._closing = False
        self.controller = controller
        self.prefs_service = prefs_service
        self.prefs = prefs
        self._connection_listeners: list[ConnectionListener] = []
        self._current_page: str | None = None

        self.title(WINDOW_TITLE)
        self.geometry(f"{SIZE.window_default[0]}x{SIZE.window_default[1]}")
        self.minsize(*SIZE.window_min)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self.titlebar = TitleBar(self)
        self.titlebar.grid(row=0, column=0, columnspan=2, sticky="ew")
        self._proactive_value = ctk.BooleanVar(value=controller.proactive_enabled)
        self._proactive_switch = ctk.CTkSwitch(
            self.titlebar.right_slot, text=("主动陪伴 · 已开启" if controller.proactive_enabled else "主动陪伴 · 已关闭"),
            variable=self._proactive_value, command=self._toggle_proactive,
            font=theme.font(theme.FONT.sm))
        self._proactive_switch.pack(side="right")
        self.room = None
        self.room_button = ctk.CTkButton(self.titlebar.right_slot, text="小悠的房间",
                                         width=96, command=self.open_room)
        self.room_button.pack(side="right", padx=SPACING.sm)

        self.sidebar = Sidebar(self, on_select=self.show_page)
        self.sidebar.grid(row=1, column=0, sticky="ns")

        self.container = ctk.CTkFrame(self, fg_color="transparent")
        self.container.grid(row=1, column=1, sticky="nsew",
                            padx=(SPACING.lg, SPACING.lg), pady=(SPACING.md, SPACING.lg))
        self.container.grid_columnconfigure(0, weight=1)
        self.container.grid_rowconfigure(0, weight=1)

        self.chat_page = ChatPage(
            self.container, controller,
            add_listener=self.add_connection_listener,
            remove_listener=self.remove_connection_listener,
            panel_collapsed=prefs.conversation_panel_collapsed,
            on_panel_toggle=self._on_panel_toggle,
            on_status=self.set_status)
        self.memory_page = MemoryPage(self.container, controller)
        self.vision_page = VisionPage(self.container, controller)
        self.settings_page = SettingsPage(
            self.container, controller,
            add_listener=self.add_connection_listener,
            remove_listener=self.remove_connection_listener,
            on_provider_saved=self.chat_page.refresh_provider_label,
            appearance=prefs.appearance,
            on_appearance=self.set_appearance)
        self.pages = {
            "chat": self.chat_page, "memory": self.memory_page,
            "vision": self.vision_page, "settings": self.settings_page,
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")

        self._proactive_notice = None
        if not controller.user_settings.proactive_notice_seen:
            self.container.grid_rowconfigure(0, weight=0)
            self.container.grid_rowconfigure(1, weight=1)
            for page in self.pages.values():
                page.grid_configure(row=1)
            self._proactive_notice = ctk.CTkFrame(self.container, fg_color=ctk_color("surface"))
            self._proactive_notice.grid(row=0, column=0, sticky="ew", pady=(0, SPACING.sm))
            ctk.CTkLabel(self._proactive_notice,
                text="确认后，小悠会主动开场、延续话题或分享想法；频率随事件和回应调整，夜间减少闲聊。\n"
                     "跟随已保存的文字模型；选择云端时会发送必要文字。只检测空闲/全屏元数据，不读取屏幕。可随时用顶部开关关闭。",
                justify="left", wraplength=600, font=theme.font(theme.FONT.sm),
                text_color=ctk_color("text_secondary")).pack(side="left", padx=SPACING.sm, pady=SPACING.sm)
            ctk.CTkButton(self._proactive_notice, text="知道了", width=72,
                         command=self._acknowledge_notice).pack(side="right", padx=SPACING.sm)
        self.show_page("chat")
        self._poll_job = self.after(POLL_INTERVAL_MS, self._poll)
        self.after(50, self.apply_native_theme)
        self.chat_page.input_box.focus()

    # ------------------------------------------------------------------ #
    # 页面切换
    # ------------------------------------------------------------------ #
    def open_room(self):
        from .pixel_room import PixelRoom
        if self.room is None or not self.room.winfo_exists():
            def current_world():
                runtime = getattr(self.controller, "proactive_runtime", None)
                return runtime.world if runtime and not runtime.closed else None
            self.room = PixelRoom(self, current_world)
        self.room.deiconify()
        self.room.lift()
        self.room.canvas.focus_set()

    def show_page(self, key: str) -> None:
        if self._current_page is not None and key != self._current_page:
            self.controller.invalidate_proactive()
        page = self.pages[key]
        page.tkraise()
        self.sidebar.set_active(key)
        self._current_page = key
        if hasattr(page, "on_show"):
            page.on_show()

    @property
    def current_page(self) -> str | None:
        return self._current_page

    def set_status(self, key: str) -> None:
        """角色状态（侧栏左下角）：online / thinking / waiting / resting / proactive。"""
        text, color_token = theme.STATUS_LABELS.get(key, theme.STATUS_LABELS["online"])
        self.sidebar.set_status(text, ctk_color(color_token))

    # ------------------------------------------------------------------ #
    # 外观
    # ------------------------------------------------------------------ #
    def apply_native_theme(self) -> None:
        mode = resolve_appearance(self.prefs.appearance)
        palette = theme.palette_for(mode)
        platform_win.apply_window_theme(
            self, dark=(mode == "dark"), caption=palette.titlebar, text=palette.titlebar_text,
            border=palette.titlebar)

    # ------------------------------------------------------------------ #
    # 偏好
    # ------------------------------------------------------------------ #
    def set_appearance(self, mode: str) -> None:
        if mode not in theme.APPEARANCE_MODES:
            return
        ctk.set_appearance_mode(mode)
        self.prefs = UIPrefs(appearance=mode, conversation_panel_collapsed=self.prefs.conversation_panel_collapsed)
        try:
            self.prefs_service.save(self.prefs)
        except OSError:
            pass
        self.apply_native_theme()

    def _on_panel_toggle(self, collapsed: bool) -> None:
        self.prefs = UIPrefs(appearance=self.prefs.appearance, conversation_panel_collapsed=collapsed)
        try:
            self.prefs_service.save(self.prefs)
        except OSError:
            pass  # 偏好写入失败不影响使用

    # ------------------------------------------------------------------ #
    # 连接检查监听（AI 设置弹窗注册）
    # ------------------------------------------------------------------ #
    def add_connection_listener(self, listener: ConnectionListener) -> None:
        self._connection_listeners.append(listener)

    def remove_connection_listener(self, listener: ConnectionListener) -> None:
        if listener in self._connection_listeners:
            self._connection_listeners.remove(listener)

    # ------------------------------------------------------------------ #
    # 轮询：worker 结果回到主线程
    # ------------------------------------------------------------------ #
    def _acknowledge_notice(self):
        try:
            self.controller.acknowledge_proactive_notice()
        except (OSError, ValueError, sqlite3.Error):
            self.controller.proactive_status = '首次说明确认未能保存，主动陪伴仍暂停'
            return
        if self._proactive_notice is not None:
            self._proactive_notice.destroy()
            self._proactive_notice = None

    def _toggle_proactive(self):
        try:
            self.controller.set_proactive_enabled(self._proactive_value.get())
        except (OSError, ValueError, sqlite3.Error):
            self._proactive_switch.configure(text="已关闭 · 保存失败，请重试")
        else:
            self._proactive_switch.configure(text="主动陪伴 · 已开启" if self.controller.proactive_enabled else "主动陪伴 · 已关闭")
        self._proactive_value.set(self.controller.proactive_enabled)

    def show_conversation(self, conversation_id=None):
        if conversation_id is not None and conversation_id != self.controller.conversation_id:
            self.chat_page.switch_conversation(conversation_id)
        elif not self.controller.request_in_progress:
            self.chat_page.render_current_conversation()
            self.chat_page.panel.refresh()
        self.show_page('chat')

    def destroy(self):
        if getattr(self,'_closing',False):
            return
        self._closing = True
        if getattr(self, "room", None) is not None and self.room.winfo_exists():
            self.room.destroy()
        desktop = getattr(self,'desktop',None)
        try:
            if desktop is not None:
                desktop.close()
            elif hasattr(self,'controller'):
                self.controller.close()
        finally:
            # Includes poll, delayed scroll/theme/resize and CTk timers. Workers
            # have cancellation barriers and never schedule Tk callbacks.
            for job in self.tk.call('after','info'):
                # Each widget owns its registered Tcl commands. Calling the
                # root's after_cancel on a child's timer deletes that command
                # without updating the child's registry, breaking its destroy.
                try: self.tk.call('after','cancel',job)
                except Exception: pass
            super().destroy()

    def _poll(self) -> None:
        if getattr(self,'_closing',False):
            return
        desktop = getattr(self,'desktop',None)
        if desktop is not None:
            try:
                desktop.pump()
            except Exception:
                self.controller.desktop_status = '托盘操作暂未完成；聊天和后台轮询继续运行。'
            if desktop.closed:
                return
        result = self.controller.poll()
        for event in result.replies:
            self.chat_page.on_reply(event)
        for event in result.background:
            self.chat_page.on_background(event)
        for event in result.connection_checks:
            for listener in list(self._connection_listeners):
                listener(event)
        runtime = getattr(self.controller, 'proactive_runtime', None)
        if runtime is not None and not runtime.closed:
            for event in runtime.pump():
                if desktop is not None:
                    try:
                        desktop.committed(event,runtime)
                    except Exception:
                        # A notification problem cannot block history/UI delivery.
                        self.controller.desktop_status = '系统通知不可用；聊天记录不受影响。'
                try:
                    displayed = self.chat_page.on_proactive(event)
                except Exception:
                    # Keep notification for the next poll; committed ID is stable.
                    continue
                if displayed:
                    runtime.acknowledge(event.message_id)
        self._proactive_value.set(self.controller.proactive_enabled)
        if self.controller.proactive_status.startswith('关闭未能'):
            label = '已关闭 · 未能保存，请重试'
        elif self.controller.proactive_enabled:
            from core.proactive_status import switch_label
            info = getattr(runtime,'status_info',None)
            label = switch_label(True, available=runtime is not None and not runtime.closed,
                notice=self.controller.user_settings.proactive_notice_seen,
                blocked=bool(runtime and runtime.delivery.blocked),
                paused=bool(info and info.paused), preview=bool(info and info.code=='preview'))
        else:
            label = '主动陪伴 · 已关闭'
        if getattr(self, '_last_proactive_label', None) != label:
            self._proactive_switch.configure(text=label)
            self._last_proactive_label = label
        self.settings_page.sync_proactive()
        self._poll_job = self.after(POLL_INTERVAL_MS, self._poll)


__all__ = ["MainWindow", "resolve_appearance", "WINDOW_TITLE"]
