"""Offline disconnection/restart regressions with synthetic state only."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
import json
import threading
import unittest

import memory
import autonomous_presence_test as f
import virtual_world_test as w
import life_continuity_test as life
from core.virtual_world import WorldTask, generate_plan
from core.proactive_generation import generate
from llm.diagnostics import ProviderCallError


class RestartDeadlineTests(unittest.TestCase):
    setUp=f.RuntimeTests.setUp

    def reminder(self,key,requested,retry=None,attempts=0):
        now=self.wall.timestamp()
        mid=memory.save_message(self.cid,'user','两分钟后提醒我喝水')
        with memory.database_connection() as c:
            c.execute('UPDATE messages SET created_at=? WHERE id=?',
                      ((self.wall-timedelta(seconds=600)).isoformat(),mid))
            self.runtime.autonomy.add(c,key,self.cid,mid,'reminder','两分钟后提醒我喝水',now-600,requested,1.,21600)
            row=c.execute('SELECT id FROM autonomy_thought WHERE dedupe=?',(key,)).fetchone()
            c.execute("UPDATE autonomy_thought SET attempts=?,due=?,reason='waiting_local_model' WHERE id=?",
                      (attempts,requested if retry is None else retry,row[0]))
            return row[0]

    def reopen(self,clean=True):
        if clean:self.runtime.world.end_session(self.runtime.life_session,self.wall.timestamp())
        self.runtime.world.start_session(self.wall.timestamp()+1)

    def row(self,tid):
        with memory.database_connection() as c:
            return dict(c.execute('SELECT * FROM autonomy_thought WHERE id=?',(tid,)).fetchone())

    def test_retry_delay_does_not_make_overdue_original_appointment_future(self):
        now=self.wall.timestamp()
        tid=self.reminder('overdue-retry',now-30,now+120,1)
        self.reopen()
        self.assertEqual(self.row(tid)['status'],'expired')
        self.assertEqual(self.row(tid)['reason'],'restart_expired')

    def test_crash_restart_also_retires_overdue_retry(self):
        now=self.wall.timestamp()
        tid=self.reminder('crashed-retry',now-30,now+120,2)
        self.reopen(clean=False)
        self.assertEqual(self.row(tid)['status'],'expired')

    def test_future_original_appointment_and_original_deadline_survive(self):
        now=self.wall.timestamp()
        tid=self.reminder('future',now+1800,now+2000,0)
        self.reopen()
        self.assertEqual(self.row(tid)['status'],'held')
        self.assertEqual(self.row(tid)['due'],now+2000)
        with memory.database_connection() as c:
            self.assertEqual(c.execute('SELECT requested_due FROM autonomy_schedule_origin WHERE thought_id=?',(tid,)).fetchone()[0],now+1800)

    def test_future_deadline_cannot_be_pulled_earlier_by_mutable_retry_time(self):
        now=self.wall.timestamp()
        tid=self.reminder('early-mutable-due',now+1800,now+30,0)
        self.reopen()
        self.assertEqual(self.row(tid)['status'],'held')
        self.assertGreaterEqual(self.row(tid)['due'],now+1800)

    def test_attempted_legacy_deadline_without_exact_origin_is_not_replayed(self):
        now=self.wall.timestamp()
        tid=self.reminder('unknown-origin',now+120,now+120,1)
        with memory.database_connection() as c:
            c.execute('UPDATE autonomy_schedule_origin SET exact=0 WHERE thought_id=?',(tid,))
        self.reopen()
        self.assertEqual(self.row(tid)['status'],'expired')

    def test_recovery_cancels_old_pending_action_without_touching_receipts(self):
        now=self.wall.timestamp()
        tid=self.reminder('linked-overdue',now-20,now+120,1)
        aid=self.runtime.timeline.create('reminder','synthetic',self.wall,self.wall+timedelta(minutes=5),
                                         target_conversation_id=self.cid,candidate_key='synthetic-linked')
        with memory.database_connection() as c:
            c.execute('UPDATE autonomy_thought SET action_id=? WHERE id=?',(aid,tid))
            counts=tuple(c.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]
                         for table in ('messages','proactive_sent','proactive_quota'))
        self.reopen()
        with memory.database_connection() as c:
            self.assertEqual(c.execute('SELECT status FROM pending_actions WHERE id=?',(aid,)).fetchone()[0],'cancelled')
            self.assertEqual(tuple(c.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]
                             for table in ('messages','proactive_sent','proactive_quota')),counts)

    def test_actual_runtime_start_does_not_advance_future_format_retry(self):
        from core.autonomous_runtime import AutonomousCompanion
        from core.proactive_delivery import DeliveryService
        now=self.wall.timestamp()
        tid=self.reminder('future-format-retry',now+1800,now+30,1)
        with memory.database_connection() as c:
            c.execute("UPDATE autonomy_thought SET reason='invalid_output' WHERE id=?",(tid,))
        old=self.runtime;old.close();self.wall+=timedelta(seconds=1);self.mono+=1
        self.delivery=DeliveryService(memory.DB_PATH,'UTC',utc=lambda:self.wall,monotonic=lambda:self.mono,dynamic=True)
        self.runtime=AutonomousCompanion(self.controller,self.delivery,old.read_ui,old.activity,old.fullscreen,
                                        provider_getter=lambda:self.selected,thread_factory=self.jobs)
        self.assertGreaterEqual(self.row(tid)['due'],now+1800)
        self.assertEqual(self.row(tid)['status'],'held')
        self.assertEqual(self.model.calls,[])


class PlanTransportTests(unittest.TestCase):
    def task(self,provider):
        return WorldTask(1,None,'',0,0,provider,0,provider.config,0,(),0,threading.Event(),
                         {'state':{'revision':0},'activities':[],'events':[],'interests':[]})

    def test_local_and_cloud_plan_outages_have_recovery_reason(self):
        for kind,expected in (('ollama','waiting_local_model'),('deepseek','provider_unavailable')):
            with self.subTest(kind=kind):
                provider=SimpleNamespace(config=SimpleNamespace(provider=kind,model='synthetic'),
                    chat=lambda *a,**kw:(_ for _ in ()).throw(ProviderCallError('synthetic offline')))
                self.assertEqual(generate_plan(self.task(provider),[],f.datetime(2026,11,1)).error,expected)

    def test_empty_model_reply_is_not_a_transport_outage(self):
        provider=SimpleNamespace(config=SimpleNamespace(provider='ollama',model='synthetic'),
            chat=lambda *a,**kw:(_ for _ in ()).throw(ProviderCallError('synthetic empty',code='empty_response')))
        self.assertEqual(generate_plan(self.task(provider),[],f.datetime(2026,11,1)).error,'model_empty_response')

    def test_cloud_sdk_connection_error_is_retryable_without_sdk_import(self):
        class APIConnectionError(Exception):pass
        provider=SimpleNamespace(config=SimpleNamespace(provider='deepseek',model='synthetic'),
            chat=lambda *a,**kw:(_ for _ in ()).throw(APIConnectionError('synthetic')))
        self.assertEqual(generate(provider,[],threading.Event())[1],'provider_unavailable')

    def test_configuration_error_still_requires_configuration(self):
        provider=SimpleNamespace(config=SimpleNamespace(provider='ollama',model='synthetic'),
            chat=lambda *a,**kw:(_ for _ in ()).throw(ProviderCallError('synthetic config',configuration=True)))
        self.assertEqual(generate_plan(self.task(provider),[],f.datetime(2026,11,1)).error,'configuration_required')


class RuntimeReconnectTests(unittest.TestCase):
    setUp=w.WorldTests.setUp
    advance=w.WorldTests.advance
    start=w.WorldTests.start
    finish=w.WorldTests.finish
    sent=w.WorldTests.sent
    greet=w.WorldTests.greet
    plan=w.WorldTests.plan
    user=w.WorldTests.user

    def failed_plan(self):
        self.plan(share=False)
        self.advance(1801)
        self.model.config=SimpleNamespace(provider='ollama',model='synthetic')
        with patch.object(self.model,'chat',side_effect=ProviderCallError('synthetic offline')):
            self.runtime.evaluate();self.finish()

    def failed_reminder(self):
        self.greet()
        self.model.config=SimpleNamespace(provider='ollama',model='synthetic')
        self.user('两分钟后提醒我喝水');self.runtime.evaluate();self.advance(121)
        self.start()
        with patch.object(self.model,'chat',side_effect=ProviderCallError('synthetic offline')):
            self.finish()

    def test_restart_after_plan_outage_keeps_state_and_resumes_fresh_plan(self):
        from core.autonomous_runtime import AutonomousCompanion
        from core.proactive_delivery import DeliveryService
        self.failed_plan()
        before=self.runtime.world.snapshot()['activities']
        events=len(self.runtime.world.snapshot()['events'])
        calls=len(self.model.calls)
        old=self.runtime;old.close();self.wall+=timedelta(seconds=1);self.mono+=1
        self.delivery=DeliveryService(memory.DB_PATH,'UTC',utc=lambda:self.wall,monotonic=lambda:self.mono,dynamic=True)
        self.runtime=AutonomousCompanion(self.controller,self.delivery,old.read_ui,old.activity,old.fullscreen,
                                        provider_getter=lambda:self.selected,thread_factory=self.jobs)
        self.runtime.pump()
        self.assertEqual(self.runtime.world.snapshot()['activities'],before)
        self.assertEqual(len(self.model.calls),calls)
        self.assertEqual(self.sent(),1)
        self.advance(901);self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.world_job)
        self.finish()
        self.assertEqual(len(self.runtime.world.snapshot()['events']),events+1)
        self.assertEqual(self.runtime.world.snapshot()['activities'][0]['id'],before[0]['id'])
        self.assertEqual(self.sent(),1)

    def test_reminder_outage_recovers_with_one_fresh_commit(self):
        self.failed_reminder()
        self.assertEqual(self.sent(),1)
        self.assertEqual(self.runtime.status,'等待本地模型恢复')
        self.advance(31);self.start()
        original=self.model.chat
        def recovered(messages,**kw):
            if '验证器' in messages[0]['content']:return original(messages,**kw)
            return json.dumps({'send':True,'text':'喝口水吧，到了约定提醒的时候。'},ensure_ascii=False)
        with patch.object(self.model,'chat',side_effect=recovered):self.finish()
        self.assertEqual(self.sent(),2)
        self.runtime.pump();self.assertEqual(self.sent(),2)
        with memory.database_connection() as c:
            self.assertEqual(c.execute("SELECT status FROM autonomy_thought WHERE kind='reminder'").fetchone()[0],'sent')

    def test_disabled_proactivity_does_not_resume_after_outage(self):
        self.failed_reminder()
        calls=len(self.model.calls)
        self.controller.set_proactive_enabled(False)
        self.advance(31);self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight)
        self.assertEqual(len(self.model.calls),calls)
        self.assertEqual(self.sent(),1)

    def test_plan_outage_keeps_activity_then_regenerates_after_backoff(self):
        self.plan(share=False)
        before=self.runtime.world.snapshot()['activities']
        events=len(self.runtime.world.snapshot()['events'])
        self.advance(1801)
        with patch.object(self.model,'chat',side_effect=ProviderCallError('synthetic offline')):
            self.model.config=SimpleNamespace(provider='ollama',model='synthetic')
            self.runtime.evaluate();self.finish()
            self.assertEqual(self.runtime.status,'等待本地模型恢复')
        self.assertEqual(self.runtime.world.snapshot()['activities'],before)
        self.assertEqual(len(self.runtime.world.snapshot()['events']),events)
        self.assertIsNone(self.runtime.world_job)
        with memory.database_connection() as c:
            self.assertIsNone(c.execute('SELECT claim_token FROM virtual_life_runtime').fetchone()[0])
        self.runtime.evaluate();self.assertIsNone(self.runtime.world_job)
        self.advance(901)
        self.runtime.evaluate();self.assertIsNotNone(self.runtime.world_job)
        self.finish()
        self.assertEqual(len(self.runtime.world.snapshot()['events']),events+1)
        self.assertEqual(self.runtime.world.snapshot()['activities'][0]['id'],before[0]['id'])
        self.assertEqual(self.sent(),1)


if __name__=='__main__':unittest.main()
