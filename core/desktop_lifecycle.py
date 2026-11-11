"""Main-thread desktop lifecycle; native callbacks only enqueue commands.

Committed message IDs are notification inputs, never sending requests.
"""
import queue


class DesktopLifecycle:
    def __init__(self, app, controller, *, tray_factory=None):
        self.app, self.controller = app, controller
        self.closed = False
        self.commands = queue.Queue()
        self.notified = set()
        with controller.presence.connection() as c:
            self.startup_watermark = c.execute('SELECT COALESCE(MAX(id),0) FROM messages').fetchone()[0]
        if tray_factory is None:
            from core.windows_tray import WindowsTray
            tray_factory = WindowsTray
        self.tray = tray_factory(self.enqueue)
        try:
            self.tray_ready = bool(self.tray.start())
        except Exception:
            self.tray_ready = False
        self.last_paused = None
        self.last_notifications = controller.user_settings.notifications_enabled
        if not self.tray_ready:
            controller.desktop_status = '系统托盘不可用，点击窗口关闭按钮将退出 MyAI。'

    def enqueue(self, command, target=None):
        if not self.closed:
            self.commands.put((command,target))

    def is_background(self):
        return self.app.state() in ('iconic','withdrawn') or self.app.focus_displayof() is None

    def request_close(self):
        if self.closed:
            return
        if not self.tray_ready or not self.tray.alive:
            self.exit()
            return
        self.controller.invalidate_proactive()
        if (self.controller.user_settings.background_enabled and self.tray_ready
                and self.tray.alive):
            self.app.withdraw()
        else:
            # Preserve minimize behavior when a healthy tray remains accessible.
            self.app.iconify()

    def exit(self):
        """One cleanup path for the tray menu and the no-tray close fallback."""
        if self.closed:
            return
        try:
            self.close()
        finally:
            self.app.destroy()

    def open(self, conversation_id=None):
        if self.closed:
            return
        if conversation_id is not None:
            with self.controller.presence.connection() as c:
                if not c.execute('SELECT 1 FROM conversations WHERE id=?',(conversation_id,)).fetchone():
                    conversation_id = None
        self.app.deiconify()
        self.app.lift()
        self.app.show_conversation(conversation_id)
        self.app.focus_force()

    def pump(self):
        if self.closed:
            return
        while not self.closed:
            try:
                command,target = self.commands.get_nowait()
            except queue.Empty:
                break
            if command == 'open':
                self.open(target)
            elif command == 'toggle':
                try:
                    self.controller.set_background_settings(background_proactive_enabled=
                        not self.controller.user_settings.background_proactive_enabled)
                except Exception:
                    self.controller.desktop_status = '后台设置未能保存；当前保持暂停，请重试。'
            elif command == 'error':
                self.controller.desktop_status = '系统托盘暂不可用；点击窗口关闭按钮可退出 MyAI。'
                if self.app.state()=='withdrawn':
                    self.app.iconify()
            elif command == 'exit':
                self.exit()
        if self.closed:
            return
        settings = self.controller.user_settings
        paused = not settings.background_proactive_enabled
        try:
            if paused != self.last_paused:
                self.tray.set_paused(paused)
                self.last_paused = paused
            if self.last_notifications and not settings.notifications_enabled:
                self.tray.clear_notification()
            self.last_notifications = settings.notifications_enabled
        except Exception:
            self.controller.desktop_status = '系统通知不可用；聊天记录不受影响。'
        if self.app.state()=='withdrawn' and (not settings.background_enabled or not self.tray.alive):
            self.app.iconify()

    def committed(self, event, runtime):
        if self.closed or event.message_id in self.notified:
            return
        # The originating runtime supplies only committed/reconciled IDs. Verify
        # the actual ledger/body as well, without reading private message content.
        with runtime.delivery.connection() as c:
            row = c.execute('''SELECT 1 FROM proactive_sent s JOIN messages m ON m.id=s.message_id
                WHERE s.message_id=? AND s.conversation_id=? AND m.conversation_id=s.conversation_id
                AND m.role='assistant' AND m.message_type='proactive_text' ''',
                (event.message_id,event.conversation_id)).fetchone()
        if not row:
            return
        self.notified.add(event.message_id)  # failure is terminal; never retry a send
        if (event.message_id<=self.startup_watermark or not self.is_background()
                or not self.controller.user_settings.notifications_enabled or not self.tray_ready):
            return
        # Message delivery is independent from native alerts: fullscreen, active
        # input and night suppress the alert, never roll back or resend a message.
        check = getattr(runtime,'notification_allowed',None)
        if check is not None and not check():
            return
        try:
            self.tray.notify(event.conversation_id,event.message_id)
        except Exception:
            self.controller.desktop_status = '系统通知不可用；消息已保存在聊天记录。'

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.controller.close()
        finally:
            try:
                self.tray.close()
            except Exception:
                pass
