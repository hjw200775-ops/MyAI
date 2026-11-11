"""Exact source deletion dependencies; synthetic DB, no live providers."""
import unittest
import uuid
from unittest.mock import patch
import presence_a_test as a
import memory
from core.presence import PresenceRepository


EVIDENCE = '蛋糕是送人的礼物，收礼的人更看重外观'


class DeletionLoop(unittest.TestCase):
    setUp = a.SliceA.setUp
    pipeline = a.SliceA.pipeline
    advance = a.SliceA.advance
    deliver = a.SliceA.deliver
    rows = a.SliceA.rows

    def input(self,text,cid=None):
        event = uuid.uuid4().hex
        self.repo.accept(text,event)
        mid = memory.save_message(cid or self.cid,'user',text)
        self.repo.record_topic_input(mid,event_id=event)
        return mid

    def delete(self,mid):
        with self.repo.connection() as c:
            c.execute('DELETE FROM messages WHERE id=?',(mid,))

    def table(self,name):
        with self.repo.connection() as c:
            return [tuple(x) for x in c.execute('SELECT * FROM '+name+' ORDER BY rowid')]

    def test_revision_physically_removed_but_profile_kept(self):
        mid = self.input(EVIDENCE)
        self.delete(mid)
        self.assertEqual(self.table('presence_opinion_revision'),[])
        self.assertTrue(self.table('presence_topic'))

    def test_message_deletion_cleans_only_matching_conversation(self):
        other = memory.create_conversation()
        mid = self.input(EVIDENCE)
        self.input(EVIDENCE,other)
        before = self.table('presence_opinion_revision')[-1]
        self.delete(mid)
        self.assertEqual(self.table('presence_opinion_revision'),[before])

    def test_deleted_dominant_attention_source_is_not_refilled(self):
        mid = self.input(EVIDENCE)
        self.delete(mid)
        score = self.repo.attention_snapshot(self.cid)[0]['score']
        self.assertEqual(score,0)
        self.assertIsNone(self.repo.intent(self.cid))

    def test_older_source_does_not_erase_new_independent_attention(self):
        mid = self.input('蛋糕有什么口味？')
        self.input(EVIDENCE)
        before = self.table('presence_attention')
        self.delete(mid)
        self.assertEqual(self.table('presence_attention'),before)

    def test_current_social_source_is_revoked_but_later_other_source_is_not(self):
        first = self.input('你好')
        other = memory.create_conversation()
        second = self.input('你好呀',other)
        before = self.table('presence_social')
        self.delete(first)
        self.assertEqual(self.table('presence_social'),before)
        self.delete(second)
        self.assertEqual(self.repo.social_snapshot()['drive'],0)

    def test_feedback_source_removed_without_boundary_removal(self):
        r = self.pipeline(welcome=False); self.deliver(r)
        mid = self.input('以后别提蛋糕了')
        boundaries = self.table('presence_boundary')
        self.assertTrue(self.table('presence_topic_feedback'))
        self.delete(mid)
        self.assertEqual(self.table('presence_topic_feedback'),[])
        self.assertEqual(self.table('presence_boundary'),boundaries)

    def test_queued_private_body_is_redacted_and_cancelled(self):
        mid = self.input(EVIDENCE)
        r = self.pipeline(welcome=False); r.evaluate()
        self.assertTrue(any('送礼' in row[4] for row in self.table('presence_intent')))
        self.delete(mid)
        self.assertTrue(all(not row[4] for row in self.table('presence_intent')))
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT status FROM pending_actions').fetchone()[0],'cancelled')
        self.advance(3); r.evaluate()
        self.assertEqual(len(self.rows()),0)

    def test_ledger_quota_and_consumption_receipts_survive_conversation_deletion(self):
        r = self.pipeline(welcome=False); self.deliver(r)
        protected = {t:self.table(t) for t in ('proactive_quota','presence_attention_sent','presence_social_sent','presence_outreach')}
        with self.repo.connection() as c:
            ledger_before = c.execute('SELECT send_key,message_id FROM proactive_sent').fetchall()
        memory.delete_conversation(self.cid)
        for table,rows in protected.items(): self.assertEqual(self.table(table),rows)
        with self.repo.connection() as c:
            self.assertEqual([tuple(x) for x in c.execute('SELECT send_key,message_id FROM proactive_sent')], [tuple(x) for x in ledger_before])
            self.assertEqual(c.execute('SELECT message_deleted FROM proactive_sent').fetchone()[0],1)

    def test_conversation_delete_cleans_scoped_state_and_not_other_state(self):
        mid = self.input(EVIDENCE)
        other = memory.create_conversation(); self.input(EVIDENCE,other)
        other_attention = [row for row in self.table('presence_attention') if row[0]==other]
        memory.delete_conversation(self.cid)
        self.assertEqual([row for row in self.table('presence_attention') if row[0]==other],other_attention)
        self.assertFalse([row for row in self.table('presence_attention') if row[0]==self.cid])
        self.assertEqual(len(self.table('presence_opinion_revision')),1)

    def test_explicit_orphan_cleanup_is_idempotent_and_scoped(self):
        self.input(EVIDENCE)
        other = memory.create_conversation(); self.input(EVIDENCE,other)
        with self.repo.connection() as c:
            c.execute("INSERT INTO presence_opinion_revision VALUES(999999,?,'cake','stale','stale','b2-evidence-v1')",(self.cid,))
            c.execute("INSERT INTO presence_opinion_revision VALUES(999998,?,'cake','other stale','stale','b2-evidence-v1')",(other,))
        self.assertGreater(self.repo.cleanup_sources(self.cid),0)
        rev = self.repo.revision()
        self.assertEqual(self.repo.cleanup_sources(self.cid),0)
        self.assertEqual(self.repo.revision(),rev)
        self.assertTrue(any(row[0]==999998 for row in self.table('presence_opinion_revision')))

    def test_failed_delete_rolls_back_message_and_all_cleanup(self):
        mid = self.input(EVIDENCE)
        before = {t:self.table(t) for t in ('presence_opinion_revision','presence_attention','presence_social')}
        with self.repo.connection() as c:
            c.execute("""CREATE TRIGGER synthetic_failure BEFORE DELETE ON presence_opinion_revision
                BEGIN SELECT RAISE(ABORT,'synthetic failure'); END""")
        def drop_failure():
            with self.repo.connection() as c:
                c.execute('DROP TRIGGER IF EXISTS synthetic_failure')
        self.addCleanup(drop_failure)
        with self.assertRaises(Exception): self.delete(mid)
        for table,rows in before.items(): self.assertEqual(self.table(table),rows)
        with self.repo.connection() as c:
            self.assertTrue(c.execute('SELECT 1 FROM messages WHERE id=?',(mid,)).fetchone())

    def test_unattributed_legacy_attention_is_not_guessed(self):
        self.input(EVIDENCE)
        with self.repo.connection() as c:
            c.execute('DELETE FROM presence_attention_source')
            mid = c.execute('SELECT source_id FROM presence_opinion_revision').fetchone()[0]
        before = self.table('presence_attention')
        self.delete(mid)
        self.assertEqual(self.table('presence_attention'),before)

    def test_ordinary_reply_receipt_prevents_resurrecting_deleted_body(self):
        mid = self.input('你好')
        revision = self.repo.revision()
        body = self.repo.commit_reply('once',mid,self.cid,'已提交',revision)
        self.delete(body)
        self.repo.commit_reply('once',mid,self.cid,'已提交',self.repo.revision())
        self.assertEqual(len(self.rows()),0)

    def test_controller_records_source_dependency(self):
        self.controller.send(EVIDENCE)
        with self.repo.connection() as c:
            source_id = c.execute('SELECT id FROM messages WHERE role=\'user\'').fetchone()[0]
            self.assertTrue(c.execute('SELECT 1 FROM presence_input_source WHERE source_id=?',(source_id,)).fetchone())
        self.delete(source_id); self.jobs.run(); self.controller.poll()
        self.assertEqual(len(self.rows()),0)

    def test_deleted_conversation_cleanup_remains_idempotent_with_action_history(self):
        self.input(EVIDENCE)
        r = self.pipeline(welcome=False); r.evaluate()
        memory.delete_conversation(self.cid)
        revision = self.repo.revision()
        self.assertEqual(self.repo.cleanup_sources(self.cid),0)
        self.assertEqual(self.repo.cleanup_sources(self.cid),0)
        self.assertEqual(self.repo.revision(),revision)

    def test_legacy_canonical_pending_reference_is_backfilled(self):
        mid = self.input(EVIDENCE)
        r = self.pipeline(welcome=False); r.evaluate()
        with self.repo.connection() as c:
            c.execute('DELETE FROM presence_intent_source')
        self.repo.refresh_cleanup_hooks()
        self.delete(mid)
        self.assertTrue(all(not row[4] for row in self.table('presence_intent')))

    def test_assistant_outreach_deletion_cleans_feedback_without_refunding(self):
        r = self.pipeline(welcome=False); self.deliver(r)
        self.input('我同意你对蛋糕的看法')
        quota = self.table('proactive_quota')
        self.delete(self.rows()[0]['id'])
        self.assertEqual(self.table('presence_topic_feedback'),[])
        self.assertEqual(self.table('proactive_quota'),quota)

    def test_other_topic_attention_is_unchanged(self):
        import presence_b3_test as b3
        from character import PRESENCE_TOPICS
        self.repo = PresenceRepository(topic_specs=(*PRESENCE_TOPICS,b3.STUDY),now=self.repo.now)
        self.controller.presence = self.repo
        mid = self.input(EVIDENCE)
        self.input('作业已经交了')
        before = [row for row in self.table('presence_attention') if row[1]=='study']
        self.delete(mid)
        self.assertEqual([row for row in self.table('presence_attention') if row[1]=='study'],before)

    def test_unknown_commit_can_reconcile_after_conversation_deleted(self):
        r = self.pipeline(welcome=False); original = self.delivery.commit
        def fault(point):
            if point=='after_commit': raise OSError('synthetic lost receipt')
        with patch.object(self.delivery,'commit',side_effect=lambda *args,**kw:original(*args,**kw,fault=fault)):
            self.deliver(r)
        self.assertEqual(len(self.table('proactive_sent')),1)
        memory.delete_conversation(self.cid)
        r.reconcile_delivery()
        self.assertEqual(len(self.table('proactive_sent')),1)
        self.assertEqual(len(self.table('presence_social_sent')),1)

    def test_old_orphan_feedback_from_missing_outreach_body_is_cleaned(self):
        r = self.pipeline(welcome=False); self.deliver(r)
        self.input('我同意你对蛋糕的看法')
        quota = self.table('proactive_quota')
        with self.repo.connection() as c:
            c.execute('DROP TRIGGER presence_source_deleted')
            c.execute('DELETE FROM messages WHERE id=?',(self.rows()[0]['id'],))
        self.assertTrue(self.table('presence_topic_feedback'))
        self.assertGreater(self.repo.cleanup_sources(self.cid),0)
        self.assertEqual(self.table('presence_topic_feedback'),[])
        self.assertEqual(self.table('proactive_quota'),quota)
        self.assertEqual(self.repo.cleanup_sources(self.cid),0)

    def test_restart_backfills_old_pending_reference_even_if_source_is_gone(self):
        mid = self.input(EVIDENCE)
        r = self.pipeline(welcome=False); r.evaluate()
        with self.repo.connection() as c:
            c.execute('DELETE FROM presence_intent_source')
            c.execute('DROP TRIGGER presence_source_deleted')
            c.execute('DELETE FROM messages WHERE id=?',(mid,))
        restarted = PresenceRepository(now=self.repo.now)
        self.assertGreater(restarted.cleanup_sources(self.cid),0)
        self.assertTrue(all(not row[4] for row in self.table('presence_intent')))


if __name__=='__main__':
    unittest.main()
