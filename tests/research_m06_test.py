"""M0.6 targeted evidence and storage isolated from real profiles."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ai
import memory
from core.research_memory_governance import observe
from core.research_recall import enabled
from memory_retention import MemoryRetentionService


NONE=dict(action='none',memory_id=None,content='',category='other')


class M06Tests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory(dir=memory.DB_PATH.parent)
        self.addCleanup(temp.cleanup)
        db=patch.object(memory,'DB_PATH',Path(temp.name)/'m06.db')
        db.start()
        self.addCleanup(db.stop)
        memory.init_database()
        self.cid=memory.create_conversation('synthetic')
        self.provider=SimpleNamespace(config=SimpleNamespace(provider='ollama',model='qwen3.5:2b'))

    def save(self,text,proposal=NONE):
        memory.save_message(self.cid,'user',text)
        with observe(lambda a:None):
            return ai.apply_post_reply_proposal({'memory':proposal},text,self.cid)[0]

    def stored(self):
        with memory.database_connection() as conn:
            return [dict(row) for row in conn.execute('SELECT * FROM memories ORDER BY id')]

    def recall(self,query):
        def response(messages,**kwargs):
            refs=kwargs['response_format']['properties']['source']['enum']
            return json.dumps({'source':refs[0]})
        audit=[]
        with (enabled(audit.append),ai.text_provider_scope(self.provider),
              patch('ai._llm_chat',side_effect=response)):
            reply,_=ai.chat(query,conversation_id=memory.create_conversation('fresh'))
        return reply,audit

    def test_indirect_recall_keeps_person_and_replaced_source(self):
        self.save('我长期住在扬州。')
        self.save('更正，我其实长期住在嘉兴。')
        self.assertEqual(self.recall('如果寄东西给我，记忆里的常住城市是哪一个？'),
                         ('你其实长期住在嘉兴。',[dict(source='2',accepted=True)]))

    def test_legacy_fact_check_can_reject_new_indirect_response(self):
        self.save('我长期住在嘉兴。')
        with patch('core.epistemic.reply_issue',return_value='unsupported_user_fact'):
            reply,_=self.recall('如果寄东西给我，记忆里的常住城市是哪一个？')
        self.assertIn('本轮未保存回复',reply)

    def test_separated_real_story_turn_saves_only_real_and_scopes_recall(self):
        self.save('在这段故事里，小悠住在海底宫殿。回到现实，我长期住在福州。')
        self.assertEqual([r['content'] for r in self.stored()],['用户长期住在福州'])
        reply,audit=self.recall('我现实中的住处和故事里小悠的住处分别是什么？')
        self.assertEqual(reply,'你长期住在福州。在你设定的故事里小悠住在海底宫殿。')
        self.assertEqual(audit[-1]['world'],'fiction')

    def test_comma_mixed_and_temporary_are_still_rejected(self):
        for text in ('在故事里我住在森林，现实里我长期住在厦门。',
                     '我一直住在天津，不过今天在沈阳。'):
            self.assertIsNone(self.save(text))
        self.assertEqual(self.stored(),[])

    def test_partial_correction_leaves_other_field_and_provenance(self):
        self.save('我长期在广州工作，我长期住在厦门。')
        self.save('更正，我长期在佛山工作。')
        work,home=self.stored()
        self.assertEqual([work['content'],home['content']],['用户长期在佛山工作','用户长期住在厦门'])
        self.assertEqual(json.loads(work['metadata'])['source_message_id'],2)
        self.assertEqual(json.loads(home['metadata'])['source_message_id'],1)
        self.assertEqual(self.recall('我记下的工作地和住处是同一个城市吗？分别是哪儿？')[0],
                         '你长期在佛山工作。你长期住在厦门。')

    def test_bundle_failure_rolls_back_all_fields(self):
        original=MemoryRetentionService.save_from_source
        def fail_second(service,content,*args,**kwargs):
            return False if '厦门' in content else original(service,content,*args,**kwargs)
        with patch.object(MemoryRetentionService,'save_from_source',fail_second):
            self.assertIsNone(self.save('我长期在广州工作，我长期住在厦门。'))
        self.assertEqual(self.stored(),[])

    def test_historical_value_does_not_become_current_address(self):
        self.save('我以前长期住在厦门。')
        self.assertEqual(self.recall('我现在住的城市和以前一样吗？')[0],
                         '你以前长期住在厦门。我不确定你现在住在哪里。')

    def test_habitual_preference_is_bound_then_withdrawn_on_a_fresh_recall(self):
        proposal=dict(action='add',memory_id=None,content='长期爱好：陶艺',category='interest')
        self.save('我一直喜欢做陶艺。',proposal)
        self.assertEqual(self.stored()[0]['content'],'用户一直喜欢做陶艺')
        self.save('撤回刚才那条。')
        row=self.stored()[0]
        self.assertEqual(row['retention_status'],'invalidated')
        self.assertEqual(json.loads(row['metadata'])['invalidated_by_message_id'],2)
        self.assertEqual(self.recall('我以前告诉过你什么爱好，现在那条还有效吗？')[0],
                         '这条我没有能确认的记忆。')


if __name__=='__main__':
    unittest.main()
