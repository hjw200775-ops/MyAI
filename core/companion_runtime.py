"""Wire the active pipeline to the existing application lifecycle."""
import logging
import sqlite3
from zoneinfo import ZoneInfoNotFoundError
from core.proactive_delivery import DeliveryService
from core.active_companion import UIState
from core.autonomous_runtime import AutonomousCompanion
from core.fullscreen import WindowsFullscreenProvider
from user_activity import WindowsActivityProvider


def read_desktop_ui(app):
    """Window visibility is independent of the selected navigation page."""
    if not app.winfo_exists():
        return UIState('',False,False)
    mode = app.state()
    visible = bool(app.winfo_viewable() and mode not in ('iconic','withdrawn'))
    background = mode in ('iconic','withdrawn') or app.focus_displayof() is None
    return UIState(app.chat_page.input_panel.get_text(),visible,background)


def attach_companion(app, controller):
    existing = getattr(controller, 'proactive_runtime', None)
    if existing is not None and not existing.closed:
        return existing
    controller.proactive_runtime_error = ''
    delivery = None
    try:
        from memory import DB_PATH, database_connection
        # A saved quota zone never follows subsequent OS timezone changes.
        with database_connection() as conn:
            exists = conn.execute("SELECT 1 FROM sqlite_master WHERE name='proactive_control'").fetchone()
            row = conn.execute('SELECT zone FROM proactive_control WHERE id=1').fetchone() if exists else None
        if row:
            zone = row[0]
        else:
            from tzlocal import get_localzone_name
            zone = get_localzone_name()
        controller.proactive_zone = zone
        delivery = DeliveryService(DB_PATH, zone, dynamic=True)
        def read_ui():
            return read_desktop_ui(app)
        runtime = AutonomousCompanion(controller, delivery, read_ui,
                                  WindowsActivityProvider(), WindowsFullscreenProvider())
        controller.proactive_zone = zone
        def stop(event):
            if event.widget is app:
                controller.close()
        app.bind('<Destroy>', stop, add='+')
        app.bind('<Unmap>', lambda event: controller.invalidate_proactive() if event.widget is app else None, add='+')
        return runtime
    except Exception as exc:
        partial = getattr(controller, 'proactive_runtime', None)
        if partial is not None and partial.delivery is delivery:
            partial.closed = True
            if partial.inflight is not None:
                partial.inflight.cancelled.set()
            controller.proactive_runtime = None
            controller.proactive_delivery = None
        if delivery is not None and delivery.owner.handle is not None:
            delivery.close()
        controller.proactive_runtime = None
        controller.proactive_delivery = None
        if isinstance(exc,ModuleNotFoundError) and exc.name in ('tzlocal','tzdata'):
            reason = '当前 Python 环境缺少 '+exc.name+'，请安装 requirements.txt 中的依赖后重试'
        elif isinstance(exc,ZoneInfoNotFoundError):
            reason = '发送时区数据不可用，请安装 tzdata 后重试；已有发送时区不会被替换'
        elif isinstance(exc,sqlite3.Error):
            reason = '发送账本初始化失败，请检查数据库是否可写或被其他程序占用'
        else:
            reason = '主动运行时启动失败（'+type(exc).__name__+'），请重试或检查安装环境'
        controller.proactive_runtime_error = reason
        controller.proactive_status = reason+'；主动发送已暂停'
        logging.getLogger(__name__).warning('Active companion initialization unavailable (%s)',type(exc).__name__)
        return None
