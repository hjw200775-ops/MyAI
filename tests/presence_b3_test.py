"""Registry-driven multi-topic regression using synthetic topics and sources."""
import unittest
from dataclasses import replace
from unittest.mock import patch
import presence_a_test as a
import memory
from core.presence import PresenceRepository
from core.topic_policy import TopicPolicy, EvidenceRule


STUDY = TopicPolicy(
    topic='study', label='学习', source_ref='test:study:v1',
    stance='学习安排应留出休息时间', reason='合成测试偏好',
    opening='关于学习，我更倾向于合理安排休息。',
    evidence_rules=(EvidenceRule('作业已经交了', '作业已交时可以休息',
                                 '依据用户陈述作业已交，尚未核实', 'test:study:evidence:v1'),))


class MultiTopic(unittest.TestCase):
    setUp = a.SliceA.setUp
    pipeline = a.SliceA.pipeline
    advance = a.SliceA.advance
    deliver = a.SliceA.deliver
    rows = a.SliceA.rows

    def register(self):
        from character import PRESENCE_TOPICS
        self.specs = (*PRESENCE_TOPICS, STUDY)
        self.repo = PresenceRepository(topic_specs=self.specs,now=self.repo.now)
        self.controller.presence = self.repo

    def input(self, text, cid=None):
        self.repo.accept(text)
        mid = memory.save_message(cid or self.cid,'user',text)
        self.repo.record_topic_input(mid)
        return mid

    def states(self, cid=None):
        return {x['topic']:x for x in self.repo.topic_snapshot(conversation_id=cid or self.cid)}

    def feedback(self):
        with self.repo.connection() as c:
            return [dict(x) for x in c.execute('SELECT * FROM presence_topic_feedback ORDER BY source_id')]

    def test_registry_adds_topic_without_reducer_changes(self):
        self.register()
        self.assertEqual(set(self.states()), {'cake','study'})
        self.input('作业已经交了')
        self.assertIn('已交', self.states()['study']['stance'])

    def test_latest_revision_is_per_topic_not_per_conversation(self):
        self.register()
        self.input('蛋糕是送人的礼物，收礼的人更看重外观')
        self.input('作业已经交了')
        self.assertIn('送礼', self.states()['cake']['stance'])
        self.assertIn('已交', self.states()['study']['stance'])
        self.assertEqual(self.states(), {x['topic']:x for x in PresenceRepository(topic_specs=self.specs).topic_snapshot(conversation_id=self.cid)})

    def test_revision_source_ref_uses_rule_version(self):
        self.register(); self.input('作业已经交了')
        self.assertIn('test:study:evidence:v1', self.states()['study']['source_ref'])

    def test_other_topic_evidence_does_not_unpause_disagreement(self):
        self.register()
        r = self.pipeline(welcome=False); self.deliver(r)
        self.input('我不同意你对蛋糕的看法')
        self.input('作业已经交了')
        with self.repo.connection() as c:
            self.assertTrue(self.repo.topic_paused(c,self.cid,'cake'))
            self.assertFalse(self.repo.topic_paused(c,self.cid,'study'))

    def test_second_topic_feedback_is_attributed_to_sent_topic(self):
        self.register()
        self.input('别提蛋糕了')
        r = self.pipeline(welcome=False); self.deliver(r)
        self.assertIn('学习', self.rows()[0]['content'])
        self.input('我不同意你对学习的看法')
        self.assertEqual((self.feedback()[0]['topic'],self.feedback()[0]['kind']), ('study','disagreed'))
        self.advance(3601); self.deliver(r)
        self.assertEqual(len(self.rows()),1)

    def test_unrelated_agreement_never_accepts_sent_topic(self):
        self.register()
        r = self.pipeline(welcome=False); self.deliver(r)
        self.input('我同意你对学习的看法')
        self.assertEqual(self.feedback()[0]['topic'], 'cake')
        self.assertEqual(self.feedback()[0]['kind'], 'changed_topic')

    def test_all_topics_blocked_is_silent(self):
        self.register()
        self.input('别提蛋糕了，别提学习了')
        self.assertIsNone(self.repo.intent(self.cid))
        r = self.pipeline(welcome=False); self.deliver(r)
        self.assertEqual(len(self.rows()),0)

    def test_two_topics_compete_for_single_unanswered_slot(self):
        self.register()
        r = self.pipeline(welcome=False); self.deliver(r)
        self.advance(86401); self.deliver(r)
        self.assertEqual(len(self.rows()),1)
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_intent_topic').fetchone()[0],1)

    def test_deleted_source_only_reverts_its_topic(self):
        self.register()
        cake = self.input('蛋糕是送人的礼物，收礼的人更看重外观')
        self.input('作业已经交了')
        with self.repo.connection() as c:
            c.execute('DELETE FROM messages WHERE id=?',(cake,))
        self.assertNotIn('送礼',self.states()['cake']['stance'])
        self.assertIn('已交',self.states()['study']['stance'])

    def test_no_private_revision_leaks_to_other_conversation(self):
        self.register(); self.input('作业已经交了')
        self.assertNotIn('已交',self.states(memory.create_conversation())['study']['stance'])

    def test_quoted_negated_and_forced_claims_do_not_revise_second_topic(self):
        self.register()
        for text in ('“作业已经交了”','作业没有交','你必须同意我作业已经交了'):
            self.input(text)
        self.assertNotIn('已交',self.states()['study']['stance'])

    def test_duplicate_registry_topic_rejected_before_writes(self):
        with self.assertRaises(ValueError):
            PresenceRepository(topic_specs=(STUDY,STUDY))

    def test_topic_stage_and_mapping_roll_back_with_message(self):
        self.register(); self.input('别提蛋糕了')
        r = self.pipeline(welcome=False); r.evaluate(); self.advance(3)
        with patch('memory.save_message_in_transaction',side_effect=RuntimeError('synthetic crash')):
            r.evaluate()
        self.assertEqual(len(self.rows()),0)
        self.assertEqual(self.states()['study']['stage'],0)
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM proactive_quota').fetchone()[0],0)

    def test_invalid_cross_topic_definition_rejected_before_connection(self):
        for spec in (replace(STUDY, opening='聊聊蛋糕'),
                     replace(STUDY, opening='你好'),
                     replace(STUDY, evidence_rules=(EvidenceRule('嗯','学习可以休息','测试理由','test:v1'),))):
            with self.assertRaises(ValueError):
                PresenceRepository(connection=lambda:self.fail('must not open DB'),topic_specs=(spec,))

    def test_revised_topic_commits_stage_in_same_sender(self):
        self.register(); self.input('别提蛋糕了'); self.input('作业已经交了')
        r = self.pipeline(welcome=False); self.deliver(r)
        self.assertEqual(self.states()['study']['stage'],1)
        self.assertIn('已交',self.rows()[0]['content'])

    def test_legacy_unmapped_body_recovers_exact_topic(self):
        self.register(); self.input('别提蛋糕了')
        r = self.pipeline(welcome=False); self.deliver(r)
        with self.repo.connection() as c:
            c.execute('DELETE FROM presence_intent_topic')
        self.input('我同意你对学习的看法')
        self.assertEqual((self.feedback()[0]['topic'],self.feedback()[0]['kind']),('study','accepted'))

    def test_unknown_boundary_cannot_be_bypassed_by_other_topic(self):
        self.register(); self.input('这个话题别再聊了')
        r = self.pipeline(welcome=False); self.deliver(r)
        self.assertEqual(len(self.rows()),0)
        self.assertEqual(self.repo.topic_snapshot(conversation_id=self.cid),())


if __name__ == '__main__':
    unittest.main()
