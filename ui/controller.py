"""ChatController：从 gui.py 迁出的全部非 UI 逻辑。

职责：
- 持有会话 / 请求 / 已选图片 / 用户设置等运行时状态（原模块级 global）；
- 以与原 gui.py 完全相同的线程模型执行请求：
    worker 线程 → queue.Queue → 主线程定时 poll()；
- 封装会话、记忆、情绪、关系、设置的读写，视图只调用本类，不直接 import 业务模块。

约束：
- 本模块不 import tkinter / customtkinter，可在离线测试中直接驱动；
- 不改变 ai / memory / llm / settings 的任何行为，只是搬运调用方式。

原 gui.py 中必须保留的隐藏行为（已逐条对应）：
1. 发送时固定本轮文字 Provider，worker 与后台分析都在 text_provider_scope 内执行；
2. 只有回复真正作为 assistant 消息写入数据库（且有用户文字）时才启动后台分析；
3. 错误文案 / 「已记住」提示不入库，仅通过事件交给视图临时展示；
4. 手动增删改记忆后调用 refresh_system_prompt()；
5. 后台分析任何异常都吞掉，不得杀死 worker；
6. 设置保存后 apply_text_settings 热切换，Vision 不受影响；
7. 连接检查结果带着 draft 回到主线程，由视图判断是否过期。
"""
from __future__ import annotations

from dataclasses import replace
import queue
import sqlite3
import threading
from pathlib import Path
from typing import Callable

from ai import (chat, prepare_reply, process_post_reply_tasks, prepare_post_reply_tasks,
                apply_post_reply_proposal, refresh_system_prompt, text_provider_scope)
from emotion import get_emotion
from llm import apply_text_settings, create_provider, get_default_provider
from llm.config import LLMConfig
from llm.ollama import OllamaProvider
from media import SUPPORTED_IMAGE_EXTENSIONS, validate_image
from memory import (create_conversation, delete_conversation, delete_memory,
                    get_or_create_current_conversation, list_conversations,
                    load_memories, load_message_records, load_message_records_since, load_messages,
                    rename_conversation, save_memory, update_memory)
from relationship import get_relationship
from settings import UserSettings, get_settings_service
from core.companion_state import CompanionState
from core.events import CompanionEvent, CompanionEventKind, EventLog
from core.proactive import ProactiveManager
from core.time_awareness import observe
from time_context import local_now

from .models import (MEMORY_CATEGORY_LABELS, BackgroundEvent, ConnectionCheckEvent,
                     ConversationItem, MemoryItem, MessageItem, PollResult, ReplyEvent)

PROVIDER_LABELS: dict[str, str] = {"deepseek": "DeepSeek 云端", "ollama": "Ollama 本地"}
PROVIDER_BY_LABEL: dict[str, str] = {v: k for k, v in PROVIDER_LABELS.items()}
MODEL_DISPLAY_NAMES: dict[str, str] = {"deepseek": "DeepSeek Flash", "ollama": "Ollama"}
RELATIONSHIP_STAGE_LABELS: dict[str, str] = {"new": "刚认识", "familiar": "熟悉", "close": "亲近"}
GREETING_TEXT = "你好呀。"
MEMORY_SAVED_TEMPLATE = "[已记住或更新：{}]"
REQUEST_FAILED_PREFIX = "处理消息失败："
POLL_INTERVAL_MS = 50


def provider_label(settings: UserSettings) -> str:
    return PROVIDER_LABELS.get(settings.text_provider, PROVIDER_LABELS["deepseek"])


from core.worker_budget import WorkerBudget, WorkerCapacityError

from core.worker_mailbox import CloseableQueue as _CloseableQueue


