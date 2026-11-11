"""Read-only memory evidence and bounded character consistency regressions."""
import copy
from datetime import datetime,timedelta,timezone
import importlib
import json
import threading
import unittest
from unittest.mock import Mock,patch

import ai
import memory
import emotion
from memory_retention import MemoryRetentionService
from core.epistemic import memory_records,source_digest,memory_current
from core import character_state as role


class MemoryEvidenceTests(unittest.TestCase):
    def setUp(self):
        memory.init_database()
        with memory.database_connection() as c:c.execute('DELETE FROM memories')
        self.cid=memory.create_conversation()
        self.now=datetime(2026,11,1,12,tzinfo=timezone.utc)
        self.clock=Mock();self.clock.now.side_effect=lambda:self.now
        self.retention=MemoryRetentionService(self.clock)

    def evidence(self):
        with patch('foundation_time.foundation_clock.now',side_effect=lambda:self.now),memory.database_connection() as c:
            return memory_records(c)

    def test_expired_active_memory_not_used_without_running_cleanup(self):
        mid=self.retention.save('明天计划散步','temporary_state_or_plan',ttl_seconds=10)
        self.now+=timedelta(seconds=10)
        with memory.database_connection() as c:before=dict(c.execute('SELECT * FROM memories WHERE id=?',(mid,)).fetchone())
        self.assertEqual(self.evidence(),[])
        with memory.database_connection() as c:self.assertEqual(before,dict(c.execute('SELECT * FROM memories WHERE id=?',(mid,)).fetchone()))

    def test_invalid_expiry_not_accepted_as_permanent(self):
        mid=self.retention.save('喜欢音乐','preference',category='preference')
        with memory.database_connection() as c:c.execute("UPDATE memories SET expires_at='broken' WHERE id=?",(mid,))
        self.assertEqual(self.evidence(),[])

    def test_unexpired_and_permanent_memories_remain_available(self):
        self.retention.save('明天计划散步','temporary_state_or_plan',ttl_seconds=10)
        self.retention.save('喜欢音乐','preference',category='preference')
        self.assertEqual(len(self.evidence()),2)

    def automatic_address(self):
        mid=memory.save_message(self.cid,'user','我住在上海。')
        with memory.database_connection() as c:source=dict(c.execute('SELECT * FROM messages WHERE id=?',(mid,)).fetchone())
        self.assertTrue(self.retention.save_from_source('用户住在上海','identity',source))
        return mid

    def test_said_it_wrong_correction_invalidates_automatic_old_address(self):
        self.automatic_address()
        memory.save_message(self.cid,'user','说错了，我住在杭州。')
        self.assertEqual(self.evidence(),[])

    def test_same_correction_applies_to_manual_memory(self):
        memory.save_memory('用户住在上海','identity')
        memory.save_message(self.cid,'user','说错了，我住在杭州。')
        self.assertEqual(self.evidence(),[])

    def test_unrelated_correction_does_not_erase_old_fact(self):
        self.automatic_address()
        memory.save_message(self.cid,'user','说错了，我的名字是小明。')
        self.assertEqual(len(self.evidence()),1)

    def test_deleted_or_edited_source_still_invalidates_memory(self):
        mid=self.automatic_address()
        with memory.database_connection() as c:c.execute("UPDATE messages SET content='这条已经改掉了' WHERE id=?",(mid,))
        self.assertEqual(self.evidence(),[])

    def test_module_reload_does_not_resurrect_expired_memory(self):
        self.retention.save('明天计划散步','temporary_state_or_plan',ttl_seconds=10)
        self.now+=timedelta(seconds=11)
        import core.epistemic as epistemic
        importlib.reload(epistemic)
        self.assertEqual(self.evidence(),[])

    def test_active_and_direct_evidence_agree_on_expiry_without_cleanup(self):
        from core.active_companion import ActiveCompanion,Source
        self.retention.save('明天计划散步','temporary_state_or_plan',ttl_seconds=10)
        self.now+=timedelta(seconds=10)
        with memory.database_connection() as c:
            active=ActiveCompanion._memories(object(),c,Source(0,'明天计划散步','synthetic'),self.now)
        self.assertEqual(active,())
        self.assertEqual(self.evidence(),[])

    def test_hypothetical_correction_does_not_invalidate_real_memory(self):
        self.automatic_address()
        memory.save_message(self.cid,'user','如果我说错了，我住在杭州呢？')
        self.assertEqual(len(self.evidence()),1)

    def test_correction_preserves_unrelated_span_from_same_message(self):
        mid=memory.save_message(self.cid,'user','我喜欢音乐，我住在上海。')
        with memory.database_connection() as c:source=dict(c.execute('SELECT * FROM messages WHERE id=?',(mid,)).fetchone())
        self.assertTrue(self.retention.save_from_source('用户喜欢音乐','preference',source))
        self.assertTrue(self.retention.save_from_source('用户住在上海','identity',source))
        memory.save_message(self.cid,'user','说错了，我住在杭州。')
        self.assertEqual([r['text'] for r in self.evidence()],['用户喜欢音乐'])


