"""Slice B closeout: synthetic sources, fake validators, transactional receipts."""
import json
import threading
import unittest
from unittest.mock import patch
import presence_a_test as a
import memory
from core.presence import PresenceRepository
from core.proactive_policy import validate, matches


class Closeout(unittest.TestCase):
    setUp = a.SliceA.setUp
    rows = a.SliceA.rows

    def input(self, text, cid=None):
        self.repo.accept(text)
        mid = memory.save_message(cid or self.cid, 'user', text)
        self.repo.record_topic_input(mid)
        return mid

    def opening(self):
        return self.input('我们聊聊蛋糕')

    def soft(self):
        return self.input('哈哈，先不聊蛋糕啦，我想玩会儿')

    def commit(self, source, key='soft'):
        policy = self.repo.reply_policy(source)
        return self.repo.commit_reply(key, source, self.cid, policy.soft_text, policy.revision)

    def test_soft_needs_explicit_episode_and_light_context(self):
        self.soft()
        self.assertEqual(self.repo.reply_policy(self.soft()).soft_text, '')
        self.opening()
        self.assertTrue(self.repo.reply_policy(self.soft()).soft_text)

    def test_ambiguous_soft_remains_refusal(self):
        self.opening()
        self.input('先不聊蛋糕啦，我想玩会儿')
        self.assertFalse(self.repo.can_generate())

    def test_once_across_restart_and_conversation(self):
        self.opening(); source = self.soft()
        self.assertIsNotNone(self.commit(source))
        self.repo = PresenceRepository(now=self.repo.now)
        other = memory.create_conversation()
        source = self.input('哈哈，先不聊蛋糕啦，我想玩会儿', other)
        self.assertEqual(self.repo.reply_policy(source).soft_text, '')

    def test_exact_receipt_replay(self):
        self.opening(); source = self.soft()
        first = self.commit(source)
        self.assertEqual(first, self.commit(source))
        self.assertEqual(len(self.rows()), 1)

    def test_two_candidates_only_one_commits(self):
        self.opening(); source = self.soft()
        self.assertIsNotNone(self.commit(source, 'a'))
        self.assertIsNone(self.commit(source, 'b'))

    def test_body_failure_rolls_back_consumption(self):
        self.opening(); source = self.soft()
        with patch('memory.save_message_in_transaction', side_effect=RuntimeError('synthetic')):
            with self.assertRaises(RuntimeError): self.commit(source)
        self.assertIsNotNone(self.commit(source))

    def test_clear_refusal_invalidates_pending_soft(self):
        self.opening(); source = self.soft(); policy = self.repo.reply_policy(source)
        self.repo.accept('别说蛋糕了好吗')
        self.assertIsNone(self.repo.commit_reply('late', source, self.cid, policy.soft_text, policy.revision))
        self.assertFalse(self.repo.can_generate())

    def test_only_explicit_new_discussion_resets_episode(self):
        self.opening(); self.commit(self.soft())
        self.input('蛋糕真好看')
        self.assertEqual(self.repo.reply_policy(self.soft()).soft_text, '')
        self.opening()
        self.assertTrue(self.repo.reply_policy(self.soft()).soft_text)

    def test_refusal_survives_explicit_new_discussion(self):
        self.opening(); self.repo.accept('以后不要主动问我蛋糕')
        self.opening()
        self.assertEqual(self.repo.reply_policy(self.soft()).soft_text, '')

    def test_free_body_cannot_replace_soft_template(self):
        self.opening(); source = self.soft()
        self.assertIsNone(self.repo.commit_reply('bad',source,self.cid,'快回来聊蛋糕',self.repo.revision()))


