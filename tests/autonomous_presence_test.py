"""Phase 2 behavioral acceptance: synthetic data, clocks, model and native UI."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

import memory
from core.active_companion import UIState
from core.autonomous_presence import AutonomousPresence, event_schedule, reminder_time, interruption
from core.autonomous_runtime import AutonomousCompanion
from core.proactive_delivery import DeliveryService, DeliveryBlocked, UnknownCommit
from core.presence import PresenceRepository
from settings import UserSettings
from ui.controller import ChatController
from user_activity import ActivityState


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,10,20,10,tzinfo=timezone.utc)

    def test_semantic_event_delays_are_different(self):
        for text,minutes in [('我去洗个澡',30),('我去吃饭',45),('我去复习',90),('我要写代码',75),('等会接着聊',20)]:
            with self.subTest(text=text):
                result = event_schedule(text,self.now)
                self.assertEqual((result[1]-self.now).total_seconds(),minutes*60)

    def test_sleep_follows_next_day(self):
        result = event_schedule('晚安，我去睡觉了',self.now)
        self.assertEqual(result[1].day,21)
        self.assertEqual(result[1].hour,9)

    def test_explicit_relative_reminder(self):
        self.assertEqual(reminder_time('30分钟后提醒我喝水',self.now),self.now+timedelta(minutes=30))

    def test_explicit_absolute_reminder(self):
        self.assertEqual(reminder_time('明天 08:30 提醒我出门',self.now),self.now.replace(day=21,hour=8,minute=30))

    def test_ambiguous_or_past_reminder_is_not_scheduled(self):
        for text in ('晚上8点提醒我','过会提醒我','今天08:30提醒我','半小时后提醒我','不要提醒我',
                     '不要在30分钟后提醒我','他说30分钟后提醒我','我提醒你30分钟后出门'):
            self.assertIsNone(reminder_time(text,self.now),text)

    def test_explicit_busy_never_becomes_followup(self):
        self.assertIsNone(event_schedule('我去复习，两个小时别打扰我',self.now))

    def test_negations_quotes_and_questions_do_not_become_events(self):
        for text in ('我不去洗澡了','写代码是什么','他说我去吃饭了','举个例子，我去复习'):
            self.assertIsNone(event_schedule(text,self.now),text)

    def test_explicit_activity_duration_changes_followup(self):
        result=event_schedule('我要复习两小时',self.now)
        self.assertEqual(result[1],self.now+timedelta(hours=2))

    def test_fullscreen_changes_alert_not_presence(self):
        state = ActivityState(2,None,'pid:1',True,True,True)
        info = interruption(state,True,hour=12)
        self.assertFalse(info.notify); self.assertFalse(info.away)

    def test_night_suppresses_alert(self):
        self.assertFalse(interruption(ActivityState(120,None,'pid:1',False,False,True),False,hour=23).notify)

    def test_inactive_computer_is_away(self):
        self.assertTrue(interruption(ActivityState(1800,None,'pid:1',False,False,True),False,hour=12).away)

    def test_unknown_sensor_never_claims_observation_or_allows_alert(self):
        info = interruption(ActivityState(),None,hour=12)
        self.assertFalse(info.notify); self.assertFalse(info.away)


class Jobs:
    def __init__(self): self.jobs=[]
    def __call__(self,target,**kw):
        return type('Job',(),{'start':lambda _:self.jobs.append(target)})()
    def run(self): self.jobs.pop(0)()


class Model:
    config = None
    def __init__(self): self.calls=[]; self.outputs=0; self.silent=False; self.deny=False
    def chat(self,messages,**kw):
        self.calls.append(messages)
        if '虚拟世界计划验证器' in messages[0]['content']:
            return json.dumps({'decision':'DENY' if self.deny else 'ALLOW'})
        if '虚拟世界规划器' in messages[0]['content']:
            snapshot=json.loads(messages[0]['content'].split('【虚拟世界的已记录事实】')[1].split('【用户明确的边界】')[0])
            active=next((r for r in snapshot['activities'] if r['status']=='active'),None)
            progress=('在虚拟笔记里试了一个新的节奏组合' if not active else '给旋律插入一段留白并标记了停顿的位置')
            thought=('疏密不均的节奏也许更像雨滴' if not active else '没有声音的部分也会让下一拍更有期待')
            return json.dumps(dict(action='continue' if active else 'start',activity_id=active['id'] if active else None,
                title='构思一段雨声旋律',topic='旋律',place='虚拟房间的书桌',purpose='想试试雨声和节奏的关系',
                progress=progress,thought=thought,step_taken=active.get('next_step','给旋律插入一段留白') if active else '试一个新的节奏组合',outcome='progressed',next_step='给旋律插入一段留白' if not active else '把旋律草稿收进笔记',done_when=active['done_when'] if active else '旋律草稿完成并收进笔记',
                question='你喜欢整齐的节奏还是自由的节奏？',interest=dict(label='节奏设计',preference=.6,reason='喜欢变化的节奏'),
                next_minutes=30,share=not self.silent),ensure_ascii=False)
        if '验证器' in messages[0]['content']:
            return json.dumps(dict(decision='DENY' if self.deny else 'ALLOW',topic_ids=[],boundary_ids=[],evidence='synthetic'))
        if '【小悠自己的本次新记录】' in messages[0]['content']:
            facts,_=json.JSONDecoder().raw_decode(messages[0]['content'].split('【小悠自己的本次新记录】',1)[1])
            self.outputs+=1
            return json.dumps(dict(send=not self.silent,text=f"我{facts['progress']}。{facts['thought']}。"),ensure_ascii=False)
        self.outputs+=1
        # Distinct strings exercise duplicate checks rather than bypass them.
        texts = ['初次见面，你想先从什么聊起？','最近有哪首歌让你印象深刻？','你更喜欢故事开放的结尾吗？',
                 '甜点如果只选一种口味，你会选什么？','突然好奇，你最初为何想制作这个程序？',
                 '要不要聊聊最近让你觉得有趣的一件事？','你觉得有趣的游戏需要怎样的规则？',
                 '提醒一下，你之前说这个时间准备出门。','刚才提到的事情，后来有什么新进展？',
                 '如果能给一个虚拟角色选爱好，你会怎么选？','我在想，安静相处是不是也挺舒服？']
        return json.dumps(dict(send=not self.silent,text=texts[(self.outputs-1)%len(texts)]),ensure_ascii=False)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        with memory.database_connection() as c:
            for table in ('autonomy_receipt','autonomy_thought','autonomy_state','virtual_interest','virtual_event',
                          'virtual_activity','virtual_world_state','proactive_fault','proactive_quota',
                          'proactive_sent','proactive_control','pending_actions','conversations','memories'):
                if c.execute("SELECT 1 FROM sqlite_master WHERE name=?",(table,)).fetchone(): c.execute('DELETE FROM '+table)
            for row in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'presence_%'").fetchall():
                c.execute('DROP TABLE "'+row[0]+'"')
        self.jobs=Jobs()
        self.controller=ChatController(thread_factory=self.jobs)
        self.controller.user_settings=replace(self.controller.user_settings,proactive_enabled=True,proactive_notice_seen=True,
                                             presence_enabled=True,presence_shadow_mode=False)
        self.controller.proactive_enabled=True
        self.cid=self.controller.conversation_id
        self.wall=datetime(2026,10,20,10,tzinfo=datetime.now().astimezone().tzinfo)
        self.mono=10000
        self.delivery=DeliveryService(memory.DB_PATH,'UTC',utc=lambda:self.wall,monotonic=lambda:self.mono,dynamic=True)
        self.model=Model(); self.selected=self.model
        self.ui=UIState('',True)
        self.activity_state=ActivityState(120,None,'pid:9',False,False,True)
        self.full=False
        activity=type('Activity',(),{'read':lambda _,now:self.activity_state})()
        full=type('Full',(),{'read':lambda _:self.full})()
        self.runtime=AutonomousCompanion(self.controller,self.delivery,lambda:self.ui,activity,full,
            provider_getter=lambda:self.selected,thread_factory=self.jobs)
        self.addCleanup(lambda:self.runtime.close() if not self.runtime.closed else None)

    def advance(self,seconds):
        # Simulate an awake application's heartbeat, not an OS suspend.
        while seconds:
            n=min(seconds,20);self.wall+=timedelta(seconds=n);self.mono+=n;seconds-=n
            self.delivery.heartbeat()

    def user(self,text):
        self.controller.invalidate_proactive()
        self.controller.presence.accept(text)
        mid=memory.save_message(self.cid,'user',text)
        with memory.database_connection() as c:c.execute('UPDATE messages SET created_at=? WHERE id=?',(self.wall.isoformat(),mid))
        return mid

    def sent(self):
        with memory.database_connection() as c:return c.execute('SELECT COUNT(*) FROM proactive_sent').fetchone()[0]

    def start(self):
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.inflight,self.runtime.status)
        return self.runtime.inflight

    def finish(self):
        self.jobs.run();self.runtime.pump()

    def test_first_meeting_is_generated_without_fake_user(self):
        self.start();self.assertEqual(self.sent(),0);self.finish()
        self.assertEqual(self.sent(),1)
        with memory.database_connection() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM messages WHERE role='user'").fetchone()[0],0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM autonomy_receipt').fetchone()[0],1)
        self.assertIn('第一次见面',self.model.calls[0][0]['content'])

    def test_preview_continues_local_state_without_api_or_send(self):
        self.controller.user_settings=replace(self.controller.user_settings,presence_shadow_mode=True)
        self.runtime.evaluate();self.advance(600);self.runtime.evaluate()
        self.assertFalse(self.jobs.jobs);self.assertEqual(self.model.calls,[]);self.assertEqual(self.sent(),0)
        self.assertGreater(self.runtime.autonomy.snapshot(self.cid)['state']['drive'],.55)

    def test_no_notice_no_api(self):
        self.controller.user_settings=replace(self.controller.user_settings,proactive_notice_seen=False)
        self.runtime.evaluate();self.assertFalse(self.jobs.jobs)
        self.assertEqual(self.runtime.status_info.code,'notice')

    def test_global_off_stops_send_but_not_local_tick(self):
        self.controller.set_proactive_enabled(False)
        self.runtime.evaluate();self.assertFalse(self.jobs.jobs)
        self.assertTrue(self.runtime.autonomy.snapshot(self.cid)['state'])

    def test_autonomy_switch_off_stops_generation(self):
        self.controller.user_settings=replace(self.controller.user_settings,presence_enabled=False)
        self.runtime.evaluate();self.assertFalse(self.jobs.jobs)

    def test_first_meeting_can_send_at_night_without_alert(self):
        self.wall=self.wall.replace(hour=23);self.delivery.previous=None
        self.start();self.finish();self.assertEqual(self.sent(),1)
        self.assertFalse(self.runtime.notification_allowed())

    def test_fullscreen_and_active_other_app_can_receive_message(self):
        self.full=True;self.activity_state=ActivityState(1,None,'pid:other',True,True,True)
        self.start();self.finish();self.assertEqual(self.sent(),1)
        self.assertFalse(self.runtime.notification_allowed())

    def test_away_defers_until_return(self):
        self.activity_state=ActivityState(1800,None,'pid:other',False,False,True)
        self.runtime.evaluate();self.assertIsNone(self.runtime.inflight)
        if self.jobs.jobs:self.finish()
        self.assertEqual(self.sent(),0)
        self.activity_state=ActivityState(1,None,'pid:other',True,True,True)
        self.start();self.finish();self.assertEqual(self.sent(),1)

    def test_background_runtime_sends_without_window(self):
        self.ui=UIState('',False,True)
        self.start();self.finish();self.assertEqual(self.sent(),1)

    def test_background_permission_off_blocks_hidden_send(self):
        self.ui=UIState('',False,True)
        self.controller.user_settings=replace(self.controller.user_settings,background_proactive_enabled=False)
        self.runtime.evaluate();self.assertFalse(self.jobs.jobs)

    def test_draft_and_normal_reply_delay_generation(self):
        self.ui=UIState('正在输入',True)
        self.runtime.evaluate();self.assertFalse(self.jobs.jobs)
        self.ui=UIState('',True);self.controller.request_in_progress=True
        self.runtime.evaluate();self.assertFalse(self.jobs.jobs)

    def test_no_global_sixty_minute_wait_for_reminder(self):
        self.start();self.finish()
        self.user('5分钟后提醒我出门');self.runtime.evaluate();self.advance(301)
        request=self.start();self.assertGreater(request.thought_id,0)
        self.finish();self.assertEqual(self.sent(),2)

    def test_event_waits_for_its_semantic_due_time(self):
        mid=self.user('我去洗个澡');self.runtime.evaluate()
        self.assertFalse(self.jobs.jobs)
        with memory.database_connection() as c:
            row=c.execute('SELECT * FROM autonomy_thought WHERE source=?',(mid,)).fetchone()
            self.assertEqual(row['due'],(self.wall+timedelta(minutes=30)).timestamp())
        self.advance(1801);self.start();self.finish();self.assertEqual(self.sent(),1)

    def test_user_busy_control_survives_repository_restart(self):
        self.user('我现在要写作业，两个小时别打扰我')
        self.runtime.evaluate();self.assertFalse(self.jobs.jobs)
        repo=PresenceRepository(now=lambda:self.wall.timestamp())
        with repo.connection() as c:self.assertEqual(repo.control_block_reason(c,self.wall.timestamp())[0],'mute')

    def test_today_mute_has_end_of_day_deadline(self):
        self.user('今天别主动找我')
        with self.controller.presence.connection() as c:
            reason,until=self.controller.presence.control_block_reason(c,self.wall.timestamp())
        self.assertEqual(reason,'mute');self.assertEqual(datetime.fromtimestamp(until).hour,0)
        self.assertLess(until-self.wall.timestamp(),86401)

    def test_new_user_input_invalidates_generated_body(self):
        self.start();self.jobs.run();self.user('你好，先聊别的')
        self.runtime.pump();self.assertEqual(self.sent(),0)

    def test_new_boundary_invalidates_body_before_commit(self):
        self.start();self.jobs.run();self.controller.presence.accept('以后不要说蛋糕')
        self.runtime.pump();self.assertEqual(self.sent(),0)

    def test_provider_switch_invalidates_generated_body(self):
        self.start();self.jobs.run();self.selected=Model()
        self.runtime.pump();self.assertEqual(self.sent(),0)

    def test_deleted_source_cancels_its_thought_and_prepared_reply(self):
        mid=self.user('5分钟后提醒我出门');self.runtime.evaluate();self.advance(301);self.start();self.jobs.run()
        with memory.database_connection() as c:c.execute('DELETE FROM messages WHERE id=?',(mid,))
        self.runtime.pump();self.assertEqual(self.sent(),0)
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM autonomy_thought WHERE source=?',(mid,)).fetchone()[0],0)

    def test_deleted_conversation_leaves_no_local_thought_text(self):
        self.runtime.evaluate()
        with memory.database_connection() as c:c.execute('DELETE FROM conversations WHERE id=?',(self.cid,))
        self.jobs.run();self.runtime.pump();self.assertEqual(self.sent(),0)
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM autonomy_thought').fetchone()[0],0)

    def test_policy_denial_never_consumes_motivation_or_sends(self):
        self.model.deny=True;self.start();self.finish();self.assertEqual(self.sent(),0)
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM autonomy_receipt').fetchone()[0],0)

    def test_silent_generation_has_backoff_not_tick_api_loop(self):
        # Ordinary ideas may stay private; an invited opener is a different
        # contract and a declined invitation gets a bounded short retry.
        self.user('我喜欢音乐');self.runtime.evaluate();self.advance(1801)
        self.model.silent=True;self.start();self.finish();count=len(self.model.calls)
        for _ in range(5):self.advance(30);self.runtime.evaluate()
        self.assertEqual(len(self.model.calls),count);self.assertFalse(self.jobs.jobs)

    def test_late_worker_after_exit_cannot_send(self):
        self.start();self.runtime.close();self.jobs.run();self.runtime.pump();self.assertEqual(self.sent(),0)

    def test_two_unanswered_messages_wait_for_real_user_not_ui_receipt(self):
        self.start();self.finish()
        for _ in range(8*60):
            self.advance(60);self.runtime.evaluate()
            if self.jobs.jobs:self.finish()
            if self.sent()==2:break
        self.assertEqual(self.sent(),2,self.runtime.status)
        for mid in list(self.runtime.notifications):self.runtime.acknowledge(mid)
        self.advance(3600);self.runtime.evaluate()
        # Her private fictional life may continue; no public expression starts.
        self.assertIsNone(self.runtime.inflight)
        if self.jobs.jobs:self.finish()
        self.assertEqual(self.sent(),2)
        self.assertEqual(self.runtime.autonomy.snapshot(self.cid)['unanswered'],2)
        self.user('回来啦，聊聊音乐吧');self.runtime.evaluate()
        self.assertEqual(self.runtime.autonomy.snapshot(self.cid)['unanswered'],0)

    def test_ninth_daily_message_allowed_after_real_responses(self):
        for index in range(9):
            self.user('25分钟后提醒我出门');self.runtime.evaluate();self.advance(1501)
            self.start();self.finish()
            self.assertEqual(self.sent(),index+1,self.runtime.status)
        self.assertEqual(self.sent(),9)

    def test_dynamic_ledger_detects_corruption(self):
        self.start();self.finish()
        with memory.database_connection() as c:c.execute('DELETE FROM proactive_quota')
        with self.assertRaises(DeliveryBlocked):self.delivery.preflight()
        self.assertIn('integrity',self.delivery.blocked)

    def test_commit_fault_rolls_back_thought_and_body_together(self):
        request=self.start();self.jobs.run();result=self.runtime.queue.get_nowait()
        with self.assertRaises(RuntimeError):
            self.delivery.commit(request.ticket,result.text,final_review=lambda:True,
                validate=lambda c:self.runtime._validate(c,request,result.text,result.proof),
                fault=lambda point:(_ for _ in ()).throw(RuntimeError('synthetic')) if point=='ledger' else None)
        self.assertEqual(self.sent(),0)
        with memory.database_connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM autonomy_receipt').fetchone()[0],0)
            self.assertNotEqual(c.execute('SELECT status FROM autonomy_thought WHERE id=?',(request.thought_id,)).fetchone()[0],'sent')

    def test_unknown_commit_reconciles_without_new_body(self):
        request=self.start();self.jobs.run();result=self.runtime.queue.get_nowait()
        with self.assertRaises(UnknownCommit):
            self.delivery.commit(request.ticket,result.text,final_review=lambda:True,
                validate=lambda c:self.runtime._validate(c,request,result.text,result.proof),
                fault=lambda point:(_ for _ in ()).throw(RuntimeError('synthetic')) if point=='after_commit' else None)
        self.assertEqual(self.sent(),1)
        self.runtime.inflight=None;self.runtime.reconcile_delivery()
        self.assertEqual(self.sent(),1)
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM autonomy_receipt').fetchone()[0],1)

    def test_persistent_state_and_thoughts_survive_reconstruction(self):
        self.controller.user_settings=replace(self.controller.user_settings,presence_shadow_mode=True)
        self.runtime.evaluate();before=self.runtime.autonomy.snapshot(self.cid)
        again=AutonomousPresence(self.controller.presence.connection).snapshot(self.cid)
        self.assertEqual(before,again)

    def test_repeated_real_responses_increase_receptiveness(self):
        self.start();self.finish()
        after_send=self.runtime.autonomy.snapshot(self.cid)['state']['receptivity']
        self.user('我也想聊聊音乐');self.runtime.evaluate()
        after_reply=self.runtime.autonomy.snapshot(self.cid)['state']['receptivity']
        self.assertGreater(after_reply,after_send)

    def test_ordinary_reply_context_knows_recent_intentions(self):
        self.controller.user_settings=replace(self.controller.user_settings,presence_shadow_mode=True)
        self.runtime.evaluate()
        from context import default_context_builder
        prompt=default_context_builder.build_messages(self.cid)[0]['content']
        self.assertIn('近期交流意向',prompt);self.assertIn('初次见面',prompt)
        self.assertNotIn('FIRST_MEETING',prompt)

    def test_new_defaults_enable_real_autonomy_but_require_notice(self):
        settings=UserSettings();self.assertTrue(settings.presence_enabled)
        self.assertFalse(settings.presence_shadow_mode);self.assertFalse(settings.proactive_notice_seen)

    def test_empty_autonomous_chat_does_not_show_old_canned_greeting(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ui.chat_view import ChatPage
        page=SimpleNamespace(controller=self.controller,_transients={},_clear_list=Mock(),
            _ensure_older_button=Mock(),_append=Mock(),_refresh_title=Mock(),_scroll_to_end=Mock())
        ChatPage.render_current_conversation(page)
        page._append.assert_not_called()
        self.controller.user_settings=replace(self.controller.user_settings,presence_enabled=False)
        ChatPage.render_current_conversation(page)
        page._append.assert_called_once()

    def test_edited_source_rejects_old_motivation_before_model_call(self):
        mid=self.user('5分钟后提醒我出门');self.runtime.evaluate();self.advance(301)
        with memory.database_connection() as c:c.execute('UPDATE messages SET content=? WHERE id=?',('不再是原来的安排',mid))
        self.runtime.evaluate();self.assertFalse(self.jobs.jobs);self.assertEqual(self.sent(),0)

    def test_native_notification_is_suppressed_but_committed_history_survives(self):
        from background_lifecycle_test import FakeApp,FakeTray
        from core.desktop_lifecycle import DesktopLifecycle
        app=FakeApp();app.background=True;tray=FakeTray(lambda *a:None)
        desktop=DesktopLifecycle(app,self.controller,tray_factory=lambda callback:tray)
        self.addCleanup(desktop.close)
        self.full=True;self.ui=UIState('',False,True)
        self.start();self.finish()
        event=next(iter(self.runtime.notifications.values()))
        desktop.committed(event,self.runtime);desktop.committed(event,self.runtime)
        self.assertEqual(tray.notices,[]);self.assertEqual(self.sent(),1)

    def test_saved_explicit_preview_and_disabled_choices_are_preserved(self):
        s=UserSettings.from_mapping(dict(presence_enabled=False,presence_shadow_mode=True),UserSettings())
        self.assertFalse(s.presence_enabled);self.assertTrue(s.presence_shadow_mode)

    def test_reminder_survives_switch_and_targets_original_conversation(self):
        original=self.cid
        self.user('5分钟后提醒我出门')
        self.controller.new_conversation()
        self.runtime.evaluate();self.advance(301)
        request=self.start();self.assertEqual(request.ticket.conversation_id,original)
        self.finish();self.assertEqual(self.sent(),1)

    def test_switch_during_generation_invalidates_that_expression(self):
        self.start();self.jobs.run();self.controller.new_conversation()
        self.runtime.pump();self.assertEqual(self.sent(),0)


if __name__=='__main__':unittest.main()
