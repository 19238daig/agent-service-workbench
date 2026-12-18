"""Server-owned bounded replies for social turns and clarification.

These strings never contain business facts, execution claims, URLs or model output.
They may be released by a deterministic content review instead of a second model call.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

SUPERVISOR_CLARIFICATION = '您好呀～您是想了解业务政策、提交业务申请，还是查询已有工单呢？请补充具体需求，我会继续为您处理哦 😊'
AMBIGUOUS_REFUND = '亲，您是想了解退款或退货条件，还是要取消订单呢？请先说明要处理的事项，我马上帮您判断～ 😊'
SOCIAL_REPLIES = {
    'greeting': '您好呀！我是电商售后智能客服，很高兴为您服务～ 😊 我可以帮您了解售后政策、核验本人订单与退款申请条件、查询工单进度。请告诉我您的具体问题哦 🌷',
    'thanks': '不客气呀～能帮到您我很开心 😊 如果还有订单、退款或工单问题，随时继续问我哦 🌷',
    'goodbye': '再见啦～祝您购物愉快、生活顺心 😊 有售后或订单问题随时回来找我哦 🌷',
    'capability': '当然可以帮您啦～ 😊 我可以解答售后政策、核验本人订单与退款申请条件、查询工单进度，并在需要时协助整理售后申请。涉及办理的操作会先请您确认哦 🌷',
}
TRUSTED_CLARIFICATIONS = frozenset({SUPERVISOR_CLARIFICATION, AMBIGUOUS_REFUND, *SOCIAL_REPLIES.values()})
WEEKDAYS = '一二三四五六日'


def server_time_line():
    now = datetime.now(timezone(timedelta(hours=8)))
    return f'当前服务器时间（北京时间）：{now:%Y-%m-%d %H:%M}，星期{WEEKDAYS[now.weekday()]}。'


def _normalized(value):
    return re.sub(r'[\s!！。,.，、~～?？:：]+', '', value).lower()


SOCIAL_PATTERNS = (
    ('greeting', re.compile(r'^(?:(?:你好|您好|嗨|哈喽|hi|hello|hey|早上好|上午好|中午好|下午好|晚上好|在吗|在不在)[呀啊哦哈呢嘛啦]*)+$')),
    ('thanks', re.compile(r'^(?:谢谢|谢谢你|谢谢您|感谢|感谢你|感谢您|多谢|辛苦了|好的谢谢|ok谢谢)[啦了呀啊你您]*$')),
    ('goodbye', re.compile(r'^(?:再见|拜拜|bye|goodbye)[啦了呀啊]*$')),
    ('capability', re.compile(r'^(?:你能做什么|你会什么|能帮我做什么|你可以做什么|怎么使用|如何使用|帮助|help|你是谁)$')),
)


def social_reply(query):
    """Return a fixed reply only when the entire message is a pure social phrase."""
    if not isinstance(query, str):
        return None
    normalized = _normalized(query)
    if not normalized or len(normalized) > 40:
        return None
    for kind, pattern in SOCIAL_PATTERNS:
        if pattern.fullmatch(normalized):
            return SOCIAL_REPLIES[kind]
    return None


def trusted_clarification(text):
    return isinstance(text, str) and text.strip() in TRUSTED_CLARIFICATIONS