class Gate(unittest.TestCase):
    def provider(self, value):
        class Fake:
            def chat(self, messages, **kwargs):
                return json.dumps(value, ensure_ascii=False)
        return Fake()

    def check(self, value, text='祝你面试顺利。', boundaries=()):
        return validate(self.provider(value), text, 7, boundaries, '明天面试', threading.Event())

    def allow(self, **kw):
        return self.check(dict(decision='ALLOW',topic_ids=[],boundary_ids=[],evidence=''), **kw)

    def test_allow_bound_to_body_and_revision(self):
        proof = self.allow()
        self.assertTrue(matches(proof,'祝你面试顺利。',7))
        self.assertFalse(matches(proof,'其他正文',7))
        self.assertFalse(matches(proof,'祝你面试顺利。',8))
        self.assertFalse(matches(None,'祝你面试顺利。',7))

    def test_invalid_or_uncertain_fails_closed(self):
        for value in ({}, dict(decision='UNCERTAIN',topic_ids=[],boundary_ids=[],evidence=''),
                      dict(decision='ALLOW',topic_ids=['unknown'],boundary_ids=[],evidence='')):
            self.assertNotEqual(self.check(value).decision,'ALLOW')

    def test_alias_and_cross_topic_evasion(self):
        boundaries = (('b','study','stop_current','all'),)
        self.assertNotEqual(self.allow(text='该准备考试准备了',boundaries=boundaries).decision,'ALLOW')
        value = dict(decision='ALLOW',topic_ids=['study','cake'],boundary_ids=[],evidence='')
        self.assertNotEqual(self.check(value,text='虚拟蛋糕故事',boundaries=boundaries).decision,'ALLOW')

    def test_pressure_is_denied_even_when_validator_allows(self):
        self.assertNotEqual(self.allow(text='不回我就是不在乎我').decision,'ALLOW')

    def test_provider_failure_is_uncertain(self):
        class Fake:
            def chat(self,*args,**kw): raise TimeoutError()
        proof = validate(Fake(),'正文',1,(),'来源',threading.Event())
        self.assertEqual(proof.decision,'UNCERTAIN')


class PipelineGate(unittest.TestCase):
    from active_companion_test import PipelineTests as _P
    def setUp(self):
        a.SliceA.setUp(self)
        self._P.setUp(self)
    close = _P.close
    prepare = _P.prepare
    finish = _P.finish
    sent = _P.sent

    def test_actual_sender_requires_independent_validation(self):
        self.prepare(); self.finish()
        self.assertEqual(self.sent(),1)
        self.assertEqual(len(self.provider.calls),1)
        self.assertEqual(len(self.provider.validation_calls),1)
        self.assertNotEqual(self.provider.validation_calls[0][0],threading.get_ident())

    def test_uncertain_actual_sender_is_silent_without_retry(self):
        original = self.provider.chat
        def chat(messages, **kw):
            if '独立主动消息策略验证器' in messages[0]['content']:
                return '{}'
            return original(messages, **kw)
        self.provider.chat = chat
        request = self.prepare(); self.finish()
        self.assertEqual(self.sent(),0)
        self.assertEqual(self.runtime.timeline.get(request.ticket.action_id)['status'],'cancelled')
        self.assertEqual(len(self.provider.calls),1)

    def test_missing_or_changed_proof_cannot_commit(self):
        from dataclasses import replace
        self.prepare(); self.threads.run()
        result = self.runtime.queue.get_nowait()
        self.runtime.queue.put(replace(result, proof=None))
        self.runtime.pump()
        self.assertEqual(self.sent(),0)

    def test_changed_body_cannot_reuse_validation(self):
        from dataclasses import replace
        self.prepare(); self.threads.run()
        result = self.runtime.queue.get_nowait()
        self.runtime.queue.put(replace(result,text='另一个正文'))
        self.runtime.pump()
        self.assertEqual(self.sent(),0)

    def test_boundary_revision_changes_discard_result(self):
        self.prepare(); self.threads.run()
        self.controller.presence.accept('别提作业')
        self.runtime.pump()
        self.assertEqual(self.sent(),0)

    def test_provider_changes_after_validation_discard(self):
        self.prepare(); self.threads.run()
        self.selected = object()
        self.runtime.pump()
        self.assertEqual(self.sent(),0)

    def test_session_changes_after_validation_discard(self):
        self.prepare(); self.threads.run()
        self.controller.new_conversation(); self.controller.switch_conversation(self.cid)
        self.runtime.pump()
        self.assertEqual(self.sent(),0)


if __name__ == '__main__': unittest.main()
