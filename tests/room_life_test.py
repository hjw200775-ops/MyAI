"""Controlled-clock acceptance of room activity, authority and inbox delivery."""
import json
import unittest
from dataclasses import replace

import autonomous_presence_test as fixture
import memory
from core.active_companion import UIState
from core.short_reading import STEP, invitation


class RoomLifeTests(unittest.TestCase):
    setUp = fixture.RuntimeTests.setUp
    advance = fixture.RuntimeTests.advance
    user = fixture.RuntimeTests.user
    sent = fixture.RuntimeTests.sent
    finish = fixture.RuntimeTests.finish

    def invite(self, text='小悠，你去看一会儿书吧，读完告诉我。'):
        mid = self.user(text)
        self.runtime.user_message_saved()
        return mid

    def test_progress_is_relative_to_material_and_activity(self):
        from core.short_reading import material_issue, TITLE
        from core.grounded_dialogue import activity_conflict
        from core.virtual_world import user_clues
        self.assertTrue(material_issue('整理书架','从《雨后的窗台》第三段抽出一张纸'))
        self.assertFalse(material_issue(TITLE,'这篇文章没有第三段。'))
        self.assertFalse(material_issue(TITLE,'想到《另一篇》第三段。'))
        self.assertTrue(material_issue(TITLE,'我刚翻到《雨后的窗台》第一章。'))
        self.assertFalse(material_issue(TITLE,'在想《另一本》第一章。'))
        self.assertFalse(material_issue('写诗','完成第三段'))
        record=dict(place='书桌旁',progress='摊开了画纸。')
        self.assertTrue(activity_conflict('我正坐在沙发上。',record))
        self.assertTrue(activity_conflict('我刚画了两笔。',record))
        self.assertFalse(activity_conflict('我想试试能画出什么来。',record))
        self.assertTrue(activity_conflict('我拿你买的蓝色信封垫在画纸底下。',record))
        self.assertFalse(activity_conflict('你买的蓝色信封让我想到海边。',record))
        self.assertFalse(activity_conflict('如果我拿你买的信封来装画呢？',record))
        self.assertFalse(activity_conflict('我拿你寄来的信封垫着纸。',dict(progress='接过你寄来的信封，垫着纸。')))
        self.assertEqual(user_clues([dict(role='user',content='今天翻出几张浅蓝色的彩纸。我喜欢能浮起来的纸船。')]),['我喜欢能浮起来的纸船。'])

    def test_room_destination_and_executed_first_step_agree(self):
        from core.room_activities import activity_place,executed_event
        plan=dict(title='整理书架',place='书桌旁',action='start',step_taken='收好几本书',
                  progress='我看见了书中的麻雀')
        actual=executed_event(plan,None)
        self.assertEqual(activity_place(plan['title'],plan['place']),'书架旁')
        self.assertIn('书架旁',actual['step_taken'])
        self.assertNotIn('麻雀',actual['progress'])

    def test_replacement_keeps_its_real_user_message_in_projection(self):
        self.invite()
        text='先放下书，去桌边画一会儿吧。'
        self.user(text)
        self.runtime.user_message_saved()
        active=[a for a in self.runtime.world.snapshot()['activities'] if a['status']=='active']
        self.assertEqual([a.get('change_request') for a in active],[text])

    def passage(self):
        self.advance(STEP)
        self.runtime.evaluate()

    def events(self):
        return self.runtime.world.snapshot()['events']

    def feedback_writer(self):
        original = self.model.chat

        def chat(messages, **options):
            if '读后感' in messages[0]['content']:
                return json.dumps({'引文': '把自己的影子踩散了', '感想': '我喜欢这个踩字，读起来特别轻快。'}, ensure_ascii=False)
            return original(messages, **options)
        self.model.chat = chat

    def test_night_invitation_progresses_in_background_while_muted_then_resumes_once(self):
        self.wall = self.wall.replace(hour=23)
        self.delivery.previous = None
        self.feedback_writer()
        self.invite()
        self.runtime.user_message_saved()
        self.assertEqual([e['kind'] for e in self.events()], ['start'])
        self.user('小悠，请安静一会儿。')
        self.ui = UIState('', False, True)
        self.passage()
        self.passage()
        self.assertEqual([e['kind'] for e in self.events()], ['start','continue','complete'])
        self.advance(40)
        self.runtime.evaluate()
        self.assertEqual(self.runtime.status_info.code, 'mute')
        self.assertEqual(self.sent(), 0)
        self.assertFalse(self.jobs.jobs)
        self.user('恢复主动交流。')
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.inflight, self.runtime.status)
        self.finish()
        self.assertEqual(self.sent(), 1)
        self.assertFalse(self.runtime.notification_allowed())
        self.runtime.evaluate()
        self.assertEqual(self.sent(), 1)
        self.assertTrue(self.events()[-1]['shared_send_key'])

    def test_draft_defers_result_but_does_not_freeze_reading(self):
        self.invite()
        self.ui = UIState('还没写完', True)
        self.passage()
        self.passage()
        self.assertEqual(self.events()[-1]['kind'], 'complete')
        self.assertEqual(self.sent(), 0)
        self.assertFalse(self.jobs.jobs)

    def test_background_denied_preserves_unread_page(self):
        self.invite()
        self.controller.user_settings = replace(self.controller.user_settings, background_proactive_enabled=False)
        self.ui = UIState('', False, True)
        self.passage()
        self.assertEqual([e['kind'] for e in self.events()], ['start'])
        self.ui = UIState('', True)
        self.runtime.evaluate()
        self.assertEqual(self.events()[-1]['kind'], 'continue')

    def test_withdrawn_source_never_completes_or_sends(self):
        mid = self.invite()
        with memory.database_connection() as conn:
            conn.execute("UPDATE messages SET content='撤回' WHERE id=?", (mid,))
        self.passage()
        self.assertFalse(self.events())
        self.assertEqual(self.sent(), 0)
        with memory.database_connection() as conn:
            self.assertTrue(conn.execute('SELECT 1 FROM virtual_life_quarantine').fetchone())

    def test_delayed_feedback_belongs_only_to_original_chat(self):
        self.feedback_writer()
        self.invite()
        self.passage()
        self.passage()
        original = self.cid
        self.controller.new_conversation('新聊天')
        self.advance(40)
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.inflight)
        self.assertEqual(self.runtime.inflight.ticket.conversation_id, original)
        self.finish()
        with memory.database_connection() as c:
            recipients = list(c.execute('SELECT conversation_id FROM proactive_sent'))
        self.assertEqual([r[0] for r in recipients], [original])

    def test_current_question_uses_phase_and_rejects_old_or_foreign_progress(self):
        from core.grounded_dialogue import activity_question,activity_conflict
        from core.grounded_dialogue import source_facts
        self.invite('小悠，去看会儿书吧。')
        def facts():
            world=self.runtime.world.snapshot()
            return source_facts(world,world['events'][-1]['id'])
        active=facts()
        self.assertEqual(activity_question(active,'你在干什么？'),'status')
        self.assertFalse(activity_conflict('正在看《雨后的窗台》。',active))
        self.assertTrue(activity_conflict('已经读完了。',active))
        self.assertTrue(activity_conflict('你在读这篇短文。',active))
        self.invite('先暂停阅读。')
        paused=facts()
        self.assertTrue(activity_conflict('我正在看书。',paused))
        self.assertEqual(paused['phase'],'waiting')
        self.invite('继续刚才的阅读吧。')
        self.assertTrue(activity_conflict('刚停下。',facts()))
        self.assertEqual(facts()['event_kind'],'continue')

    def test_restart_restores_only_unattempted_current_feedback(self):
        from core.life_recovery import start
        self.invite()
        self.passage()
        self.passage()
        event=self.events()[-1]['id']
        with memory.database_connection() as c:
            start(c,self.wall.timestamp()+40)
            self.assertTrue(self.runtime.world.event_valid(c,event))
            status=c.execute("SELECT status,attempts FROM autonomy_thought WHERE world_event=?",(event,)).fetchone()
            self.assertEqual(tuple(status),('held',0))
            self.assertFalse(c.execute("SELECT 1 FROM proactive_sent").fetchone())

    def test_optional_result_promise_and_later_cancellation(self):
        from core.activity_arrangements import arrangement,record
        from core.short_reading import expected_result
        self.invite('小悠，去看会儿书吧。')
        aid=self.events()[-1]['activity_id']
        with memory.database_connection() as c:
            self.assertIsNone(arrangement(c,aid))
        mid=memory.save_message(self.cid,'assistant','等我看完再来找你聊。')
        with memory.database_connection() as c:
            record(c,self.cid,mid)
            self.assertEqual(arrangement(c,aid),'promised')
        self.passage()
        self.passage()
        event=self.events()[-1]['id']
        with memory.database_connection() as c:
            self.assertTrue(expected_result(c,event))
        self.invite('不用再告诉我。')
        with memory.database_connection() as c:
            self.assertFalse(expected_result(c,event))
            self.assertFalse(self.runtime.world.event_valid(c,event))

    def test_private_reading_and_non_requests(self):
        for text in ('我一直喜欢读书。','你最近读过什么书？','如果你去看书呢？',
                     '故事里，你去看一会儿书吧。','他说：“去读书吧。”','你别去读书了。','你看书吗？','看书，是一种爱好。'):
            self.assertIsNone(invitation(text), text)
        self.assertEqual(invitation('小悠，有空的时候我想听你聊聊最近读的书。你可以自己挑一本。'), 'shared')
        self.invite('你去看会儿书吧，不用告诉我。')
        self.passage()
        self.passage()
        with memory.database_connection() as conn:
            self.assertEqual(conn.execute("SELECT wants_share FROM virtual_event WHERE kind='complete'").fetchone()[0],0)
        self.assertEqual(self.sent(),0)


if __name__ == '__main__':
    unittest.main()
