"""Follow-up questions vary with the user's latest need and route."""
import unittest
from langchain_core.messages import HumanMessage

from smart_cs.services.suggestions import suggest_questions


def state(query, **fields):
    return {'messages': [HumanMessage(content=query)], **fields}


class SuggestionTests(unittest.TestCase):
    def test_policy_answer_suggests_order_and_ticket_follow_ups(self):
        result = suggest_questions(state('哪些商品不适用七日无理由退货？请说明资料来源。',
            intent='knowledge_rag', knowledge_evidence={'status': 'answered'}))
        self.assertEqual(result[0], '请帮我核对我的订单是否符合退款申请条件')
        self.assertIn('帮我查看我的订单', result)
        self.assertNotIn('补充商品或平台', result)

    def test_order_result_uses_actual_order_id_and_decision(self):
        result = suggest_questions(state('核验订单 ORDER-A-006 的申请条件', intent='ticket_handler',
            ticket_evidence={'action': 'refund_eligibility', 'order_id': 'ORDER-A-006', 'decision': 'allowed'}))
        self.assertIn('请帮我申请订单 ORDER-A-006 的退款', result)

    def test_different_refusal_questions_receive_different_suggestions(self):
        refund = suggest_questions(state('我的退款怎么还没到账？', intent='knowledge_rag',
            knowledge_evidence={'status': 'clarify', 'reason_code': 'insufficient'}))
        ticket = suggest_questions(state('我的工单进度怎么看？', intent='clarification'))
        self.assertIn('转人工客服', refund)
        self.assertIn('我有哪些在办工单？', ticket)
        self.assertNotEqual(refund, ticket)

    def test_ticket_handler_with_clarify_status_uses_ticket_follow_ups(self):
        result = suggest_questions(state('我的订单怎么样', intent='ticket_handler',
            ticket_evidence={'action': 'order_query', 'order_id': 'ORDER-A-006', 'decision': 'requires_review'}))
        self.assertTrue(result)
        self.assertTrue(any('ORDER-A-006' in item or '工单' in item for item in result))

    def test_ticket_handler_non_answered_clarify_uses_ticket_follow_ups(self):
        result = suggest_questions(state('我的订单退款条件怎么样', intent='ticket_handler',
            knowledge_evidence={'status': 'clarify'}, ticket_evidence={'action': 'order_query'}))
        self.assertTrue(result)
        self.assertTrue(any('订单' in item or '工单' in item for item in result))

    def test_greeting_suggests_capabilities_and_never_returns_empty(self):
        result = suggest_questions(state('你好！', intent='clarification', intent_details={'primary': 'unknown'}))
        self.assertTrue(result)
        self.assertIn('哪些商品不适用七日无理由退货？请说明资料来源。', result)


if __name__ == '__main__':
    unittest.main()
