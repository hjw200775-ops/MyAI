"""Wire the active pipeline to the existing application lifecycle."""
import logging
from core.proactive_delivery import DeliveryService
from core.active_companion import ActiveCompanion, UIState
from core.fullscreen import WindowsFullscreenProvider
from user_activity import WindowsActivityProvider


def attach_companion(app, controller):
    existing = getattr(controller, 'proactive_runtime', None)
    if existing is not None and not existing.closed:
        return existing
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
        delivery = DeliveryService(DB_PATH, zone)
        def read_ui():
            visible = bool(app.winfo_exists() and app.winfo_viewable()
                           and app.state() not in ('iconic','withdrawn') and app.current_page == 'chat')
            hidden = (app.state() in ('iconic','withdrawn') or app.focus_displayof() is None)
            return UIState(app.chat_page.input_panel.get_text(), visible, hidden)
        runtime = ActiveCompanion(controller, delivery, read_ui,
                                  WindowsActivityProvider(), WindowsFullscreenProvider())
        controller.proactive_zone = zone
        def stop(event):
            if event.widget is app:
                controller.close()
        app.bind('<Destroy>', stop, add='+')
        app.bind('<Unmap>', lambda event: controller.invalidate_proactive() if event.widget is app else None, add='+')
        return runtime
    except Exception:
        partial = getattr(controller, 'proactive_runtime', None)
        if partial is not None and partial.delivery is delivery:
            partial.closed = True
            if partial.inflight is not None:
                partial.inflight.cancelled.set()
            controller.proactive_runtime = None
            controller.proactive_delivery = None
        if delivery is not None and delivery.owner.handle is not None:
            delivery.close()
        controller.proactive_status = '主动陪伴初始化失败，已暂停；普通聊天仍可使用'
        logging.getLogger(__name__).warning('Active companion initialization unavailable')
        return None
