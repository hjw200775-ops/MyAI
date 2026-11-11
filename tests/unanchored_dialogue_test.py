"""New casual chat cannot bypass provenance via unsourced autobiography."""
import json,unittest
from types import SimpleNamespace
import ai
from core.unanchored_dialogue import issue

class Provider:
    config=SimpleNamespace(provider='ollama',model='qwen3.5:2b')
    def __init__(self,bodies):self.bodies=iter(bodies);self.calls=[]
    def chat(self,messages,**kwargs):
        self.calls.append((messages,kwargs))
        return next(self.bodies)

class Unanchored(unittest.TestCase):
    def test_finished_user_work_is_not_scheduled_again(self):
        known=['我今天整理了电脑文件，终于收拾干净了。']
        self.assertEqual(issue('你打算怎么分类，还是重新开始？',known),'rescheduling_finished_user_work')
        self.assertEqual(issue('你打算怎么庆祝？',known),'')
        self.assertEqual(issue('你打算怎么分类？',['电脑文件还没整理好。']),'')
    def test_unrecorded_self_history_is_not_a_users_experience(self):
        known=['我昨晚去超市了']
        self.assertEqual(issue('你昨晚去超市了。',known),'')
        self.assertEqual(issue('我昨晚去超市了。',known),'unrecorded_own_history')
        self.assertTrue(issue('昨晚还在查资料，现在心情好多了。',known))
        self.assertTrue(issue('我读过那本书。',known))
    def test_synthetic_lifecycle_failure_is_rejected_as_a_whole(self):
        bad='（放下手里的东西，视线从屏幕移到你身上）嗯，终于干净了。昨晚还在查资料，今天顺手删了上周的文档。'
        self.assertEqual(issue(bad,['我今天整理了电脑文件']),'stage_direction')
        good='收拾完能松口气了。今晚先歇会儿？'
        p=Provider([bad,json.dumps({'text':good},ensure_ascii=False)])
        with ai.text_provider_scope(p):
            result=ai._text_reply_scoped([{'role':'system','content':'自然聊天，不编经历。'},
                                        {'role':'user','content':'我今天整理了电脑文件，终于干净了。'}])
        self.assertEqual(result,good);self.assertEqual(len(p.calls),2)
        self.assertNotIn(bad,str(p.calls[1][0]))
    def test_second_unrecorded_draft_is_not_rescued_by_a_quality_verdict(self):
        bad='我昨天整理过书架。'
        p=Provider([bad,json.dumps({'text':bad},ensure_ascii=False)])
        with ai.text_provider_scope(p),self.assertRaises(ai.ReplyQualityError):
            ai._text_reply_scoped([{'role':'system','content':'自然聊天。'},{'role':'user','content':'我今天把文件收好了。'}])
    def test_questions_and_explicit_conditionals_do_not_claim_results(self):
        self.assertEqual(issue('你昨天整理过文件吗？'),'')
        self.assertEqual(issue('如果昨天没来得及整理，今天也不用着急。'),'')
        self.assertEqual(issue('我没有去过那儿。'),'')
    def test_rich_task_and_requested_fiction_keep_their_original_path(self):
        for query in ('帮我写故事，第一句是我昨天去了海边。','写故事：一个人昨晚去了海边。'):
            p=Provider(['我昨天去了海边。'])
            with ai.text_provider_scope(p):
                self.assertEqual(ai._text_reply_scoped([{'role':'system','content':'按请求写作。'},{'role':'user','content':query}]),'我昨天去了海边。')

if __name__=='__main__':unittest.main()
