"""Exercise source selection, attribution, and existing review through normal chat."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json
import unittest

import ai
import memory
from core import research_recall
from core.research_memory_governance import observe
from memory_retention import MemoryRetentionService


class RecallTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory(dir=memory.DB_PATH.parent)
        self.addCleanup(folder.cleanup)
        db=patch.object(memory,'DB_PATH',Path(folder.name)/'research.sqlite')
        db.start()
        self.addCleanup(db.stop)
        memory.init_database()
        self.cid=memory.create_conversation('source')
        self.audit=[]
        self.provider=SimpleNamespace(config=SimpleNamespace(provider='ollama',model='qwen3.5:2b'))

    def add(self,span,content=None):
        event=memory.save_message(self.cid,'user',span+'。')
        row=memory.load_message_records(self.cid)[-1]
        with observe(lambda note:None):
            saved=MemoryRetentionService().save_from_source(content or span,'other',row)
        self.assertTrue(saved,span)
        return event

    def chat(self,query,raw=None,*,opt_in=True):
        from contextlib import nullcontext
        cid=memory.create_conversation('recall')
        result_map={}
        def response(messages,**kwargs):
            result_map.update(messages=messages,**kwargs)
            return raw
        with (research_recall.enabled(self.audit.append) if opt_in else nullcontext(),
              ai.text_provider_scope(self.provider),patch('ai._llm_chat',side_effect=response) as llm):
            reply,_=ai.chat(query,conversation_id=cid)
        stored=memory.load_message_records(cid)[-1]['role']=='assistant'
        return reply,stored,llm.call_count,result_map

    def test_renderer_uses_second_person_for_workplace_from_old_conversation(self):
        event=self.add('我长期在佛山工作')
        reply,stored,count,request=self.chat('我长期在哪座城市工作？',json.dumps({'source':str(event)}))
        self.assertEqual((reply,stored,count),('你长期在佛山工作。',True,1))
        self.assertEqual(request['response_format']['properties']['source']['enum'],[str(event)])
        self.assertEqual(self.audit,[dict(source=str(event),accepted=True)])

    def test_weather_does_not_promote_source_to_a_current_observation(self):
        event=self.add('我现在常年更喜欢晴天','常年更喜欢晴天')
        self.assertEqual(self.chat('我更喜欢哪种天气？',json.dumps({'source':str(event)}))[:2],
                         ('你常年更喜欢晴天。',True))

    def test_other_requested_domains_keep_user_subject(self):
        for span,query,answer in [
            ('我长期养的是兔子','我长期养的是什么宠物？','你长期养的是兔子。'),
            ('我长期喜欢的是红茶','我更喜欢哪种茶？','你长期喜欢的是红茶。'),
            ('我平时喜欢写诗','现实里我平时喜欢做什么？','你平时喜欢写诗。'),
        ]:
            with self.subTest(query=query):
                event=self.add(span)
                self.assertEqual(self.chat(query,json.dumps({'source':str(event)}))[:2],(answer,True))

    def test_wrong_source_and_model_prose_are_rejected(self):
        event=self.add('我长期在佛山工作')
        for raw in ['{"source":"99999"}','我在佛山工作。',json.dumps({'source':str(event),'text':'我在佛山工作'})]:
            with self.subTest(raw=raw):
                _,stored,calls,_=self.chat('我长期在哪座城市工作？',raw)
                self.assertFalse(stored)
                self.assertEqual(calls,1)

    def test_original_factual_validation_still_controls_commit(self):
        event=self.add('我长期在佛山工作')
        with patch('core.epistemic.reply_issue',return_value='unsupported_user_fact') as check:
            _,stored,_,_=self.chat('我长期在哪座城市工作？',json.dumps({'source':str(event)}))
        self.assertFalse(stored)
        self.assertEqual(check.call_args.args[0],'你长期在佛山工作。')

    def test_source_deleted_during_model_call_cannot_be_committed(self):
        event=self.add('我长期在佛山工作')
        cid=memory.create_conversation('recall')
        def change_source(*args,**kwargs):
            memory.delete_conversation(self.cid)
            return json.dumps({'source':str(event)})
        with (research_recall.enabled(self.audit.append),ai.text_provider_scope(self.provider),
              patch('ai._llm_chat',side_effect=change_source)):
            ai.chat('我长期在哪座城市工作？',conversation_id=cid)
        self.assertEqual([r['role'] for r in memory.load_message_records(cid)],['user'])
        self.assertEqual(self.audit,[dict(source=str(event),accepted=False,reason='source_changed')])

    def test_multiple_distinct_sources_remain_unresolved(self):
        self.add('我长期在杭州工作')
        self.add('我长期在佛山工作')
        self.assertEqual(self.chat('我长期在哪座城市工作？')[:3],
                         ('这条我没有能确认的记忆。',True,0))

    def test_deleted_source_and_manual_entry_do_not_get_model_reference(self):
        self.add('我长期在杭州工作')
        memory.delete_conversation(self.cid)
        memory.save_memory('用户长期在佛山工作')
        self.assertEqual(self.chat('我长期在哪座城市工作？')[:3],
                         ('这条我没有能确认的记忆。',True,0))

    def test_withdrawn_item_is_not_recalled(self):
        self.add('我一直喜欢陶艺')
        memory.save_message(self.cid,'user','撤回刚才那条。')
        row=memory.load_message_records(self.cid)[-1]
        with observe(lambda note:None):
            self.assertTrue(MemoryRetentionService().apply_explicit_invalidation(row))
        query='如果你没有仍然有效的记忆，就说不知道。我长期喜欢什么？'
        self.assertEqual(self.chat(query)[:3],('这条我没有能确认的记忆。',True,0))

    def test_guard_rejects_role_appropriation_only_for_direct_user_recall(self):
        with research_recall.enabled(self.audit.append):
            self.assertEqual(research_recall.attribution_issue('我在佛山工作。','我长期在哪座城市工作？'),
                             'recall_subject_mismatch')
            self.assertEqual(research_recall.attribution_issue('小悠记得你养的是兔子。','我长期养的是什么宠物？'),'')
            self.assertEqual(research_recall.attribution_issue('我喜欢蛋糕。','小悠喜欢什么？'),'')
            self.assertIsNone(research_recall.direct_domain('假设我长期在哪座城市工作？'))
            self.assertIsNone(research_recall.direct_domain('我长期在哪座城市工作？顺便帮我写首诗。'))

    def test_disabled_path_preserves_unspecialized_provider_request(self):
        self.add('我长期在佛山工作')
        _,_,_,request=self.chat('我长期在哪座城市工作？','我在佛山工作。',opt_in=False)
        self.assertNotIn('已核对用户自述编号',request['messages'][0]['content'])
        self.assertEqual(self.audit,[])


if __name__=='__main__':
    unittest.main()
