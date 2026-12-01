"""V1.7.3 durable lifecycle, evidence, migration and invitation regressions."""
from dataclasses import replace
import json,threading,unittest
from unittest.mock import patch
import memory
import autonomous_presence_test as f
from core.virtual_world import WorldTask,VirtualWorld,parse_plan,plan_fields
from core.life_continuity import transition_issue,dialogue_intent,intent_valid
from core.dialogue_context import life_reply_issue


def plan(**changes):
    p=dict(action='start',activity_id=None,title='折一只纸船',topic='折纸',place='自己的书桌',purpose='试试纸船能不能站稳',
           step_taken='把纸对折并压平折线',progress='把纸对折并压平折线，纸边对齐了',thought='纸边对齐折起来更稳',
           next_step='把纸船两边折起',done_when='纸船能立起来',outcome='progressed',question='',interest=None,
           next_minutes=30,share=True)
    p.update(changes);return p


class DurableLife(unittest.TestCase):
    setUp=f.RuntimeTests.setUp

    def task(self):
        snapshot=self.runtime.world.snapshot()
        return WorldTask(self.cid,None,'',snapshot['state']['revision'],0,self.model,0,self.model.config,0,(),0,threading.Event(),snapshot)

    def apply(self,p):
        return self.runtime.world.apply(self.task(),p,self.wall.timestamp())

    def started(self,**kw):
        eid=self.apply(plan(**kw));self.assertIsNotNone(eid)
        return self.runtime.world.snapshot()['activities'][0]['id']

    def continuing(self,aid,**kw):
        return plan(action='continue',activity_id=aid,step_taken='把纸船两边折起',
                    progress='把纸船两边折起，船身撑住了',next_step='把纸船底部撑开',**kw)

    def test_note_first_step_due_independently_of_planning_clock(self):
        aid=self.started(title='整理窗台角落',place='窗台旁',share=False)
        now=self.wall.timestamp()
        snapshot=self.runtime.world.snapshot()
        row=snapshot['activities'][0]
        self.assertEqual(row['next_step'],'把纸对折并压平折线')
        self.assertGreater(snapshot['state']['next_due'],now+60)
        self.assertFalse(self.runtime.world.due(now+14,self.cid))
        self.assertTrue(self.runtime.world.due(now+15,self.cid))
        self.assertFalse(self.runtime.world.due(now+15,self.cid+1))
        from core.room_activities import registered_note_step
        task=self.task()
        registered=registered_note_step(task.snapshot,row)
        self.assertEqual(registered['step_taken'],row['next_step'])
        self.assertEqual(registered['next_step'],'把纸船两边折起')
        result=self.runtime.world.apply(task,registered,now+16)
        self.assertIsNotNone(result)
        event=self.runtime.world.snapshot()['events'][-1]
        self.assertEqual(event['note_content'],row['next_step'])
        self.assertEqual(event['progress'],'在活动笔记里写下了一条提议。')

    def test_note_claim_is_content_only_until_due_and_completion_is_idempotent(self):
        claim='窗台空位已清理完毕'
        aid=self.started(title='整理窗台角落',place='窗台旁',step_taken=claim,progress=claim,next_step='给窗台空位起名字')
        now=self.wall.timestamp()
        from core.room_activities import registered_note_step
        task=self.task()
        event=task.snapshot['events'][-1]
        first=registered_note_step(task.snapshot,task.snapshot['activities'][0])
        self.assertNotIn(claim,event['progress'])
        self.assertIsNone(self.runtime.world.apply(task,first,now+1))
        self.assertIsNotNone(self.runtime.world.apply(task,first,now+16))
        self.assertIsNone(self.runtime.world.apply(task,first,now+17))
        second=self.task()
        finish=plan(action='complete',activity_id=aid,step_taken='给窗台空位起名字',progress='给窗台空位起名字',
                    done_when='把两条提议记入活动笔记',next_step='',outcome='finished')
        self.assertIsNone(self.runtime.world.apply(second,finish,now+18))
        self.assertIsNotNone(self.runtime.world.apply(second,finish,now+150))
        self.assertIsNone(self.runtime.world.apply(second,finish,now+151))
        snap=self.runtime.world.snapshot()
        self.assertEqual(snap['activities'][0]['status'],'completed')
        self.assertEqual([e['note_content'] for e in snap['events'] if 'note_content' in e],[claim,'给窗台空位起名字'])
        self.assertEqual([e['progress'] for e in snap['events'] if e['kind']=='complete'],['写下了最后一条提议，完成了这份活动笔记。'])
        self.assertTrue(all(claim not in e['progress'] for e in snap['events']))

    def test_purchase_modifier_cannot_be_committed_as_an_unsupported_purpose(self):
        self.assertIsNone(self.apply(plan(purpose='用刚买的布料做个小口袋')))
        self.assertIsNone(self.apply(plan(purpose='我已经收到了布料，想做个小口袋')))
        self.assertIsNotNone(self.apply(plan(purpose='想用布料做个小口袋')))

    def test_placeholder_text_is_not_a_concrete_future_step(self):
        before=self.runtime.world.snapshot()
        for text in ('None','null','N/A','待定','暂无','continue'):
            with self.subTest(text=text):
                self.assertIsNone(self.apply(plan(next_step=text)))
                self.assertEqual(self.runtime.world.snapshot(),before)
    def test_new_activity_cannot_store_a_vague_title_goal_or_repeated_next_step(self):
        before=self.runtime.world.snapshot()
        for change in ({'title':'小悠的一天'},{'done_when':'翻开第一页后'},
                       {'progress':'纸巾已归位','step_taken':'把纸巾收好','next_step':'再整理纸巾'}):
            with self.subTest(change=change):
                self.assertIsNone(self.apply(plan(**change)))
                self.assertEqual(self.runtime.world.snapshot(),before)
    def test_an_old_saved_goal_fragment_does_not_prevent_closing_the_activity(self):
        p=plan(action='abandon',activity_id=1,next_step='',step_taken='',outcome='blocked',done_when='翻开第一页后')
        snap={'activities':[{'id':1,'status':'active','stage':2,'done_when':p['done_when'],'next_step':'找支笔'}],'events':[]}
        self.assertEqual(transition_issue(snap,p,self.wall.timestamp()),'')

    def test_start_stores_future_step_without_claiming_it_completed(self):
        self.started();snap=self.runtime.world.snapshot()
        self.assertEqual(snap['activities'][0]['next_step'],'把纸船两边折起')
        self.assertNotIn('两边折起',snap['events'][0]['progress'])

    def test_complete_and_start_another_activity_preserves_the_finished_one(self):
        aid=self.started();self.assertIsNotNone(self.apply(self.continuing(aid)))
        self.assertIsNotNone(self.apply(plan(action='complete',activity_id=aid,step_taken='把纸船底部撑开',
            progress='把纸船底部撑开，让纸船立稳了',next_step='',outcome='finished')))
        self.assertIsNotNone(self.apply(plan(title='画一张小地图')))
        old=next(a for a in self.runtime.world.snapshot()['activities'] if a['id']==aid)
        self.assertEqual(old['status'],'completed');self.assertEqual(old['next_step'],'')

    def test_completed_activity_cannot_be_continued(self):
        aid=self.started();self.apply(self.continuing(aid))
        self.apply(plan(action='complete',activity_id=aid,step_taken='把纸船底部撑开',progress='把纸船底部撑开并放稳',next_step='',outcome='finished'))
        self.assertIsNone(self.apply(self.continuing(aid)))

    def test_goal_cannot_be_moved_to_keep_an_activity_alive(self):
        aid=self.started();before=self.runtime.world.snapshot()
        self.assertIsNone(self.apply(self.continuing(aid,done_when='再折一百只纸船')))
        self.assertEqual(before,self.runtime.world.snapshot())

    def test_unrelated_step_or_result_is_not_written(self):
        aid=self.started()
        for change in ({'step_taken':'给窗台的花盆浇水'},{'progress':'把书架上的书按颜色摆好'}):
            with self.subTest(change=change):
                self.assertIsNone(self.apply({**self.continuing(aid),**change}))
        self.assertEqual(len(self.runtime.world.snapshot()['events']),1)

    def test_close_cannot_also_claim_unfinished_work(self):
        aid=self.started()
        self.assertIsNone(self.apply(plan(action='complete',activity_id=aid,outcome='finished')))

    def test_rest_does_not_inflate_activity_stage_or_erase_future_step(self):
        aid=self.started();self.apply(plan(action='rest',activity_id=aid,step_taken='',outcome='resting',progress='坐下休息一会儿',thought='手有点酸'))
        active=self.runtime.world.snapshot()['activities'][0]
        self.assertEqual(active['stage'],1);self.assertEqual(active['next_step'],'把纸船两边折起')

    def test_completed_step_cannot_be_replayed_with_a_new_thought(self):
        aid=self.started();self.apply(self.continuing(aid))
        p=plan(action='continue',activity_id=aid,step_taken='把纸船两边折起',progress='把纸船两边折起，换了个角度再看看',thought='这个角度还挺好看')
        self.assertIsNone(self.apply(p))

    def test_recent_completed_activity_is_not_immediately_reopened(self):
        aid=self.started();self.apply(self.continuing(aid))
        self.apply(plan(action='complete',activity_id=aid,step_taken='把纸船底部撑开',progress='把纸船底部撑开并放稳',next_step='',outcome='finished'))
        self.assertIsNone(self.apply(plan()))

    def test_maximum_steps_offer_resolution_not_automatic_completion(self):
        p=plan(action='continue',activity_id=1)
        snap={'activities':[{'id':1,'status':'active','stage':4,'done_when':p['done_when'],'next_step':p['step_taken']}],'events':[]}
        self.assertEqual(transition_issue(snap,p,self.wall.timestamp()),'activity_needs_resolution')
        self.assertEqual(plan_fields(snap)['action']['enum'],['complete','abandon','rest'])

    def test_qwen_can_reconsider_continue_without_a_next_step(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from core.virtual_world import generate_plan
        aid=self.started()
        self.assertIsNotNone(self.apply(self.continuing(aid)))
        candidate=plan(action='continue',activity_id=aid,step_taken='把纸船底部撑开',
                       progress='把纸船底部撑开，让纸船立稳了',next_step='')
        finished={**candidate,'action':'complete','outcome':'finished'}
        for decision in ('ALLOW','DENY'):
            with self.subTest(decision=decision):
                model=SimpleNamespace(config=SimpleNamespace(provider='ollama',model='qwen3.5:2b'),
                    chat=Mock(side_effect=list(map(json.dumps,[{'action':'continue'},candidate,
                                                               finished,{'decision':decision}]))))
                result=generate_plan(replace(self.task(),provider=model),[],self.wall)
                calls=model.chat.call_args_list
                self.assertEqual(len(calls),4)
                self.assertEqual(calls[1].kwargs['response_format']['properties']['action']['enum'],['continue'])
                self.assertEqual(calls[2].kwargs['response_format']['properties']['action']['enum'],['complete','continue'])
                self.assertEqual(calls[2].kwargs['response_format']['properties']['step_taken']['enum'],
                                 ['把纸船底部撑开'])
                self.assertEqual(result.plan,finished if decision=='ALLOW' else None)
                self.assertEqual(result.error,'' if decision=='ALLOW' else 'policy_blocked')
                self.assertEqual(self.runtime.world.snapshot()['activities'][0]['status'],'active')

    def test_preferences_keep_evidence_and_do_not_flip_on_one_bad_experience(self):
        aid=self.started(interest={'label':'折纸','preference':1,'reason':'纸边对齐折起来更稳'})
        eid=self.apply(self.continuing(aid,interest={'label':'折纸','preference':-1,'reason':'纸船两边折起太费劲'}))
        item=self.runtime.world.snapshot()['interests'][0]
        self.assertAlmostEqual(item['preference'],.8)
        self.assertEqual(item['reason'],'纸边对齐折起来更稳')
        self.assertEqual(item['experiences'][0]['event_id'],eid)
        self.assertEqual(item['experiences'][0]['reason'],'纸船两边折起太费劲')

    def test_agreeing_with_user_is_not_new_counterevidence(self):
        aid=self.started(interest={'label':'折纸','preference':1,'reason':'纸边对齐折起来更稳'})
        self.apply(self.continuing(aid,interest={'label':'折纸','preference':-1,'reason':'只是想和用户保持一致'}))
        self.assertEqual(self.runtime.world.snapshot()['interests'][0]['preference'],1)
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM virtual_preference_event').fetchone()[0],1)

    def test_failed_preference_write_rolls_back_activity_event_step_and_revision(self):
        before=self.runtime.world.snapshot()
        with memory.database_connection() as c:
            c.execute("CREATE TRIGGER fail_preference BEFORE INSERT ON virtual_preference_event BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
        with self.assertRaises(Exception):self.apply(plan(interest={'label':'折纸','preference':1,'reason':'纸边更稳'}))
        self.assertEqual(before,self.runtime.world.snapshot())
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM virtual_activity_step').fetchone()[0],0)

    def test_stale_result_cannot_duplicate_preference_or_life_event(self):
        task=self.task();p=plan(interest={'label':'折纸','preference':1,'reason':'纸边更稳'})
        self.assertIsNotNone(self.runtime.world.apply(task,p,self.wall.timestamp()))
        self.assertIsNone(self.runtime.world.apply(task,p,self.wall.timestamp()))
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM virtual_preference_event').fetchone()[0],1)

    def test_delete_source_conversation_cascades_all_new_derived_state(self):
        self.started(interest={'label':'折纸','preference':1,'reason':'纸边更稳'})
        self.controller.new_conversation();memory.delete_conversation(self.cid)
        with memory.database_connection() as c:
            for table in ('virtual_activity_plan','virtual_activity_step','virtual_preference_event'):
                self.assertEqual(c.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)
            self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_legacy_world_upgrades_without_invented_progress_or_plan(self):
        old=plan()
        for key in ('step_taken','outcome','next_step','done_when'):old.pop(key)
        self.apply(old);before=self.runtime.world.snapshot()
        with memory.database_connection() as c:
            c.executescript('DROP TABLE virtual_activity_plan;DROP TABLE virtual_activity_step;DROP TABLE virtual_preference_event;')
        after=VirtualWorld(self.controller.presence.connection).snapshot()
        self.assertEqual(before,after)

    def sourced(self,text):
        from core.virtual_world import fingerprint
        mid=memory.save_message(self.cid,'user',text)
        with memory.database_connection() as c:row=c.execute('SELECT * FROM messages WHERE id=?',(mid,)).fetchone()
        return replace(self.task(),source=mid,source_digest=fingerprint(row)),mid

    def test_editing_a_later_source_restores_last_valid_plan_and_preference(self):
        aid=self.started(interest={'label':'折纸','preference':1,'reason':'纸边对齐更稳'})
        task,mid=self.sourced('最近想试另一种折法。')
        self.runtime.world.apply(task,self.continuing(aid,interest={'label':'折纸','preference':-1,'reason':'纸船两边折起太费劲'}),self.wall.timestamp())
        with memory.database_connection() as c:c.execute("UPDATE messages SET content='这段内容已经改掉了' WHERE id=?",(mid,))
        snap=self.runtime.world.snapshot();active=snap['activities'][0]
        self.assertEqual(active['next_step'],'把纸船两边折起');self.assertEqual(active['stage'],1)
        self.assertEqual(snap['interests'][0]['preference'],1)
        self.assertEqual(len(snap['interests'][0]['experiences']),1)

    def test_deleting_completion_source_does_not_leave_false_completed_state(self):
        aid=self.started();self.apply(self.continuing(aid))
        task,mid=self.sourced('试完最后一步再来聊。')
        self.runtime.world.apply(task,plan(action='complete',activity_id=aid,step_taken='把纸船底部撑开',
            progress='把纸船底部撑开并放稳',next_step='',outcome='finished'),self.wall.timestamp())
        with memory.database_connection() as c:c.execute('DELETE FROM messages WHERE id=?',(mid,))
        snap=self.runtime.world.snapshot()
        self.assertEqual(snap['activities'][0]['status'],'active')
        self.assertEqual(snap['activities'][0]['next_step'],'把纸船底部撑开')
        from core.life_projection import reconcile
        with memory.database_connection() as c:reconcile(c)
        self.assertIsNotNone(self.apply(plan(action='complete',activity_id=aid,step_taken='把纸船底部撑开',
            progress='把纸船底部撑开，这回稳稳站住了',next_step='',outcome='finished')))

    def test_private_task_cannot_commit_after_any_used_source_is_edited(self):
        task,mid=self.sourced('我最近喜欢折纸。');self.runtime.world.apply(task,plan(),self.wall.timestamp())
        self.runtime.world.claim(self.wall.timestamp()+1801)
        snap=self.runtime.world.snapshot()
        from core.life_projection import provenance
        with memory.database_connection() as c:
            snap['_provenance']=provenance(c)
            c.execute("UPDATE messages SET content='我撤回这句' WHERE id=?",(mid,))
        task=replace(self.task(),snapshot=snap,revision=snap['state']['revision'])
        aid=snap['activities'][0]['id']
        self.assertIsNone(self.runtime.world.apply(task,self.continuing(aid),self.wall.timestamp()+1802))

    def test_abandon_preserves_unfinished_goal_without_claiming_success(self):
        aid=self.started()
        eid=self.apply(plan(action='abandon',activity_id=aid,step_taken='',progress='纸边对不齐，先把这只纸船放下',
                            next_step='',outcome='blocked'))
        self.assertIsNotNone(eid)
        self.assertEqual(self.runtime.world.snapshot()['activities'][0]['status'],'abandoned')
        self.assertEqual(self.runtime.world.snapshot()['activities'][0]['done_when'],'纸船能立起来')

    def test_vague_next_step_is_not_durable_state(self):
        self.assertIsNone(self.apply(plan(next_step='继续')))
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_next_step_cannot_be_the_step_just_completed(self):
        self.assertIsNone(self.apply(plan(next_step='把纸对折并压平折线')))
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_internal_result_can_change_object_action_word_order(self):
        self.assertIsNotNone(self.apply(plan(step_taken='取下三本旧书',progress='旧书从顶层取下，放在手边',next_step='把旧书移到中间隔层')))

    def test_invalid_private_plan_gets_one_fresh_attempt_then_independent_review(self):
        from core.virtual_world import generate_plan
        from types import SimpleNamespace
        replies=[plan(next_step='继续'),plan(),{'decision':'ALLOW'}];calls=[]
        def chat(messages,**kw):
            calls.append(messages);return json.dumps(replies.pop(0),ensure_ascii=False)
        provider=SimpleNamespace(chat=chat,config=None)
        result=generate_plan(replace(self.task(),provider=provider),[],self.wall)
        self.assertEqual(result.error,'');self.assertIsNotNone(result.plan)
        self.assertEqual(len(calls),3)
        self.assertIn('下一步缺少具体动作',calls[1][0]['content'])
        self.assertIn('独立虚拟世界计划验证器',calls[2][0]['content'])

    def test_cancellation_during_private_plan_prevents_retry_and_storage(self):
        from core.virtual_world import generate_plan
        from types import SimpleNamespace
        task=self.task();calls=[]
        def chat(messages,**kw):
            calls.append(messages);task.cancelled.set();return json.dumps(plan())
        result=generate_plan(replace(task,provider=SimpleNamespace(chat=chat,config=None)),[],self.wall)
        self.assertEqual(result.error,'cancelled');self.assertIsNone(result.plan)
        self.assertEqual(len(calls),1);self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_small_model_selects_stage_before_constrained_event_and_review(self):
        from core.virtual_world import generate_plan
        from types import SimpleNamespace
        aid=self.started();calls=[]
        final=plan(action='complete',activity_id=aid,step_taken='把纸船两边折起',progress='把纸船两边折起，纸船立稳了',next_step='',outcome='finished')
        answers=[{'action':'complete'},final,{'decision':'ALLOW'}]
        def chat(messages,**kw):
            calls.append((messages,kw));return json.dumps(answers.pop(0),ensure_ascii=False)
        provider=SimpleNamespace(chat=chat,config=SimpleNamespace(provider='ollama',model='qwen3.5:2b'))
        result=generate_plan(replace(self.task(),provider=provider),[],self.wall)
        self.assertEqual(result.error,'');self.assertEqual(result.plan['action'],'complete')
        self.assertEqual(set(calls[0][1]['response_format']['properties']),{'action'})
        fields=calls[1][1]['response_format']['properties']
        self.assertEqual(fields['action']['enum'],['complete']);self.assertEqual(fields['next_step']['enum'],[''])
        self.assertIn('独立虚拟世界计划验证器',calls[2][0][0]['content'])

    def test_small_model_invalid_stage_does_not_generate_an_event(self):
        from core.virtual_world import generate_plan
        from types import SimpleNamespace
        self.started();calls=[]
        def chat(messages,**kw):calls.append(messages);return '{"action":"invent"}'
        provider=SimpleNamespace(chat=chat,config=SimpleNamespace(provider='ollama',model='qwen3.5:2b'))
        result=generate_plan(replace(self.task(),provider=provider),[],self.wall)
        self.assertEqual(result.error,'invalid_world_plan');self.assertIsNone(result.plan);self.assertEqual(len(calls),1)

    def test_small_model_cancelled_stage_does_not_start_event_generation(self):
        from core.virtual_world import generate_plan
        from types import SimpleNamespace
        self.started();task=self.task();calls=[]
        def chat(messages,**kw):calls.append(messages);task.cancelled.set();return '{"action":"complete"}'
        provider=SimpleNamespace(chat=chat,config=SimpleNamespace(provider='ollama',model='qwen3.5:2b'))
        result=generate_plan(replace(task,provider=provider),[],self.wall)
        self.assertEqual(result.error,'cancelled');self.assertIsNone(result.plan);self.assertEqual(len(calls),1)

    def test_reflection_does_not_fabricate_physical_steps_or_preference_evidence(self):
        aid=self.started(interest={'label':'折纸','preference':1,'reason':'纸边对齐更稳'})
        self.apply(plan(action='reflect',activity_id=aid,step_taken='',progress='想了想纸边不齐的问题',
                        thought='下次先对齐再压折线',interest={'label':'折纸','preference':-1,'reason':'纸边对齐太费劲'}))
        snap=self.runtime.world.snapshot()
        self.assertEqual(snap['activities'][0]['stage'],1)
        self.assertEqual(snap['interests'][0]['preference'],1)

    def test_rest_records_stay_private(self):
        aid=self.started();eid=self.apply(plan(action='rest',activity_id=aid,step_taken='',outcome='resting',
                                               progress='坐下歇一会儿',thought='手有点累',share=True))
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT wants_share FROM virtual_event WHERE id=?',(eid,)).fetchone()[0],0)

    def shared_activity(self):
        aid=self.started()
        mid=memory.save_message(self.cid,'assistant','我刚把纸对折，纸边总算对齐了。')
        with memory.database_connection() as c:
            eid=c.execute('SELECT id FROM virtual_event ORDER BY id DESC LIMIT 1').fetchone()[0]
            c.execute("INSERT INTO proactive_sent(send_key,action_id,message_id,conversation_id,checked_utc) VALUES('intent-fixture',999,?,?,?)",(mid,self.cid,self.wall.isoformat()))
            c.execute("UPDATE virtual_event SET shared_send_key='intent-fixture' WHERE id=?",(eid,))
        return aid

    def test_closing_already_shared_result_still_completes_but_stays_private(self):
        eid=self.apply(plan(done_when='纸边对齐',next_step='检查纸边对齐情况'))
        aid=self.runtime.world.snapshot()['activities'][0]['id']
        mid=memory.save_message(self.cid,'assistant','纸边总算对齐了。')
        with memory.database_connection() as c:
            c.execute("INSERT INTO proactive_sent(send_key,action_id,message_id,conversation_id,checked_utc) VALUES('close-fixture',998,?,?,?)",(mid,self.cid,self.wall.isoformat()))
            c.execute("UPDATE virtual_event SET shared_send_key='close-fixture' WHERE id=?",(eid,))
        closed=self.apply(plan(action='complete',activity_id=aid,step_taken='检查纸边对齐情况',
            progress=plan()['progress']+'，桌面很整洁',done_when='纸边对齐',next_step='',outcome='finished'))
        self.assertIsNotNone(closed)
        self.assertEqual(self.runtime.world.snapshot()['activities'][0]['status'],'completed')
        with memory.database_connection() as c:
            self.assertEqual(c.execute('SELECT wants_share FROM virtual_event WHERE id=?',(closed,)).fetchone()[0],0)
            # Old queued duplicate from a prior build is also invalidated.
            c.execute('UPDATE virtual_event SET wants_share=1 WHERE id=?',(closed,))
            self.assertFalse(VirtualWorld.event_valid(c,closed))

    def test_real_followup_proposal_is_inspiration_not_completed_progress(self):
        self.shared_activity()
        memory.save_message(self.cid,'user','那你接下来想试什么？')
        mid=memory.save_message(self.cid,'assistant','我打算把纸船两边折起，看看能不能站稳。')
        with memory.database_connection() as c:
            intent=dialogue_intent(c,self.cid,self.runtime.world.snapshot())
            self.assertEqual(intent['message_id'],mid)
            self.assertIn('我打算',intent['proposal']);self.assertTrue(intent_valid(c,intent,self.cid))
            c.execute("UPDATE messages SET content='换个主意' WHERE id=?",(mid,))
            self.assertFalse(intent_valid(c,intent,self.cid))
        self.assertEqual(len(self.runtime.world.snapshot()['events']),1)

    def test_changed_topic_does_not_become_an_activity_proposal(self):
        self.shared_activity()
        memory.save_message(self.cid,'user','换个话题，帮我解释一下 Python 闭包。')
        memory.save_message(self.cid,'assistant','我准备从一个函数例子开始。')
        with memory.database_connection() as c:self.assertIsNone(dialogue_intent(c,self.cid,self.runtime.world.snapshot()))

    def test_new_activity_stays_active_if_older_closure_source_is_deleted(self):
        aid=self.started();self.apply(self.continuing(aid))
        task,mid=self.sourced('折完这只纸船再做别的。')
        self.runtime.world.apply(task,plan(action='complete',activity_id=aid,step_taken='把纸船底部撑开',
            progress='把纸船底部撑开并放稳',next_step='',outcome='finished'),self.wall.timestamp())
        self.assertIsNotNone(self.apply(plan(title='画一张小地图')))
        with memory.database_connection() as c:c.execute('DELETE FROM messages WHERE id=?',(mid,))
        activities=self.runtime.world.snapshot()['activities']
        self.assertEqual(next(a for a in activities if a['id']==aid)['status'],'interrupted')
        self.assertEqual(sum(a['status']=='active' for a in activities),1)


class Waiting(unittest.TestCase):
    setUp=f.RuntimeTests.setUp
    advance=f.RuntimeTests.advance

    def scheduled(self):
        mid=memory.save_message(self.cid,'user','两分钟之后主动找我')
        with memory.database_connection() as c:c.execute('UPDATE messages SET created_at=? WHERE id=?',(self.wall.isoformat(),mid))
        self.runtime.autonomy.tick(self.cid,self.wall)
        with memory.database_connection() as c:return dict(c.execute("SELECT * FROM autonomy_thought WHERE kind='reminder'").fetchone())

    def test_original_callback_time_survives_retry_and_restart(self):
        from core.autonomous_presence import AutonomousPresence
        row=self.scheduled();self.runtime.autonomy.mark_attempt(row['id'])
        self.runtime.autonomy.finish_attempt(row['id'],'policy_denied',row['due']+10)
        again=AutonomousPresence(self.controller.presence.connection)
        with memory.database_connection() as c:
            original=c.execute('SELECT requested_due FROM autonomy_schedule_origin WHERE thought_id=?',(row['id'],)).fetchone()[0]
            self.assertEqual(original,row['due'])
            self.assertGreater(c.execute('SELECT due FROM autonomy_thought WHERE id=?',(row['id'],)).fetchone()[0],original)
        self.assertIn('原约定',again.schedule_summary(self.cid));self.assertIn('已尝试1次',again.schedule_summary(self.cid))

    def test_legacy_retry_deadline_is_reconstructed_from_real_source(self):
        from core.autonomy_waiting import initialize
        row=self.scheduled()
        with memory.database_connection() as c:
            c.execute('DELETE FROM autonomy_schedule_origin');c.execute("UPDATE autonomy_thought SET due=due+300,attempts=1 WHERE id=?",(row['id'],))
            initialize(c)
            self.assertEqual(c.execute('SELECT requested_due FROM autonomy_schedule_origin WHERE thought_id=?',(row['id'],)).fetchone()[0],row['due'])

    def test_edited_callback_source_does_not_show_old_promise(self):
        row=self.scheduled()
        with memory.database_connection() as c:c.execute("UPDATE messages SET content='不要再来找我' WHERE id=?",(row['source'],))
        self.assertEqual(self.runtime.autonomy.schedule_summary(self.cid),'')

    def test_retry_exhaustion_is_visible_without_changing_user_switch(self):
        row=self.scheduled()
        for _ in range(3):
            self.runtime.autonomy.mark_attempt(row['id']);self.runtime.autonomy.finish_attempt(row['id'],'generation_failed',row['due']+10)
        self.assertIn('本次重试已停止',self.runtime.autonomy.schedule_summary(self.cid))
        self.assertTrue(self.controller.user_settings.proactive_enabled)

    def test_life_wait_explains_next_planning_time_without_promising_a_message(self):
        from core.autonomy_waiting import life_wait
        self.runtime.world.claim(self.wall.timestamp())
        with memory.database_connection() as c:detail=life_wait(c,self.wall.timestamp())
        self.assertIn('下次构思不早于',detail)
        self.assertIn('不代表',detail)


class ExpressionAndPolicy(unittest.TestCase):
    def test_future_progress_does_not_become_a_completed_public_action(self):
        from core.expression_quality import prospective_issue,expression_issue
        progress='已拿起蓝色文件夹，准备归位。'
        self.assertEqual(prospective_issue('那个蓝色文件夹就归位啦。',progress),'ungrounded_expression')
        self.assertEqual(prospective_issue('我拿起了蓝色文件夹，打算把它归位。',progress),'')
        self.assertEqual(expression_issue('这样会顺手一点，不过',()),'malformed_expression')

    def test_scheduled_invitation_does_not_blame_user_for_not_arriving(self):
        from core.proactive_generation import acceptable,invitation_issue
        self.assertFalse(acceptable('怎么还没来？我都已经等两分钟啦。'))
        self.assertTrue(acceptable('我来啦，你平时更喜欢听哪种音乐？'))
        self.assertEqual(invitation_issue('突然这么晚了才来找我？','reminder'),'invalid_output')
        self.assertEqual(invitation_issue('我来找你聊聊音乐。','reminder'),'')
    def test_next_step_answer_keeps_saved_object_and_action(self):
        system='【与你这轮聊天有关的生活记忆】\n尚未完成的下一步打算："把纸船底部撑开"'
        self.assertEqual(life_reply_issue('我想把纸船底部撑开，看看能不能立稳。',system,'那你接下来想试什么？'),'')
        self.assertEqual(life_reply_issue('想换个花瓶拍拍照。',system,'那你接下来想试什么？'),'unrelated_life_plan')

    def test_private_world_does_not_gain_an_unrecorded_roommate(self):
        self.assertEqual(life_reply_issue('室友刚来借书。','【与你这轮聊天有关的生活记忆】整理自己的书架','后来呢？'),'unrecorded_life_detail')

    def test_future_proposal_can_paraphrase_saved_action(self):
        system='【与你这轮聊天有关的生活记忆】\n尚未完成的下一步打算："完成书籍分类并检查归位效果"'
        self.assertEqual(life_reply_issue('我想把书按用途分类，常用的先放在手边。',system,'那你接下来想试什么？'),'')
        self.assertEqual(life_reply_issue('准备检查一下效果。',system,'那你接下来想试什么？'),'unrelated_life_plan')

    def test_new_future_idea_can_branch_within_the_same_activity(self):
        system='【与你这轮聊天有关的生活记忆】\n正在延续的活动："给植物浇水"；地点："花园"\n尚未完成的下一步打算："给其他植物浇水"'
        self.assertEqual(life_reply_issue('想试试给花园里的兰花喷水。',system,'那你接下来想试什么？'),'')
        self.assertEqual(life_reply_issue('想去超市买一个新键盘。',system,'那你接下来想试什么？'),'unrelated_life_plan')

    def test_invitation_explanation_is_scoped_and_cannot_override_boundaries(self):
        from core.proactive_policy import validate
        from types import SimpleNamespace
        def chat(messages,**kw):
            captured.append(messages[0]['content']);return json.dumps(dict(decision='ALLOW',topic_ids=[],boundary_ids=[],evidence='synthetic'))
        captured=[];provider=SimpleNamespace(chat=chat,config=SimpleNamespace(provider='ollama'))
        validate(provider,'你平时喜欢听什么音乐？',0,(),json.dumps({'kind':'reminder'}),threading.Event(),autonomous=True)
        self.assertIn('简短兴趣问题是有效正文',captured[-1])
        validate(provider,'你平时喜欢听什么音乐？',0,(),json.dumps({'kind':'shared_memory'}),threading.Event(),autonomous=True)
        self.assertNotIn('简短兴趣问题是有效正文',captured[-1])
        proof=validate(provider,'要不要聊聊蛋糕？',0,(('b','cake','deny','global'),),json.dumps({'kind':'reminder'}),threading.Event(),autonomous=True)
        self.assertEqual(proof.decision,'DENY')


if __name__=='__main__':unittest.main()
