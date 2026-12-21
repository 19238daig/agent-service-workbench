"""Context window, checkpoint compression, payload bounds and short-term cache behavior."""
import json
import unittest
from langchain_core.messages import AIMessage, HumanMessage

from smart_cs.agents.context import (
    CHECKPOINT_COMPRESS_AT, CHECKPOINT_KEEP_MESSAGES, HISTORY_BUDGET_BYTES, OUTPUT_RESERVE_BYTES,
    bounded_history, compress_checkpoint_messages, latest_user_turn,
)
from smart_cs.memory.short_term import ShortTermMemory
from smart_cs.retrieval.grounding import GroundedAnswerService, MAX_DOCUMENT_CHARS, MAX_PAYLOAD_CHARS


def document(content, identifier='chunk-1'):
    return {'id': identifier, 'content': content, 'source': 'policy.pdf', 'score': 0.8,
            'metadata': {'document_id': 'doc-1', 'version': 'v1', 'page': 1, 'heading': 'h',
                         'collection': 'consumer_reference', 'effective_from': '2024-01-01'}}


class ContextWindowTests(unittest.TestCase):
    def test_output_reserve_matches_deployment_output_limit(self):
        self.assertEqual(OUTPUT_RESERVE_BYTES, 6144)

    def test_history_keeps_newest_contiguous_messages_when_budget_hits(self):
        messages = [HumanMessage(content='旧消息'), HumanMessage(content='长' * 2000), AIMessage(content='最近回复'),
                    HumanMessage(content='再最近回复')]
        kept = bounded_history(messages, '当前问题', '系统提示' * 20)
        contents = [message.content for message in kept]
        self.assertEqual(contents, ['最近回复', '再最近回复'])
        self.assertNotIn('旧消息', contents)

    def test_latest_user_turn_does_not_skip_long_newer_message(self):
        messages = [HumanMessage(content='旧短'), HumanMessage(content='超长' * 2000), AIMessage(content='最近')]
        _, history = latest_user_turn(messages + [HumanMessage(content='当前')])
        self.assertEqual([message.content for message in history], ['最近'])

    def test_checkpoint_compression_summarizes_old_and_keeps_recent_window(self):
        self.assertIsNone(compress_checkpoint_messages([HumanMessage(content=f'm{i}') for i in range(CHECKPOINT_COMPRESS_AT)]))
        messages = [HumanMessage(content='Q1 退款政策'), AIMessage(content='A1 七日内可退')]
        messages += [HumanMessage(content=f'消息{i}') for i in range(CHECKPOINT_COMPRESS_AT)]
        compressed = compress_checkpoint_messages(messages)
        self.assertIsNotNone(compressed)
        self.assertIn('此前对话摘要', compressed['summary'])
        self.assertIn('Q1 退款政策', compressed['summary'])
        self.assertEqual(len(compressed['recent']), CHECKPOINT_KEEP_MESSAGES)
        self.assertLessEqual(len(compressed['summary']), 600)
        self.assertEqual(compressed['recent'][-1].content, messages[-1].content)

    def test_grounding_payload_caps_document_and_total_context(self):
        docs = [document('长' * 10000, f'c{i}') for i in range(6)]
        payload = GroundedAnswerService.payload(docs)
        total = sum(len(item['content']) for item in payload)
        self.assertTrue(payload)
        self.assertLessEqual(len(payload[0]['content']), MAX_DOCUMENT_CHARS)
        self.assertLessEqual(total, MAX_PAYLOAD_CHARS)
        self.assertEqual(payload[0]['chunk_id'], 'c0')

    def test_short_term_memory_uses_fallback_when_redis_errors(self):
        import asyncio
        class Broken:
            async def rpush(self, *args): raise ConnectionError('down')
            async def lrange(self, *args): raise ConnectionError('down')
            async def delete(self, *args): raise ConnectionError('down')
        async def run():
            memory = ShortTermMemory('redis://invalid', max_turns=2)
            memory._redis = Broken()
            await memory.add_message('s1', 'user', '第一句')
            await memory.add_message('s1', 'assistant', '第一答')
            await memory.add_message('s1', 'user', '第二句')
            history = await memory.get_history('s1')
            self.assertEqual([item['content'] for item in history], ['第一答', '第二句'])
        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
