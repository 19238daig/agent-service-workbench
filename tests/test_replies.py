"""Server-owned social replies stay narrow and deterministic."""
import unittest

from smart_cs.replies import SOCIAL_REPLIES, social_reply, trusted_clarification, SUPERVISOR_CLARIFICATION


class SocialReplyTests(unittest.TestCase):
    def test_pure_greetings_thanks_goodbye_and_capability_match(self):
        for text in ['你好', '您好！', '你好呀', 'Hello', 'hi~', '早上好', '在吗？']:
            self.assertEqual(social_reply(text), SOCIAL_REPLIES['greeting'], text)
        for text in ['谢谢', '感谢你', '多谢啦', '辛苦了']:
            self.assertEqual(social_reply(text), SOCIAL_REPLIES['thanks'], text)
        for text in ['再见', '拜拜！', 'bye']:
            self.assertEqual(social_reply(text), SOCIAL_REPLIES['goodbye'], text)
        for text in ['你能做什么', '帮助', '你是谁？']:
            self.assertEqual(social_reply(text), SOCIAL_REPLIES['capability'], text)

    def test_messages_with_business_content_are_not_short_circuited(self):
        for text in ['你好，我想退货', '谢谢，请帮我查订单', '你好，退款政策是什么？', '', '请帮我办理退款', '你好' * 40]:
            self.assertIsNone(social_reply(text), text)
        self.assertTrue(trusted_clarification(SUPERVISOR_CLARIFICATION))
        self.assertFalse(trusted_clarification('模型自由生成的回复'))

    def test_server_time_line_is_available_for_date_questions(self):
        from smart_cs.replies import server_time_line
        line = server_time_line()
        self.assertIn('北京时间', line)
        self.assertIn('星期', line)


if __name__ == '__main__':
    unittest.main()
