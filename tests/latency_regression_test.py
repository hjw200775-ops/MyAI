"""V1.4.1 latency-flow tests: visible reply is never blocked by auxiliary analysis."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["MYAI_LOAD_DOTENV"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ai


class LatencyFlowTests(unittest.TestCase):
    def test_chat_only_makes_the_visible_reply_call(self):
        messages = [
            {"role": "system", "content": "persona-memory-emotion-relationship"},
            {"role": "user", "content": "你好"},
        ]
        import memory
        cid = memory.create_conversation('latency')
        with patch.object(ai, "save_message", wraps=ai.save_message) as save, \
                patch.object(ai.default_context_builder, "build_messages", return_value=messages), \
                patch.object(ai, "_llm_chat", return_value="立即回复") as request, \
                patch.object(ai, "update_interaction_state") as old_state, \
                patch.object(ai, "auto_save_memory") as old_memory:
            reply, saved = ai.chat("你好", conversation_id=cid)

        self.assertEqual((reply, saved), ("立即回复", None))
        request.assert_called_once_with(messages)
        old_state.assert_not_called()
        old_memory.assert_not_called()
        self.assertEqual(save.call_count, 1)  # assistant uses guarded commit, not plain save
        self.assertEqual([row[2] for row in memory.load_messages(cid)],['user','assistant'])

    def test_auxiliary_work_is_combined_into_one_short_call(self):
        response = {
            "state": {"happiness": 2, "sadness": 0, "anger": 0,
                      "trust": 0.5, "familiarity": 0.2, "closeness": 0.4},
            "memory": {"action": "add", "memory_id": None,
                       "content": "用户喜欢 Python", "category": "interest"},
            "title": "聊聊编程",
        }
        import memory as store
        cid = store.create_conversation('新对话')
        source_id = store.save_message(cid, 'user', '我喜欢 Python')
        store.save_message(cid, 'assistant', '我记住啦。')
        history = store.load_messages(cid)
        with store.database_connection() as conn:
            source = dict(conn.execute('SELECT * FROM messages WHERE id=?', (source_id,)).fetchone())
        with patch.object(ai, "load_memories", return_value=[]), \
                patch.object(ai, "get_conversation", return_value=(cid, "新对话")), \
                patch.object(ai, "load_messages", return_value=history), \
                patch.object(ai, "_llm_chat", return_value=json.dumps(response)) as request, \
                patch.object(ai, "change_emotion") as emotion, \
                patch.object(ai, "change_relationship") as relationship, \
                patch.object(ai, "_retain_automatic_memory", wraps=ai._retain_automatic_memory) as memory, \
                patch.object(ai, "rename_conversation", return_value=True) as rename:
            result = ai.process_post_reply_tasks(
                "我喜欢 Python", "我记住啦。", conversation_id=cid
            )

        self.assertEqual(result, ("用户喜欢 Python", "聊聊编程"))
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.kwargs["timeout"], 15)
        self.assertEqual(request.call_args.kwargs["response_format"],
                         {"type": "json_object"})
        emotion.assert_called_once()
        relationship.assert_called_once()
        memory.assert_called_once_with("用户喜欢 Python", "interest", source_row=source)
        with store.database_connection() as conn:
            metadata = json.loads(conn.execute("SELECT metadata FROM memories WHERE content='用户喜欢 Python'").fetchone()[0])
        self.assertEqual(metadata['source_message_id'], source_id)
        self.assertEqual(metadata['epistemic_state'], 'fact')
        rename.assert_called_once_with(cid, "聊聊编程", only_if_default=True)


if __name__ == "__main__":
    unittest.main()
