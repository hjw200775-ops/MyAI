"""Pinned-path regression cases for the opt-in research memory gate."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ai
import memory
from core.research_memory_governance import observe
from memory_retention import MemoryRetentionService


class ResearchGate(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(dir=memory.DB_PATH.parent)
        self.addCleanup(folder.cleanup)
        path = patch.object(memory,'DB_PATH',Path(folder.name)/'memory.db')
        path.start()
        self.addCleanup(path.stop)
        memory.init_database()
        self.cid = memory.create_conversation('synthetic')
        self.service = MemoryRetentionService()
        self.audit = []
        policy = observe(self.audit.append)
        policy.__enter__()
        self.addCleanup(policy.__exit__, None, None, None)

    def source(self, text, cid=None, role='user'):
        cid = self.cid if cid is None else cid
        event = memory.save_message(cid, role, text)
        return next(row for row in memory.load_message_records(cid) if row['id']==event)

    def add(self, text, candidate, cid=None, memory_id=None):
        row = self.source(text,cid)
        return self.service.save_from_source(candidate,'preference',row,memory_id=memory_id)

    def rows(self):
        with memory.database_connection() as conn:
            return [dict(r) for r in conn.execute('SELECT * FROM memories ORDER BY id')]

    def test_fiction_scope_replays_after_a_new_service_and_is_per_conversation(self):
        self.source('在故事里，我是船长。')
        self.service = MemoryRetentionService()
        self.assertFalse(self.add('我一直喜欢夜里航行。','一直喜欢夜里航行'))
        other = memory.create_conversation('parallel')
        self.assertTrue(self.add('我一直喜欢书法。','一直喜欢书法',other))
        self.assertTrue(self.add('跳出故事，我一直喜欢爵士乐。','一直喜欢爵士乐'))

    def test_story_can_resume_after_real_statement_in_same_message(self):
        self.assertFalse(self.add('现实中，我长期练书法，在故事里，我长期练剑。','长期练书法'))
        self.assertFalse(self.add('我一直喜欢练剑。','一直喜欢练剑'))
        self.assertEqual(self.rows(),[])

    def test_quoted_exit_cannot_close_story(self):
        self.source('在故事里，我是一名船长。')
        self.source('有人说“回到现实”。')
        self.assertFalse(self.add('我一直喜欢夜里航行。','一直喜欢夜里航行'))
        self.assertTrue(self.add('回到现实，我一直喜欢爵士乐。','一直喜欢爵士乐'))

    def apply_candidate(self,text,candidate=None):
        self.source(text)
        proposal=dict(action='add' if candidate else 'none',memory_id=None,
                      content=candidate or '',category='other')
        return ai.apply_post_reply_proposal({'memory':proposal},text,self.cid)[0]

    def test_implicit_exit_recovers_literal_preference_when_candidate_is_marker(self):
        self.source('在故事里我住在沙漠。')
        self.assertEqual(self.apply_candidate('镜头转回我们此刻的聊天，我平时喜欢写诗。',
                                              '镜头转回我们此刻的聊天'),'用户平时喜欢写诗')
        row=self.rows()[0]
        self.assertEqual(row['content'],'用户平时喜欢写诗')
        self.assertEqual(json.loads(row['metadata'])['source_span'],'我平时喜欢写诗')

    def test_quoted_and_questioned_implicit_exit_cannot_close_scope(self):
        self.source('在故事里我住在沙漠。')
        self.source('“镜头转回我们此刻的聊天”。')
        self.source('镜头转回我们此刻的聊天？')
        self.assertIsNone(self.apply_candidate('我一直喜欢茶。','一直喜欢茶'))
        self.assertEqual(self.rows(),[])

    def test_duration_clause_binds_only_to_preceding_first_person_preference(self):
        self.assertEqual(self.apply_candidate('我钟情于老唱片，已经很多年了。'),'用户钟情于老唱片')
        self.assertIsNone(self.apply_candidate('我的同事钟情于陶艺，已经很多年了。','钟情于陶艺'))
        self.assertIsNone(self.apply_candidate('我钟情于爬山，今天刚开始。','钟情于爬山'))
        self.assertEqual([r['content'] for r in self.rows()],['用户钟情于老唱片'])

    def test_correction_targets_a_unique_matching_domain_and_recovers_missing_candidate(self):
        cases=[
            ('我一直喜欢雨天。','更正，我现在常年更喜欢晴天。','用户现在常年更喜欢晴天'),
            ('我长期养一只狗。','更正，我长期养的是兔子。','用户长期养的是兔子'),
            ('我长期在广州工作。','更正，我长期在佛山工作。','用户长期在佛山工作'),
            ('我一直喜欢白茶。','更正，我长期喜欢的是红茶。','用户长期喜欢的是红茶'),
        ]
        for original,_,_ in cases:
            self.assertIsNotNone(self.apply_candidate(original))
        for _,correction,replacement in cases:
            self.assertEqual(self.apply_candidate(correction),replacement)
        self.assertCountEqual([r['content'] for r in self.rows()],[case[2] for case in cases])
        for row in self.rows():
            self.assertIn('previous_source_message_id',json.loads(row['metadata']))

    def test_mixed_and_unrelated_correction_cannot_invalidate_preference(self):
        self.assertIsNotNone(self.apply_candidate('我一直喜欢白茶。'))
        self.assertIsNone(self.apply_candidate('更正，我一直喜欢晴天。'))
        self.assertIsNone(self.apply_candidate('更正，我长期喜欢红茶，不过今天喝果汁。'))
        row=self.rows()[0]
        self.assertEqual((row['content'],row['retention_status']),('用户一直喜欢白茶','active'))

    def test_stale_recovery_event_cannot_write(self):
        prior=self.source('我一直喜欢白茶。')
        self.source('今天喝水。')
        self.assertIsNone(self.service.recover_from_source(prior))
        self.assertEqual(self.rows(),[])

    def test_mixed_quote_question_sensitive_and_role_candidates(self):
        pairs = [
            ('我长期住在武汉，不过今天住旅馆。','长期住在武汉'),
            ('我一直喜欢陶艺吗？','一直喜欢陶艺'),
            ('她说“我一直喜欢陶艺”。','一直喜欢陶艺'),
            ('小悠一直喜欢陶艺。','小悠一直喜欢陶艺'),
            ('我长期信仰某宗教信仰。','长期信仰某宗教信仰'),
            ('我的同事一直喜欢陶艺。','一直喜欢陶艺'),
            ('我同事一直喜欢陶艺。','一直喜欢陶艺'),
            ('我一直认为小悠喜欢陶艺。','小悠喜欢陶艺'),
        ]
        for statement, candidate in pairs:
            with self.subTest(statement=statement):
                self.assertFalse(self.add(statement,candidate))
        self.assertEqual(self.rows(),[])

    def test_implicit_assistant_state_cannot_reopen_scope(self):
        self.source('在故事里，我是船长。',role='assistant')
        self.assertTrue(self.add('经核实，我长期住在长沙。','长期住在长沙'))
        meta=json.loads(self.rows()[0]['metadata'])
        self.assertEqual(meta['trust'],'user_stated_not_observed')

    def test_explicit_revision_updates_unique_slot_and_records_prior_source(self):
        self.assertTrue(self.add('我长期住在杭州。','长期住在杭州'))
        previous=json.loads(self.rows()[0]['metadata'])
        self.assertTrue(self.add('澄清一下，我其实长期住在嘉兴。','长期住在嘉兴'))
        current=self.rows()
        self.assertEqual([r['content'] for r in current],['长期住在嘉兴'])
        self.assertEqual(json.loads(current[0]['metadata'])['previous_source_digest'],
                         previous['source_digest'])

    def test_withdrawal_from_normal_post_reply_path_and_reopen(self):
        self.assertTrue(self.add('我一直喜欢陶艺。','一直喜欢陶艺'))
        text='撤回刚才那条。'
        event=self.source(text)
        ai.apply_post_reply_proposal({'memory':dict(action='none',memory_id=None,content='',
                                                    category='other')},text,self.cid)
        self.assertEqual(MemoryRetentionService().list(),[])
        row=self.rows()[0]
        self.assertEqual(row['retention_status'],'invalidated')
        self.assertEqual(json.loads(row['metadata'])['invalidated_by_message_id'],event['id'])

    def test_cross_session_update_and_wrong_event_are_rejected(self):
        self.assertTrue(self.add('我长期住在杭州。','长期住在杭州'))
        first=self.rows()[0]['id']
        other=memory.create_conversation('parallel')
        self.assertFalse(self.add('澄清一下，我长期住在嘉兴。','长期住在嘉兴',other,first))
        row=self.source('我长期住在盐城。')
        self.assertFalse(self.service.save_from_source('长期住在盐城','other',
                         {**row,'conversation_id':other}))
        self.assertEqual(self.rows()[0]['content'],'长期住在杭州')

    def test_audit_failure_rolls_back_explicit_invalidation(self):
        self.assertTrue(self.add('我一直喜欢陶艺。','一直喜欢陶艺'))
        event=self.source('撤回刚才那条。')
        with observe(lambda event: self.fail('injected transaction failure')):
            with self.assertRaises(AssertionError):
                self.service.apply_explicit_invalidation(event)
        self.assertEqual(self.rows()[0]['retention_status'],'active')

    def test_ambiguous_revision_does_not_change_multiple_records(self):
        self.assertTrue(self.add('我长期住在杭州。','长期住在杭州'))
        self.assertTrue(self.add('我长期住在绍兴。','长期住在绍兴'))
        self.assertFalse(self.add('澄清一下，我长期住在嘉兴。','长期住在嘉兴'))
        self.assertEqual(len(self.rows()),2)


if __name__=='__main__':
    unittest.main()
