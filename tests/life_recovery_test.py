"""Synthetic durable life/recovery contracts. No live provider or desktop use."""
from dataclasses import replace
import json
import sqlite3
import threading
import unittest
from unittest.mock import patch
import memory
from core.virtual_world import VirtualWorld,WorldTask,fingerprint,plan_fields
from core.autonomous_presence import AutonomousPresence,build_messages
from core.dialogue_context import world_notes
from core.grounded_dialogue import source_facts
from life_continuity_test import plan


class Recovery(unittest.TestCase):
    def setUp(self):
        memory.init_database()
        self.world=VirtualWorld(memory.database_connection)
        with memory.database_connection() as c:
            c.execute('DELETE FROM virtual_activity')
            c.execute('DELETE FROM virtual_world_state')
        self.world=VirtualWorld(memory.database_connection)
        self.cid=memory.create_conversation();self.now=1800000000.

    def task(self,cid=None,source=None,snapshot=None):
        digest=''
        if source:
            with memory.database_connection() as c:digest=fingerprint(c.execute('SELECT * FROM messages WHERE id=?',(source,)).fetchone())
        snap=self.world.snapshot() if snapshot is None else snapshot
        return WorldTask(cid or self.cid,source,digest,snap['state']['revision'],0,object(),0,None,0,(),0,threading.Event(),snap)

    def apply(self,p=None,**kw):
        return self.world.apply(self.task(**kw),plan() if p is None else p,self.now)

    def started(self,**kw):
        eid=self.apply(**kw);self.assertIsNotNone(eid)
        return self.world.snapshot()['activities'][0]['id']

    def next(self,aid,**kw):
        return plan(action='continue',activity_id=aid,step_taken='把纸船两边折起',progress='把纸船两边折起，船身撑住了',next_step='把纸船底部撑开',**kw)

    def phase(self):return self.world.snapshot()['activities'][0]['phase']

    def diagnostics(self):
        with memory.database_connection() as c:return [r['reason'] for r in c.execute('SELECT * FROM virtual_life_diagnostic ORDER BY id')]

    def test_start_persists_pending_step_as_plan_not_completion(self):
        self.started();a=self.world.snapshot()['activities'][0]
        self.assertEqual(a['status'],'active');self.assertEqual(a['next_step'],'把纸船两边折起')
        self.assertNotIn('两边折起',self.world.snapshot()['events'][0]['progress'])

    def test_blocked_is_waiting_not_completed_or_cancelled(self):
        aid=self.started()
        self.apply(plan(action='blocked',activity_id=aid,step_taken='把纸船两边折起',progress='把纸船两边折起时纸边对不齐',next_step='把纸船两边折起',outcome='blocked'))
        self.assertEqual(self.phase(),'waiting')
        self.assertEqual(self.world.snapshot()['activities'][0]['status'],'active')

    def test_waiting_can_resume_same_unfinished_step(self):
        aid=self.started();self.apply(plan(action='blocked',activity_id=aid,step_taken='把纸船两边折起',progress='把纸船两边折起时纸边对不齐',next_step='把纸船两边折起',outcome='blocked'))
        self.assertIsNotNone(self.apply(self.next(aid)));self.assertEqual(self.phase(),'active')

    def test_rest_waits_without_losing_stage_or_plan(self):
        aid=self.started();self.apply(plan(action='rest',activity_id=aid,step_taken='',outcome='resting',progress='坐下歇一会儿',thought='暂时想歇一下',share=False))
        self.assertEqual(self.phase(),'waiting')
        a=self.world.snapshot()['activities'][0];self.assertEqual(a['stage'],1);self.assertEqual(a['next_step'],'把纸船两边折起')

    def test_unscoped_rest_pauses_existing_activity_instead_of_losing_it(self):
        aid=self.started()
        self.apply(plan(action='rest',activity_id=None,step_taken='',outcome='resting',progress='坐下歇一会儿',thought='暂时想歇一下',share=False))
        self.assertEqual(self.phase(),'waiting')
        a=self.world.snapshot()['activities'][0];self.assertEqual(a['id'],aid);self.assertEqual(a['stage'],1)

    def test_completion_terminal_and_duplicate_rejected(self):
        aid=self.started();task=self.task()
        p=plan(action='complete',activity_id=aid,step_taken='把纸船两边折起',progress='把纸船两边折起，纸船已经立稳',next_step='',outcome='finished')
        self.assertIsNotNone(self.world.apply(task,p,self.now))
        self.assertIsNone(self.world.apply(task,p,self.now))
        self.assertIsNone(self.apply(self.next(aid)))
        self.assertEqual(self.phase(),'completed')

    def test_abandon_is_cancelled_not_success(self):
        aid=self.started();self.apply(plan(action='abandon',activity_id=aid,step_taken='',next_step='',outcome='blocked',progress='纸边一直对不齐，放下这只纸船'))
        self.assertEqual(self.phase(),'cancelled')
        self.assertIsNone(self.apply(self.next(aid)))

    def test_new_activity_cannot_overwrite_existing_active(self):
        self.started();before=self.world.snapshot()
        self.assertIsNone(self.apply(plan(title='研究蛋糕配方')));self.assertEqual(before,self.world.snapshot())

    def test_unknown_activity_transition_rejected(self):
        self.assertIsNone(self.apply(self.next(999)))

    def test_clean_restart_preserves_activity_and_step(self):
        token=self.world.start_session(self.now);self.started()
        before=self.world.snapshot()['activities']
        self.world.end_session(token,self.now+1)
        self.world=VirtualWorld(memory.database_connection);self.world.start_session(self.now+2)
        self.assertEqual(before,self.world.snapshot()['activities'])
        self.assertIn('clean_restart',self.diagnostics())

    def test_unclean_restart_never_finishes_uncommitted_plan(self):
        self.world.start_session(self.now);self.started();self.world.claim(self.now+1801)
        self.world=VirtualWorld(memory.database_connection);self.world.start_session(self.now+1802)
        self.assertEqual(self.phase(),'active');self.assertEqual(len(self.world.snapshot()['events']),1)
        self.assertIn('unclean_restart',self.diagnostics())
        self.assertIn('interrupted_plan',self.diagnostics())

    def test_stale_result_from_previous_session_rejected(self):
        self.world.start_session(self.now);aid=self.started();task=self.task()
        self.world.start_session(self.now+1)
        self.assertIsNone(self.world.apply(task,self.next(aid),self.now+2))

    def test_stale_claim_after_failure_cannot_commit(self):
        self.world.start_session(self.now);aid=self.started()
        snap=self.world.claim(self.now+1801);task=self.task(snapshot=snap)
        self.world.defer(self.now+1802,'synthetic_plan_failure')
        self.assertIsNone(self.world.apply(task,self.next(aid),self.now+1803))
        self.assertEqual(len(self.world.snapshot()['events']),1)

    def test_cancelled_task_does_not_commit_private_progress(self):
        self.started();task=self.task();task.cancelled.set()
        aid=self.world.snapshot()['activities'][0]['id']
        self.assertIsNone(self.world.apply(task,self.next(aid),self.now))

    def test_wrong_session_close_does_not_mark_current_session_clean(self):
        first=self.world.start_session(self.now);second=self.world.start_session(self.now+1)
        self.assertFalse(self.world.end_session(first,self.now+2))
        self.assertTrue(self.world.end_session(second,self.now+3))

    def test_missing_event_is_diagnosed_and_not_resumed(self):
        aid=self.started()
        with memory.database_connection() as c:c.execute('DELETE FROM virtual_event WHERE activity_id=?',(aid,))
        self.world.start_session(self.now+1)
        self.assertEqual(self.phase(),'interrupted')
        self.assertIn('missing_activity_evidence',self.diagnostics())
        self.assertIsNone(self.apply(self.next(aid)))

    def test_conflicting_live_activities_are_quarantined_not_arbitrarily_completed(self):
        aid=self.started()
        with memory.database_connection() as c:
            c.execute('''INSERT INTO virtual_activity(origin_cid,source,source_digest,title,topic,place,purpose,status,stage,created,updated,due)
                SELECT origin_cid,source,source_digest,'冲突活动',topic,place,purpose,status,stage,created+1,updated,due FROM virtual_activity WHERE id=?''',(aid,))
        self.world.start_session(self.now+1)
        self.assertIn('missing_activity_evidence',self.diagnostics())
        self.assertFalse(any(a['status']=='completed' for a in self.world.snapshot()['activities']))

    def test_recovery_transaction_failure_rolls_back(self):
        token=self.world.start_session(self.now)
        with memory.database_connection() as c:
            before=dict(c.execute('SELECT * FROM virtual_life_runtime').fetchone())
            c.execute("CREATE TRIGGER reject_recovery BEFORE INSERT ON virtual_life_diagnostic BEGIN SELECT RAISE(ABORT,'synthetic'); END")
        try:
            with self.assertRaises(sqlite3.DatabaseError):self.world.start_session(self.now+1)
            with memory.database_connection() as c:self.assertEqual(before,dict(c.execute('SELECT * FROM virtual_life_runtime').fetchone()))
        finally:
            with memory.database_connection() as c:c.execute('DROP TRIGGER reject_recovery')
        self.assertTrue(self.world.end_session(token,self.now+2))

    def test_life_apply_transaction_failure_does_not_leave_partial_event(self):
        self.world.start_session(self.now);before=self.world.snapshot()
        with memory.database_connection() as c:c.execute("CREATE TRIGGER reject_step BEFORE INSERT ON virtual_activity_step BEGIN SELECT RAISE(ABORT,'synthetic'); END")
        try:
            with self.assertRaises(sqlite3.DatabaseError):self.apply()
            self.assertEqual(before,self.world.snapshot())
        finally:
            with memory.database_connection() as c:c.execute('DROP TRIGGER reject_step')

    def test_invalid_source_is_not_restored_by_restart(self):
        mid=memory.save_message(self.cid,'user','我喜欢折纸');self.started(source=mid)
        with memory.database_connection() as c:c.execute("UPDATE messages SET content='更正，我不喜欢折纸' WHERE id=?",(mid,))
        self.world.start_session(self.now+1)
        self.assertEqual(self.world.snapshot()['activities'],[])

    def test_deleted_source_cascades_activity_and_step(self):
        mid=memory.save_message(self.cid,'user','我喜欢折纸');self.started(source=mid)
        with memory.database_connection() as c:c.execute('DELETE FROM messages WHERE id=?',(mid,))
        self.world.start_session(self.now+1)
        self.assertEqual(self.world.snapshot()['activities'],[])
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM virtual_activity_step').fetchone()[0],0)

    def test_activity_continues_in_other_conversation_with_original_provenance(self):
        aid=self.started();other=memory.create_conversation()
        self.assertIsNotNone(self.apply(self.next(aid),cid=other))
        with memory.database_connection() as c:
            self.assertEqual(c.execute('SELECT origin_cid FROM virtual_activity WHERE id=?',(aid,)).fetchone()[0],self.cid)
            self.assertEqual(c.execute('SELECT origin_cid FROM virtual_event ORDER BY id DESC LIMIT 1').fetchone()[0],other)

    def test_user_fact_from_other_chat_not_injected_into_new_chat(self):
        from context import ContextBuilder
        memory.save_message(self.cid,'user','我打算周末去上海');self.started()
        other=memory.create_conversation();memory.save_message(other,'user','你最近在做什么？')
        messages=ContextBuilder().build_messages(other)
        self.assertNotIn('我打算周末去上海',str(messages))
        self.assertIn('纸船',messages[0]['content'])

    def test_ordinary_and_proactive_share_same_waiting_phase(self):
        aid=self.started();eid=self.apply(plan(action='blocked',activity_id=aid,step_taken='把纸船两边折起',progress='把纸船两边折起时纸边对不齐',next_step='把纸船两边折起',outcome='blocked'))
        snap=self.world.snapshot();notes=world_notes(snap,'你的近况')
        self.assertIn('等待',notes)
        self.assertEqual(source_facts(snap,eid)['phase'],'waiting')
        msgs=build_messages({'kind':'virtual_world_share','world_event':eid,'basis':'{}'},history=[],memories=[],time_text='synthetic',state={},topic_state=[],world=snap)
        self.assertIn('waiting',msgs[0]['content'])

    def test_terminal_activity_stays_terminal_after_restart(self):
        token=self.world.start_session(self.now);aid=self.started()
        self.apply(plan(action='abandon',activity_id=aid,step_taken='',next_step='',outcome='blocked',progress='纸边对不齐，放下这只纸船'))
        self.world.end_session(token,self.now+1);self.world.start_session(self.now+2)
        self.assertEqual(self.phase(),'cancelled')

    def test_diagnostics_are_bounded_and_do_not_store_chat_body(self):
        for i in range(40):self.world.start_session(self.now+i)
        with memory.database_connection() as c:
            self.assertLessEqual(c.execute('SELECT COUNT(*) FROM virtual_life_diagnostic').fetchone()[0],32)
            self.assertNotIn('content',{r['name'] for r in c.execute('PRAGMA table_info(virtual_life_diagnostic)')})

    def test_restart_clock_before_last_clean_exit_is_rejected(self):
        token=self.world.start_session(self.now);self.world.end_session(token,self.now+20)
        with self.assertRaises(ValueError):self.world.start_session(self.now+10)

    def test_clean_restart_not_described_as_failed_plan(self):
        token=self.world.start_session(self.now);self.started()
        self.world.end_session(token,self.now+1);self.world.start_session(self.now+2)
        self.assertNotIn('上次构思未完成',self.world.describe())
        self.assertIn('恢复',self.world.describe())

    def test_missing_step_evidence_quarantines_instead_of_inventing_progress(self):
        aid=self.started()
        with memory.database_connection() as c:c.execute('DELETE FROM virtual_activity_step')
        self.world.start_session(self.now+1)
        self.assertEqual(self.phase(),'interrupted')
        self.assertIn('incomplete_activity_plan',self.diagnostics())

    def test_two_evidence_backed_active_rows_both_require_review(self):
        aid=self.started()
        with memory.database_connection() as c:
            other=c.execute('''INSERT INTO virtual_activity(origin_cid,source,source_digest,title,topic,place,purpose,status,stage,created,updated,due)
                SELECT origin_cid,source,source_digest,'另一个纸船',topic,place,purpose,status,stage,created+1,updated,due FROM virtual_activity WHERE id=?''',(aid,)).lastrowid
            c.execute('''INSERT INTO virtual_event(activity_id,origin_cid,source,source_digest,kind,progress,thought,question,created,wants_share)
                SELECT ?,origin_cid,source,source_digest,kind,progress,thought,question,created,wants_share FROM virtual_event WHERE activity_id=?''',(other,aid))
        self.world.start_session(self.now+1)
        self.assertTrue(all(a['phase']=='interrupted' for a in self.world.snapshot()['activities']))
        self.assertEqual(self.diagnostics().count('conflicting_active_activities'),2)

    def test_source_correction_invalidates_only_related_activity(self):
        mid=memory.save_message(self.cid,'user','我喜欢折纸');self.started(source=mid)
        memory.save_message(self.cid,'user','更正，我不喜欢折纸')
        self.world.start_session(self.now+1)
        self.assertEqual(self.world.snapshot()['activities'],[])

    def test_failure_does_not_change_activity_to_success(self):
        self.world.start_session(self.now);self.started()
        self.world.defer(self.now+1,'world_plan_failed')
        self.assertEqual(self.phase(),'active')
        self.assertEqual(len(self.world.snapshot()['events']),1)
        self.assertIn('plan_failed',self.diagnostics())

    def test_completed_activity_keeps_its_terminal_evidence_after_restart(self):
        token=self.world.start_session(self.now);aid=self.started()
        self.apply(plan(action='complete',activity_id=aid,step_taken='把纸船两边折起',progress='把纸船两边折起，纸船立稳了',next_step='',outcome='finished'))
        self.world.end_session(token,self.now+1);self.world.start_session(self.now+2)
        self.assertEqual(self.phase(),'completed')
        self.assertEqual(self.world.snapshot()['activities'][0]['next_step'],'')
        self.assertIsNone(self.apply(self.next(aid)))

    def test_similar_memories_from_different_sources_keep_original_provenance(self):
        from memory_retention import MemoryRetentionService
        service=MemoryRetentionService();other=memory.create_conversation()
        mid1=memory.save_message(self.cid,'user','我喜欢折纸');mid2=memory.save_message(other,'user','我喜欢折纸，也喜欢画画')
        with memory.database_connection() as c:
            one=dict(c.execute('SELECT * FROM messages WHERE id=?',(mid1,)).fetchone())
            two=dict(c.execute('SELECT * FROM messages WHERE id=?',(mid2,)).fetchone())
        self.assertTrue(service.save_from_source('我喜欢折纸','preference',one))
        # Exact duplicate storage abstains; it must not rewrite source metadata.
        service.save_from_source('我喜欢折纸','preference',two)
        self.assertTrue(service.save_from_source('也喜欢画画','preference',two))
        with memory.database_connection() as c:
            meta=json.loads(c.execute("SELECT metadata FROM memories WHERE content='我喜欢折纸'").fetchone()[0])
            self.assertEqual(meta['source_message_id'],mid1)
            second=json.loads(c.execute("SELECT metadata FROM memories WHERE content='也喜欢画画'").fetchone()[0])
            self.assertEqual(second['source_message_id'],mid2)

    def test_real_abrupt_child_exit_rolls_back_uncommitted_life_event(self):
        import os,subprocess,sys
        from pathlib import Path
        self.world.start_session(self.now);self.started()
        code='''import os,sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'tests'))
from offline_guard import install_audit_guard
install_audit_guard(Path(os.environ['MYAI_TEST_TEMP_ROOT']))
import memory
from core.virtual_world import VirtualWorld
w=VirtualWorld(memory.database_connection)
w.claim(1800001801.)
c=memory.get_connection()
c.execute('BEGIN IMMEDIATE')
c.execute("INSERT INTO virtual_event(activity_id,origin_cid,source,source_digest,kind,progress,thought,question,created,wants_share) SELECT activity_id,origin_cid,source,source_digest,'complete','uncommitted synthetic result',thought,question,created+1,1 FROM virtual_event LIMIT 1")
os._exit(17)
'''
        p=subprocess.run([sys.executable,'-c',code],cwd=Path(__file__).resolve().parents[1],env=os.environ.copy(),capture_output=True,timeout=15)
        self.assertEqual(p.returncode,17,p.stderr.decode(errors='replace'))
        self.world.start_session(self.now+1802)
        self.assertEqual(self.phase(),'active');self.assertEqual(len(self.world.snapshot()['events']),1)
        self.assertIn('interrupted_plan',self.diagnostics())

    def test_cache_status_conflict_is_rebuilt_with_diagnostic(self):
        self.started()
        with memory.database_connection() as c:c.execute("UPDATE virtual_activity SET status='completed'")
        self.world.start_session(self.now+1)
        self.assertEqual(self.phase(),'active')
        self.assertIn('projection_repaired',self.diagnostics())

    def test_matching_startup_and_recovery_modules_import(self):
        import ai,gui
        from ui.controller import ChatController
        from core.autonomous_runtime import AutonomousCompanion
        self.assertTrue(callable(gui.run));self.assertTrue(callable(ChatController));self.assertTrue(callable(AutonomousCompanion))