class ChatController:
    """聊天 / 会话 / 记忆 / 设置的非 UI 控制器。所有公开方法只能在主线程调用。"""

    def __init__(self, *, thread_factory: Callable[..., threading.Thread] | None = None):
        self.closed = False
        self.worker_budget = WorkerBudget(limit=4)
        self.desktop_status = ""
        self.proactive_runtime_error = ''
        self.proactive_feedback = ''
        self._thread_factory = thread_factory or (
            lambda **kw: threading.Thread(daemon=True, **kw))
        self._result_queue: "queue.Queue[ReplyEvent]" = _CloseableQueue()
        self._background_queue: "queue.Queue[BackgroundEvent]" = _CloseableQueue()
        self._connection_queue: "queue.Queue[ConnectionCheckEvent]" = _CloseableQueue()

        self.conversation_id: int = get_or_create_current_conversation()
        from core.presence import PresenceRepository
        self.presence = PresenceRepository()
        self.reply_epoch = 0
        self._reply_cancel = threading.Event()
        self._prepared_queue = _CloseableQueue()
        self._proposal_queue = _CloseableQueue()
        self._current_reply = None
        self._pending_analysis = None
        self.request_in_progress: bool = False
        self.selected_image_path: str | None = None

        self.settings_service = get_settings_service()
        self.user_settings: UserSettings = self.settings_service.load()
        apply_text_settings(self.user_settings)
        self.proactive_epoch = 0
        self.proactive_enabled = self.user_settings.proactive_enabled
        self.proactive_status = getattr(self.settings_service, "load_error", None) or "等待启动主动陪伴"
        self.events = EventLog()
        self.companion = CompanionState.capture(conversation_id=self.conversation_id)
        self.events.publish(CompanionEvent.create(CompanionEventKind.APP_START))

    # ------------------------------------------------------------------ #
    # Provider / 设置
    # ------------------------------------------------------------------ #
    @property
    def provider_label(self) -> str:
        return provider_label(self.user_settings)

    @property
    def model_display_name(self) -> str:
        """给低权重模型选择器用的短名称。"""
        if self.user_settings.text_provider == "ollama":
            return self.user_settings.ollama_model or MODEL_DISPLAY_NAMES["ollama"]
        return MODEL_DISPLAY_NAMES["deepseek"]

    @staticmethod
    def draft_settings(provider_key_or_label: str, ollama_model: str,
                       ollama_base_url: str) -> UserSettings:
        provider = PROVIDER_BY_LABEL.get(provider_key_or_label, provider_key_or_label)
        return UserSettings(
            text_provider=provider,
            ollama_model=ollama_model.strip(),
            ollama_base_url=ollama_base_url.strip(),
        )

    def save_settings(self, draft: UserSettings) -> UserSettings:
        """持久化并热切换文字 Provider；OSError / ValueError 原样抛给视图提示。"""
        self.invalidate_all(notify_reply=True)
        draft = replace(draft, proactive_enabled=self.proactive_enabled,
                        proactive_notice_seen=self.user_settings.proactive_notice_seen,
                        presence_enabled=self.user_settings.presence_enabled,
                        presence_shadow_mode=self.user_settings.presence_shadow_mode,
                        background_enabled=self.user_settings.background_enabled,
                        background_proactive_enabled=self.user_settings.background_proactive_enabled,
                        notifications_enabled=self.user_settings.notifications_enabled)
        saved = self.settings_service.save(draft)
        apply_text_settings(saved)
        self.user_settings = saved
        runtime = getattr(self, 'proactive_runtime', None)
        if runtime is not None:
            runtime.provider_fault = None
        return saved

    def set_background_settings(self, **changes):
        allowed = {'background_enabled','background_proactive_enabled','notifications_enabled'}
        if not changes.keys() <= allowed or any(type(v) is not bool for v in changes.values()):
            raise ValueError('invalid_background_settings')
        self.invalidate_proactive()
        # Disable before disk I/O. A failed save must never enable background work.
        self.user_settings = replace(self.user_settings,**{k:v for k,v in changes.items() if not v})
        saved = self.settings_service.save(replace(self.user_settings,**changes))
        self.user_settings = saved
        self.desktop_status = ''

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.worker_budget.close()
        try:
            self.invalidate_all()
        finally:
            self._current_reply = None
            self.request_in_progress = False
            runtime = getattr(self,'proactive_runtime',None)
            try:
                if runtime is not None:
                    runtime.close()
            finally:
                for source in (self._prepared_queue,self._proposal_queue,self._result_queue,
                               self._background_queue,self._connection_queue):
                    source.close()

    def invalidate_reply(self, *, notify=False):
        previous=self._current_reply
        self._pending_analysis = None
        self._reply_cancel.set()
        self.reply_epoch += 1
        # Detach immediately. A cancelled network worker may return much later;
        # its captured identity must not occupy the next context's send slot.
        self._current_reply = None
        self.request_in_progress = False
        if hasattr(self,'companion') and self.companion.current_activity == 'chatting':
            self.companion = self.companion.update(current_activity='idle')
        if notify and previous is not None:
            self._result_queue.put(ReplyEvent(previous[2],'已停止本次回复。',reply_epoch=self.reply_epoch))

    def invalidate_all(self, *, notify_reply=False):
        self.invalidate_reply(notify=notify_reply)
        self.invalidate_proactive()

    def invalidate_proactive(self):
        self.proactive_epoch += 1
        delivery = getattr(self, 'proactive_delivery', None)
        if delivery is not None and delivery.owner.handle is not None:
            delivery.invalidate()
        runtime = getattr(self, 'proactive_runtime', None)
        if runtime is not None and not runtime.closed:
            runtime.cancel_pending()

    def set_proactive_enabled(self, enabled):
        # Disable in memory BEFORE disk I/O, including on a failed save.
        self.proactive_enabled = False
        self.invalidate_proactive()
        self.companion = self.companion.update(proactive_enabled=False)
        delivery = getattr(self, 'proactive_delivery', None)
        if delivery is not None:
            # In-memory prohibition remains authoritative if the DB is busy.
            delivery.enabled = False
            try:
                delivery.set_enabled(False)
            except sqlite3.Error:
                pass
        try:
            saved = self.settings_service.save(replace(self.user_settings, proactive_enabled=bool(enabled)))
            self.user_settings = saved
            if enabled:
                self.presence.enable_proactive()
            if delivery is not None and enabled and saved.proactive_notice_seen:
                delivery.set_enabled(True)
        except (OSError, ValueError, sqlite3.Error):
            self.proactive_status = '关闭未能完整保存，当前保持关闭，请重试'
            runtime = getattr(self, 'proactive_runtime', None)
            if runtime is not None:
                runtime.status = self.proactive_status
            raise
        self.proactive_enabled = bool(enabled)
        self.companion = self.companion.update(proactive_enabled=bool(enabled))
        self.proactive_status = '等待合适的时机' if enabled else '已关闭主动陪伴'
        runtime = getattr(self, 'proactive_runtime', None)
        if runtime is not None:
            runtime.status = self.proactive_status

        if enabled and self.proactive_runtime_error and getattr(self,'_runtime_factory',None) is not None:
            self.retry_proactive_runtime()

    def clear_presence_boundaries(self):
        """Explicit user UI action, never inferred from model output."""
        self.invalidate_all()
        self.presence.resume(clear_boundaries=True)
        self.proactive_feedback = ('解除指令已保存；控制存储状态仍需重新启动检查。' if self.presence.failed
                                  else '已解除你设置的话题限制和暂停。')
        runtime = getattr(self,'proactive_runtime',None)
        if runtime is not None and not runtime.closed:
            runtime.next_tick = runtime.delivery.monotonic()

    def retry_proactive_runtime(self):
        runtime = getattr(self,'proactive_runtime',None)
        if runtime is not None and not runtime.closed:
            return runtime
        factory = getattr(self,'_runtime_factory',None)
        if factory is None:
            self.proactive_runtime_error = self.proactive_runtime_error or '主动运行时尚未启动，请重新打开 MyAI'
            self.proactive_status = self.proactive_runtime_error
            return None
        self.proactive_status = '正在启动主动陪伴'
        return factory()

    def set_presence_mode(self, enabled, *, shadow=True):
        """Explicit UI choice; enabling never bypasses the existing notice."""
        self.invalidate_proactive()
        saved = self.settings_service.save(replace(self.user_settings,
            presence_enabled=bool(enabled), presence_shadow_mode=bool(shadow)))
        self.user_settings = saved
        if not enabled:
            with self.presence.connection() as c:
                c.execute("UPDATE presence_onboarding SET state='cancelled' WHERE state='pending'")
        return saved

    def acknowledge_proactive_notice(self):
        saved = self.settings_service.save(replace(self.user_settings, proactive_notice_seen=True,
                                                   proactive_enabled=self.proactive_enabled))
        self.user_settings = saved
        runtime = getattr(self, 'proactive_runtime', None)
        if runtime is not None:
            runtime.sync_enabled()
            runtime.next_tick = runtime.delivery.monotonic()+runtime.loop.config.tick_seconds

    def worker_thread_factory(self, **kwargs):
        return self.worker_budget.thread(self._thread_factory, **kwargs)

    def check_connection(self, draft: UserSettings) -> None:
        """异步检查 Ollama；结果经 poll() 以 ConnectionCheckEvent 返回。"""
        if self.closed:
            return
        def worker():
            if self.closed:
                return
            try:
                provider = create_provider(LLMConfig.from_settings(draft))
                if not isinstance(provider, OllamaProvider):
                    raise ValueError("请先选择 Ollama 本地。")
                text = provider.check_status().message
            except Exception:
                text = "检查失败：请确认模型名和 Base URL。"
            if not self.closed:
                self._connection_queue.put(ConnectionCheckEvent(draft, text))

        try:
            self.worker_thread_factory(target=worker).start()
        except WorkerCapacityError:
            self._connection_queue.put(ConnectionCheckEvent(draft, '旧请求仍在收尾，请稍后重试连接检查。'))

    # ------------------------------------------------------------------ #
    # 会话
    # ------------------------------------------------------------------ #
    def conversations(self) -> list[ConversationItem]:
        return [
            ConversationItem(cid, title, created, updated, cid == self.conversation_id)
            for cid, title, created, updated in list_conversations()
        ]

    def switch_conversation(self, conversation_id: int) -> None:
        self.invalidate_all()
        self.conversation_id = int(conversation_id)
        self.clear_image()
        self._notify_conversation_opened()

    def _notify_conversation_opened(self):
        runtime = getattr(self,'proactive_runtime',None)
        opened = getattr(runtime,'conversation_opened',None)
        if runtime is not None and not runtime.closed and callable(opened):
            try:
                opened(self.conversation_id)
            except (sqlite3.Error,ValueError):
                self.proactive_status = '空聊天开场暂不可用，稍后重试；普通聊天仍可使用'

    def virtual_world_summary(self):
        runtime = getattr(self,'proactive_runtime',None)
        world = getattr(runtime,'world',None)
        if world is None:
            return '小悠的虚拟世界会在自主运行时启动后继续。'
        snap = world.snapshot()
        activity = next((row for row in snap['activities'] if row['status']=='active'), None)
        if activity:
            title = ('暂歇 · ' if activity.get('phase')=='waiting' else '正在 · ') + activity['title']
            event = next((e for e in reversed(snap['events']) if e['activity_id']==activity['id']), None)
            if event and activity.get('notebook'):
                detail=('笔记内容：'+event['note_content'] if event.get('note_content') else
                        '准备写入：'+activity.get('next_step',''))
                return '\n'.join(filter(None,(title,event['progress'],detail,event['thought'])))
            return '\n'.join(filter(None,(title,event['progress'],event['thought']))) if event else title
        latest = snap['events'][-1] if snap['events'] else None
        if latest and latest['kind']=='complete':
            with world.connection() as c:
                issue = c.execute("""SELECT t.status FROM autonomy_thought t
                    JOIN virtual_reading r ON r.activity_id=?
                    WHERE t.world_event=? AND t.attempts>0 AND t.status IN ('held','silent')
                    ORDER BY t.id DESC LIMIT 1""",(latest['activity_id'],latest['id'])).fetchone()
            if issue:
                return ('短文读完了，读后感尚未送达。' +
                        ('可以在聊天里问小悠。' if issue[0]=='silent' else '稍后会再试一次。'))
            return latest['progress']
        return '此刻休息中。'

    def new_conversation(self, title: str = "新对话") -> int:
        self.switch_conversation(create_conversation(title))
        return self.conversation_id

    def rename_conversation(self, conversation_id: int, title: str) -> bool:
        return rename_conversation(conversation_id, title)

    def delete_conversation(self, conversation_id: int) -> bool:
        """删除会话；若删的是当前会话，则切到最新的或新建一个。返回当前会话是否变化。"""
        self.invalidate_all()
        was_current = int(conversation_id) == self.conversation_id
        if delete_conversation(conversation_id) and was_current:
            remaining = list_conversations()
            self.switch_conversation(remaining[0][0] if remaining else create_conversation())
            return True
        return False

    # ------------------------------------------------------------------ #
    # 消息
    # ------------------------------------------------------------------ #
    def history(self, conversation_id: int | None = None,
                limit: int | None = None) -> list[MessageItem]:
        cid = self.conversation_id if conversation_id is None else conversation_id
        return [MessageItem.from_record(row) for row in load_message_records(cid, limit=limit)]

    def history_since(self, conversation_id, after_id):
        return [MessageItem.from_record(row) for row in load_message_records_since(conversation_id, after_id)]

    @staticmethod
    def greeting() -> MessageItem:
        return MessageItem.transient_assistant(GREETING_TEXT)

    def last_message_is_assistant(self, conversation_id: int | None = None) -> bool:
        cid = self.conversation_id if conversation_id is None else conversation_id
        rows = load_messages(cid)
        return bool(rows) and rows[-1][2] == "assistant"

    # ------------------------------------------------------------------ #
    # 图片
    # ------------------------------------------------------------------ #
    @staticmethod
    def image_file_patterns() -> str:
        return " ".join(f"*{ext}" for ext in sorted(SUPPORTED_IMAGE_EXTENSIONS))

    @staticmethod
    def validate_image_path(path_value: str | Path) -> Path:
        """只校验不记住；失败抛 ValueError / OSError（与原逻辑一致）。"""
        return validate_image(path_value)

    def set_image(self, path: str | Path) -> None:
        """视图完成预览生成后再调用，保证失败时不会残留半选中状态。"""
        self.invalidate_proactive()
        self.selected_image_path = str(path)

    def select_image(self, path_value: str | Path) -> Path:
        """校验并记住待发送图片。"""
        path = self.validate_image_path(path_value)
        self.set_image(path)
        return path

    def clear_image(self) -> None:
        if self.selected_image_path is not None:
            self.invalidate_proactive()
        self.selected_image_path = None

    # ------------------------------------------------------------------ #
    # 发送 / 轮询
    # ------------------------------------------------------------------ #
    def can_send(self, user_text: str) -> bool:
        from core.presence import classify
        return not self.closed and bool(user_text.strip() or self.selected_image_path) and (
            not self.request_in_progress or classify(user_text) is not None)

    def send(self, user_text: str) -> bool:
        """Controls remain available while a normal worker is running."""
        import uuid
        from memory import save_message
        from media import persist_image
        user_text = user_text.strip()
        if not self.can_send(user_text):
            return False
        from core.presence import classify
        if classify(user_text) is None and not self.worker_budget.available():
            self._result_queue.put(ReplyEvent(self.conversation_id,
                '旧请求仍在收尾，请稍后重试；输入和选图已保留。', reply_epoch=self.reply_epoch))
            return False
        was_pending = self.request_in_progress
        self.invalidate_all()  # Immediate in-memory barrier, before disk I/O.
        image_path = self.selected_image_path
        self.clear_image()
        try:
            event_id = uuid.uuid4().hex
            control = self.presence.accept(user_text,event_id=event_id)
            from time_context import default_time_service
            temporal = default_time_service.capture(self.conversation_id)
            stored_image = persist_image(image_path) if image_path else None
            source_id = save_message(self.conversation_id, 'user', user_text, stored_image)
            if source_id is None:
                raise ValueError('user_message_not_saved')
            self.presence.record_topic_input(source_id,event_id=event_id)
        except Exception:
            self.presence.failed = True
            self._result_queue.put(ReplyEvent(self.conversation_id, '已停止本次回复；控制未能保存，请重试。',reply_epoch=self.reply_epoch))
            return True
        self._note_user_message()
        runtime = getattr(self,'proactive_runtime',None)
        if runtime is not None and callable(getattr(runtime,'user_message_saved',None)):
            try:
                runtime.user_message_saved()
            except (sqlite3.Error,ValueError):
                self.proactive_status = '定时交流未能登记，请检查主动运行状态；普通回复继续'
        if control or not self.presence.can_generate(source_id):
            self._current_reply = None
            self._result_queue.put(ReplyEvent(self.conversation_id,
                ('已解除这次暂停。' if control.kind=='resume_pause' else
                 '好，我先安静一会儿。' if control.kind in ('mute','mute_today','busy') else
                 '好，已停止本次回复。') if control else '这个话题的边界仍然有效，本次先不展开。',reply_epoch=self.reply_epoch))
            return True
        if was_pending:
            return False
        from llm import get_text_provider_version
        provider = get_default_provider()
        self._reply_cancel = threading.Event()
        context = (uuid.uuid4().hex, source_id, self.conversation_id, self.reply_epoch,
                   self.presence.revision(), provider, get_text_provider_version(), temporal,
                   getattr(provider,"config",None), self._reply_cancel, self.presence.reply_policy(source_id))
        self._current_reply = context
        self.request_in_progress = True
        try:
            self.worker_thread_factory(target=self._ask_ai, args=(context,)).start()
        except Exception:
            self.invalidate_reply(notify=True)
        return True

    def _ask_ai(self, context):
        if self.closed:
            return
        try:
            if context[9].is_set():
                return
            with text_provider_scope(context[5], cancelled=context[9]):
                reply = prepare_reply(context[2], context[4], context[7], context[10])
            if not self.closed and not context[9].is_set():
                self._prepared_queue.put((context, reply, None))
        except Exception as exc:
            if self.closed or context[9].is_set():
                return
            from ai import ReplyQualityError
            if isinstance(exc,ReplyQualityError):
                self._prepared_queue.put((context,'',str(exc)))
                return
            from llm.diagnostics import report_error
            if not self.closed:
                self._prepared_queue.put((context, '', REQUEST_FAILED_PREFIX + report_error(exc)))

    def _commit_prepared(self):
        from llm import get_text_provider_version
        while True:
            try:
                context, reply, error = self._prepared_queue.get_nowait()
            except queue.Empty:
                break
            if context != self._current_reply:
                continue
            self._current_reply = None
            current = (context[2] == self.conversation_id and context[3] == self.reply_epoch
                       and context[5] is get_default_provider()
                       and context[6] == get_text_provider_version()
                       and context[8] == getattr(context[5],"config",None))
            from core.presence import PreparedReply
            proof = reply if isinstance(reply,PreparedReply) else None
            reply = proof.text if proof else reply
            mid = None
            if current and not error:
                try:
                    mid = self.presence.commit_reply(context[0],context[1],context[2],reply,context[4],proof=proof)
                except Exception:
                    # Reconcile an uncertain ordinary commit by its exact receipt.
                    try:
                        with self.presence.connection() as conn:
                            row = conn.execute('SELECT message_id FROM presence_reply WHERE request_id=?',(context[0],)).fetchone()
                            mid = row[0] if row else None
                    except Exception:
                        self.presence.failed = True
            self._result_queue.put(ReplyEvent(context[2], reply if mid else
                (error if current and error else '已停止本次回复。'), None, mid is not None,context[3]))
            if mid:
                with self.presence.connection() as conn:
                    row = conn.execute("SELECT content FROM messages WHERE id=? AND role='user'",(context[1],)).fetchone()
                if row and row[0]:
                    self._pending_analysis = (context,mid,row[0],reply)
        self._retry_analysis()

    def _retry_analysis(self):
        # One current-generation intent, not a worker queue or durable backlog.
        pending = self._pending_analysis
        if pending is None:
            return
        from llm import get_text_provider_version
        context, mid, user_text, reply = pending
        if (self.closed or context[9].is_set() or context[2] != self.conversation_id
                or context[3] != self.reply_epoch or context[5] is not get_default_provider()
                or context[6] != get_text_provider_version()
                or context[8] != getattr(context[5], 'config', None)):
            self._pending_analysis = None
            return
        if not self.worker_budget.available():
            return
        try:
            with self.presence.connection() as conn:
                receipt = conn.execute('SELECT 1 FROM presence_reply r JOIN messages m ON m.id=r.message_id JOIN messages u ON u.id=r.source_message_id WHERE r.request_id=? AND r.message_id=?',
                                       (context[0],mid)).fetchone()
                if not receipt or not self.presence.ordinary_allowed(conn,context[4],context[1]):
                    self._pending_analysis = None
                    return
        except sqlite3.Error:
            # Keep only this validated generation's intent during DB contention.
            return
        self._pending_analysis = None
        try:
            self.worker_thread_factory(target=self._prepare_analysis, args=pending).start()
        except WorkerCapacityError:
            self._pending_analysis = pending
        except Exception:
            # Actual start/model failures retain the existing no-retry policy.
            pass

    def _prepare_analysis(self, context, mid, user_text, reply):
        try:
            if context[9].is_set():
                return
            with text_provider_scope(context[5]):
                proposal = prepare_post_reply_tasks(user_text,reply,context[2])
            if not self.closed and not context[9].is_set():
                self._proposal_queue.put((context,mid,user_text,proposal))
        except Exception:
            pass

    def _apply_analysis(self):
        from llm import get_text_provider_version
        while True:
            try:
                context, mid, user_text, proposal = self._proposal_queue.get_nowait()
            except queue.Empty:
                break
            if (context[3] != self.reply_epoch or context[5] is not get_default_provider()
                    or context[6] != get_text_provider_version()
                    or context[8] != getattr(context[5],"config",None)):
                continue
            try:
                with self.presence.connection() as conn:
                    conn.execute('BEGIN IMMEDIATE')
                    receipt = conn.execute('SELECT 1 FROM presence_reply r JOIN messages m ON m.id=r.message_id JOIN messages u ON u.id=r.source_message_id WHERE r.request_id=? AND r.message_id=?',
                                           (context[0],mid)).fetchone()
                    if not receipt or not self.presence.ordinary_allowed(conn,context[4],context[1]):
                        continue
                    # Topic feedback is never a relationship/emotion penalty.
                    if isinstance(proposal,dict) and conn.execute(
                            'SELECT 1 FROM presence_topic_feedback WHERE source_id=?',
                            (context[1],)).fetchone():
                        proposal = {key:value for key,value in proposal.items() if key!='state'}
                    # Reserve at most once before optional multi-table legacy writes.
                    if not conn.execute('INSERT OR IGNORE INTO presence_analysis VALUES(?)',(context[0],)).rowcount:
                        continue
                saved,title = apply_post_reply_proposal(proposal,user_text,context[2])
                self._background_queue.put(BackgroundEvent(context[2],saved,title))
            except Exception:
                pass

    def poll(self) -> PollResult:
        """主线程定时调用；取出全部事件并更新 request_in_progress。"""
        if self.closed:
            return PollResult()
        self._commit_prepared()
        self._apply_analysis()
        result = PollResult()
        for source, bucket in ((self._result_queue, result.replies),
                               (self._background_queue, result.background),
                               (self._connection_queue, result.connection_checks)):
            try:
                while True:
                    event=source.get_nowait()
                    epoch=getattr(event,'reply_epoch',None)
                    if source is self._result_queue and epoch is not None and epoch!=self.reply_epoch:
                        continue
                    bucket.append(event)
            except queue.Empty:
                pass
        if result.replies and self._current_reply is None:
            self.request_in_progress = False
            if self.companion.current_activity == "chatting":
                self.companion = self.companion.update(current_activity="idle")
        return result

    # ------------------------------------------------------------------ #
    # 记忆
    # ------------------------------------------------------------------ #
    def memories(self) -> list[MemoryItem]:
        return [
            MemoryItem(mid, content, category,
                       MEMORY_CATEGORY_LABELS.get(category, "其他"), created, updated)
            for mid, content, category, created, updated in load_memories()
        ]

    def add_memory(self, content: str, category: str = "other") -> bool:
        if save_memory(content, category):
            refresh_system_prompt()
            self._note_memory("add")
            return True
        return False

    def update_memory(self, memory_id: int, content: str, category: str = "other") -> bool:
        if update_memory(memory_id, content, category):
            refresh_system_prompt()
            self._note_memory("update")
            return True
        return False

    def delete_memory(self, memory_id: int) -> bool:
        if delete_memory(memory_id):
            refresh_system_prompt()
            self._note_memory("delete")
            return True
        return False

    # ------------------------------------------------------------------ #
    # 角色状态（调试）
    # ------------------------------------------------------------------ #
    @staticmethod
    def emotion_state() -> dict:
        return get_emotion()

    @staticmethod
    def relationship_state() -> dict:
        state = dict(get_relationship())
        state["stage_label"] = RELATIONSHIP_STAGE_LABELS.get(state.get("stage"), state.get("stage"))
        return state

    def companion_snapshot(self) -> dict:
        """给侧栏或以后的陪伴状态读。不改界面布局。"""
        return self.companion.save()

    def proactive_decision(self):
        """只返回要不要开口的建议，不发送。"""
        return ProactiveManager().decide(self.companion, observe(self.conversation_id))

    def _note_user_message(self) -> None:
        now = local_now()
        self.companion = self.companion.update(
            last_interaction_time=now, current_activity="chatting", user_presence="present")
        self.events.publish(CompanionEvent.create(
            CompanionEventKind.USER_MESSAGE,
            {"conversation_id": self.conversation_id}, created_at=now))

    def _note_memory(self, action: str) -> None:
        self.invalidate_all()
        self.events.publish(CompanionEvent.create(
            CompanionEventKind.MEMORY_UPDATED, {"action": action}))


__all__ = [
    "ChatController", "provider_label", "PROVIDER_LABELS", "PROVIDER_BY_LABEL",
    "RELATIONSHIP_STAGE_LABELS", "GREETING_TEXT", "MEMORY_SAVED_TEMPLATE",
    "REQUEST_FAILED_PREFIX", "POLL_INTERVAL_MS",
]