def world():
    items=[{'label':'临时兴趣'+str(i),'preference':.6,'reason':'一个暂时的想法','stability':'temporary'} for i in range(4)]
    items.append({'label':'折纸','preference':.8,'reason':'纸边对齐折起来稳','stability':'stable'})
    return {'interests':items,'events':[]}


class CharacterEvidenceTests(unittest.TestCase):
    def test_stable_preference_beyond_four_details_still_prevents_flip(self):
        state=role.packet(world(),emotion.DEFAULTS)
        self.assertEqual(len(state['preferences']),4)
        self.assertEqual(role.reply_issue('我一直不喜欢折纸。',state),'unsupported_character_flip')

    def test_temporary_preference_does_not_become_permanent_constraint(self):
        state=role.packet(world(),emotion.DEFAULTS)
        self.assertEqual(role.reply_issue('我一直不喜欢临时兴趣0。',state),'')

    def test_compact_constraints_are_read_only_and_reflect_removed_evidence(self):
        saved=world();before=copy.deepcopy(saved)
        state=role.packet(saved,emotion.DEFAULTS)
        self.assertEqual(role.reply_issue('我一直不喜欢折纸。',role.read(role.render(state))),'unsupported_character_flip')
        self.assertEqual(saved,before)
        saved['interests'].pop()
        self.assertEqual(role.reply_issue('我一直不喜欢折纸。',role.packet(saved,emotion.DEFAULTS)),'')

    def test_legacy_packet_without_compact_constraints_still_works(self):
        state={'preferences':[{'label':'折纸','preference':.8,'stability':'stable'}]}
        self.assertEqual(role.reply_issue('我一直不喜欢折纸。',state),'unsupported_character_flip')

    def test_ordinary_reply_rewrites_flip_outside_detail_window(self):
        packet=role.packet(world(),emotion.DEFAULTS)
        messages=[{'role':'system','content':role.render(packet)},{'role':'user','content':'聊聊折纸吧。'}]
        good='我还是喜欢折纸，纸边对齐时很有满足感。'
        with patch('ai.get_default_provider',return_value=object()),patch('ai._followup_quality',return_value=''),patch(
                'ai._llm_chat',side_effect=['我一直不喜欢折纸。',json.dumps({'text':good},ensure_ascii=False)]) as call:
            self.assertEqual(ai._text_reply(messages),good)
            self.assertEqual(call.call_count,2)

    def test_proactive_review_uses_same_constraint_before_provider_call(self):
        from core.proactive_policy import validate
        provider=Mock()
        proof=validate(provider,'我一直不喜欢折纸。',0,(),
                       {'kind':'reminder','character_state':role.packet(world(),emotion.DEFAULTS)},
                       threading.Event(),autonomous=True)
        self.assertEqual(proof.decision,'DENY')
        provider.chat.assert_not_called()

    def test_current_role_reader_keeps_constraint_outside_detail_window(self):
        from core.virtual_world import VirtualWorld
        memory.init_database();VirtualWorld(memory.database_connection)
        with patch.object(VirtualWorld,'read',return_value=world()),memory.database_connection() as c:
            self.assertEqual(role.reply_issue('我一直不喜欢折纸。',role.current(c)),'unsupported_character_flip')

    def test_compact_state_is_bounded_and_handles_negative_preference(self):
        snapshot=world()
        snapshot['interests'][-1]['preference']=-.8
        state=role.packet(snapshot,emotion.DEFAULTS)
        self.assertEqual(role.reply_issue('我一直很喜欢折纸。',state),'unsupported_character_flip')
        many={'interests':[{'label':'兴趣'+str(i),'preference':.8,'stability':'stable','reason':'合成来源'} for i in range(40)]}
        packed=role.packet(many,emotion.DEFAULTS)
        self.assertEqual(len(packed['preferences']),4)
        self.assertLessEqual(len(packed.get('stable_preferences',[])),24)


if __name__=='__main__':unittest.main()