class RuntimeRecovery(unittest.TestCase):
    def setUp(self):
        import autonomous_presence_test as f
        f.RuntimeTests.setUp(self)

    def test_runtime_start_and_close_record_actual_lifecycle(self):
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT status FROM virtual_life_runtime').fetchone()[0],'running')
        self.runtime.close()
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT status FROM virtual_life_runtime').fetchone()[0],'clean')

    def test_restart_retires_overdue_candidates_without_erasing_activity(self):
        now=self.wall.timestamp();world=self.runtime.world
        task=WorldTask(self.cid,None,'',world.snapshot()['state']['revision'],0,self.model,0,self.model.config,0,(),0,threading.Event(),world.snapshot())
        eid=world.apply(task,plan(),now)
        with memory.database_connection() as c:
            self.runtime.autonomy.add(c,'old-reminder',self.cid,None,'reminder','到期来聊',now-500,now-1,1.)
            self.runtime.autonomy.add(c,'future-reminder',self.cid,None,'reminder','将来再聊',now,now+1800,1.)
        world.start_session(now+1)
        with memory.database_connection() as c:
            self.assertEqual(c.execute("SELECT status FROM autonomy_thought WHERE dedupe='old-reminder'").fetchone()[0],'expired')
            self.assertEqual(c.execute("SELECT status FROM autonomy_thought WHERE dedupe='future-reminder'").fetchone()[0],'held')
            self.assertFalse(world.event_valid(c,eid))
        self.assertEqual(len(world.snapshot()['activities']),1)

    def test_disabled_proactivity_does_not_turn_recovered_activity_into_send(self):
        now=self.wall.timestamp();world=self.runtime.world
        task=WorldTask(self.cid,None,'',world.snapshot()['state']['revision'],0,self.model,0,self.model.config,0,(),0,threading.Event(),world.snapshot())
        world.apply(task,plan(),now)
        self.controller.proactive_enabled=False
        self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight);self.assertIsNone(self.runtime.world_job)
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM proactive_sent').fetchone()[0],0)

    def test_crash_before_input_tick_does_not_recreate_overdue_reminder(self):
        now=self.wall.timestamp()
        mid=memory.save_message(self.cid,'user','两分钟后提醒我喝水')
        from datetime import timedelta
        with memory.database_connection() as c:c.execute('UPDATE messages SET created_at=? WHERE id=?',((self.wall-timedelta(minutes=10)).isoformat(),mid))
        self.runtime.world.start_session(now+1)
        self.runtime.autonomy.tick(self.cid,self.wall+timedelta(seconds=2),create_self=False)
        with memory.database_connection() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM autonomy_thought WHERE kind='reminder' AND status IN ('held','ready','generating')").fetchone()[0],0)

    def test_actual_runtime_reopen_keeps_private_activity_without_api_or_backlog(self):
        from core.autonomous_runtime import AutonomousCompanion
        from core.proactive_delivery import DeliveryService
        from datetime import timedelta
        world=self.runtime.world;now=self.wall.timestamp()
        task=WorldTask(self.cid,None,'',world.snapshot()['state']['revision'],0,self.model,0,self.model.config,0,(),0,threading.Event(),world.snapshot())
        world.apply(task,plan(),now);before=world.snapshot()['activities']
        mid=memory.save_message(self.cid,'user','我们聊聊蛋糕')
        self.controller.presence.record_topic_input(mid)
        topics=self.controller.presence.topic_snapshot(conversation_id=self.cid)
        old=self.runtime;old.close();self.wall+=timedelta(seconds=1);self.mono+=1
        self.delivery=DeliveryService(memory.DB_PATH,'UTC',utc=lambda:self.wall,monotonic=lambda:self.mono,dynamic=True)
        self.runtime=AutonomousCompanion(self.controller,self.delivery,old.read_ui,old.activity,old.fullscreen,
            provider_getter=lambda:self.selected,thread_factory=self.jobs)
        self.assertEqual(before,self.runtime.world.snapshot()['activities'])
        self.assertEqual(topics,self.controller.presence.topic_snapshot(conversation_id=self.cid))
        self.runtime.pump()
        self.assertEqual(self.model.calls,[])
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM proactive_sent').fetchone()[0],0)


if __name__=='__main__':unittest.main()
