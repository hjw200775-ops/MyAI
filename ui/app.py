"""应用入口：读取 UI 偏好 → 设置外观 → 创建 Controller 与 MainWindow → mainloop。"""
from __future__ import annotations

import customtkinter as ctk
from tkinter import messagebox
from llm.config import LLMConfig, text_configuration_issue

from .assets import ensure_avatar_exists
from .controller import ChatController
from .main_window import MainWindow
from .theme import DEFAULT_APPEARANCE
from .ui_prefs import get_ui_prefs_service


def check_startup_configuration(app, controller) -> None:
    """Use the saved text selection; no model request and no settings write."""
    issue = text_configuration_issue(LLMConfig.from_settings(controller.user_settings))
    if issue:
        def show_issue():
            if not controller.closed:
                messagebox.showwarning("模型配置需要检查", issue, parent=app)
        app.after_idle(show_issue)


def create_app() -> MainWindow:
    from core.proactive_delivery import SingleInstance
    from memory import DB_PATH
    owner = SingleInstance(str(DB_PATH.resolve()) + '.app.lock')
    if not owner.acquire():
        raise RuntimeError('MyAI 已在运行；请使用已有窗口。')
    try:
        prefs_service = get_ui_prefs_service()
        prefs = prefs_service.load()
        ctk.set_appearance_mode(prefs.appearance or DEFAULT_APPEARANCE)
        ctk.set_default_color_theme("blue")
        ensure_avatar_exists()
        controller = ChatController()
        app = MainWindow(controller, prefs_service, prefs)
    except BaseException:
        owner.close()
        raise
    app._instance_owner = owner
    app.bind('<Destroy>', lambda event: owner.close() if event.widget is app else None, add='+')
    try:
        from core.companion_runtime import attach_companion
        controller._runtime_factory = lambda: attach_companion(app, controller)
        attach_companion(app, controller)
        from core.desktop_lifecycle import DesktopLifecycle
        app.desktop = DesktopLifecycle(app,controller)
        app.protocol('WM_DELETE_WINDOW',app.desktop.request_close)
        check_startup_configuration(app, controller)
    except BaseException:
        try:
            app.destroy()
        finally:
            owner.close()
        raise
    return app


def run(*, open_room=False) -> None:
    app = create_app()
    if open_room:
        app.after_idle(app.open_room)
    try:
        app.mainloop()
    finally:
        app.destroy()


__all__ = ["create_app", "run"]
