"""Synthetic reproduction through committed history and the regular reply pipeline."""
import json
import unittest
from types import SimpleNamespace

import ai
import memory
from context import ContextBuilder
from core.grounded_dialogue import read_facts
from core.virtual_world import VirtualWorld, fingerprint


OPENING = '最近有听到什么特别好听的音乐，或者有什么有趣的故事吗？'
BAD = ('嗯，确实。刚才听那首《星尘的夜》时，其实心里有点空落落的。'
       '故事里有那种被遗忘的感觉，像极了我们之间突然没话说的时刻。'
       '不过故事里主角最后还是找到了自己的方向，这种反差还挺让人想听的。')
INVITE = '哦？什么故事？说来听听，我有点好奇。'


class Provider:
    config = SimpleNamespace(provider='ollama', model='qwen3.5:2b')

    def __init__(self, first, retry):
        self.first, self.retry = first, retry
        self.writers = []

    def chat(self, messages, **kwargs):
        if '独立接话质量验证器' in messages[0]['content']:
            return '{"decision":"ALLOW","evidence":"嗯"}'
        self.writers.append(messages)
        if len(self.writers) == 1:
            return self.first
        return json.dumps({'text': self.retry}, ensure_ascii=False)


def reply(query, first, retry, opening=OPENING):
    cid = memory.create_conversation()
    if opening:
        memory.save_message(cid, 'assistant', opening)
    memory.save_message(cid, 'user', query)
    model = Provider(first, retry)
    with ai.text_provider_scope(model):
        return ai._text_reply(ContextBuilder().build_messages(cid), cid), model


class ShareOfferReply(unittest.TestCase):
    def test_actual_bad_body_is_rejected_and_invitation_recovers(self):
        text, model = reply('故事倒是有吧。', BAD, INVITE)
        self.assertEqual(text, INVITE)
        self.assertEqual(len(model.writers), 2)

    def test_unsolicited_offer_can_be_accepted_naturally(self):
        text, model = reply('我有个故事。', INVITE, INVITE, opening=None)
        self.assertEqual(text, INVITE)
        self.assertEqual(len(model.writers), 1)

    def test_plot_invention_alone_is_rejected_even_without_music_claim(self):
        bad = '故事里主角最后还是找到了自己的方向。'
        with self.assertRaises(ai.ReplyQualityError):
            reply('我有个故事。', bad, bad)

    def test_user_song_never_becomes_characters_listening_history(self):
        bad = '刚才听那首《星尘的夜》时，我觉得旋律很好听。'
        good = '是哪首歌呀？'
        for candidate in (bad, '你听的是《星尘的夜》。'):
            with self.subTest(candidate=candidate):
                self.assertEqual(reply('我最近听了一首歌。', candidate, good)[0], good)

    def test_topic_change_is_not_routed_back_to_story(self):
        good = '看起来要下雨的话，出门带把伞会安心些。'
        self.assertEqual(reply('换个话题，看起来要下雨了。', good, good)[0], good)

    def test_decline_allows_acknowledgment_but_not_pressure(self):
        bad = '快说嘛，什么故事？'
        good = '好呀，等你想说的时候我再听。'
        self.assertEqual(reply('有故事，不过暂时不想说。', bad, good)[0], good)
        self.assertEqual(reply('我不知道要不要讲。', bad, good)[0], good)

    def test_known_missing_life_history_is_still_rejected(self):
        bad = '我昨天做过一个蛋糕。'
        with self.assertRaises(ai.ReplyQualityError):
            reply('随便聊聊吧。', bad, bad, opening=None)

    def test_direct_life_question_accepts_only_valid_completed_record(self):
        cid = memory.create_conversation()
        source = memory.save_message(cid,'user','可以整理一下桌上的卡片。')
        memory.save_message(cid,'user','小悠刚才在做什么？')
        VirtualWorld(memory.database_connection)
        completed = '卡片已归位。'
        with memory.database_connection() as c:
            digest = fingerprint(c.execute('SELECT * FROM messages WHERE id=?',(source,)).fetchone())
            aid = c.execute("""INSERT INTO virtual_activity
                (origin_cid,source,source_digest,title,topic,place,purpose,status,stage,created,updated,due)
                VALUES(?,?,?,'整理卡片','卡片','书桌','腾出桌面','completed',2,1,2,2)""",(cid,source,digest)).lastrowid
            eid = c.execute("""INSERT INTO virtual_event
                (activity_id,origin_cid,source,source_digest,kind,progress,thought,question,created,wants_share)
                VALUES(?,?,?,?,'complete',?,'','',2,0)""",(aid,cid,source,digest,completed)).lastrowid
        builder = ContextBuilder()
        messages = builder.build_messages(cid)
        self.assertEqual(read_facts(messages[0]['content'])['status'],'completed')
        model = Provider(completed+'我昨天读完了三本小说。',completed)
        model.config = None
        with ai.text_provider_scope(model):
            self.assertEqual(ai._text_reply(messages,cid),completed)
        with memory.database_connection() as c:
            c.execute("UPDATE virtual_event SET source_digest='invalid' WHERE id=?",(eid,))
        messages = builder.build_messages(cid)
        self.assertIsNone(read_facts(messages[0]['content']))
        for bad in ('我刚整理完卡片了。','卡片都已经归位了。'):
            model = Provider(bad,'这会儿没有能确认的活动进展。')
            model.config = None
            with ai.text_provider_scope(model):
                self.assertEqual(ai._text_reply(messages,cid),'这会儿没有能确认的活动进展。')


if __name__ == '__main__':
    unittest.main()
