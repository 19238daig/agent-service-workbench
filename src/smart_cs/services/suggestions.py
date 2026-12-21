"""Deterministic, owner-safe suggested follow-up questions for the latest answer."""
from __future__ import annotations


def _latest_query(messages):
    for message in reversed(messages or []):
        if getattr(message, 'type', '') == 'human' or type(message).__name__ == 'HumanMessage':
            return str(getattr(message, 'content', ''))
    return ''


def _has(query, *words):
    return any(word in query for word in words)


def suggest_questions(state):
    messages = state.get('messages') or []
    query = _latest_query(messages).strip()
    intent = str(state.get('intent') or '')
    details = state.get('intent_details') or {}
    evidence = state.get('knowledge_evidence') or {}
    ticket = state.get('ticket_evidence') or {}
    action_request = state.get('action_request') or {}
    memory_trace = state.get('memory_trace') or {}
    status = evidence.get('status')
    candidates = []

    if action_request.get('status') in {'awaiting_user', 'awaiting_staff', 'approved', 'ready'}:
        candidates = ['查看我的工单进度', '我还想核对另一笔订单的退款条件', '帮我查看我的订单']
    elif status == 'answered':
        if _has(query, '退货', '退款', '无理由', '七日', '签收', '完好', '商品'):
            candidates = ['请帮我核对我的订单是否符合退款申请条件', '帮我查看我的订单', '我有哪些在办工单？']
        elif _has(query, '自动续费', '续费', '提醒'):
            candidates = ['帮我查看我的订单和退款申请条件', '消费者还享有哪些退换货权利？', '我有哪些在办工单？']
        elif _has(query, '运费', '邮费', '邮资'):
            candidates = ['请帮我核对我的订单是否符合退款申请条件', '退货流程是怎样的？', '帮我查看我的订单']
        else:
            candidates = ['帮我查看我的订单和退款申请条件', '我有哪些在办工单？', '退货规则查询']
    elif (status and status != 'answered') or (intent == 'knowledge_rag' and evidence):
        if _has(query, '退货', '退款', '无理由', '商品', '签收', '订单'):
            candidates = ['我的订单符合退款申请条件吗？', '帮我查看我的订单', '转人工客服']
        else:
            candidates = ['查看我的订单和退款申请条件', '我有哪些在办工单？', '转人工客服']
    elif ticket or intent == 'ticket_handler':
        order_id = ticket.get('order_id') if isinstance(ticket.get('order_id'), str) else ''
        action = ticket.get('action')
        decision = ticket.get('decision')
        if order_id:
            if decision == 'allowed':
                candidates = [f'请帮我申请订单 {order_id} 的退款', '查看我的工单进度', '我还想核对另一笔订单的退款条件']
            else:
                candidates = [f'请帮我查看订单 {order_id} 的详情', '帮我查看其他订单的退款条件', '查看我的工单进度']
        elif action in {'order_query', 'refund_eligibility'}:
            candidates = ['请帮我核验我的订单退款申请条件', '帮我查看我的订单', '查看我的工单进度']
        elif action == 'create':
            candidates = ['查看我的工单进度', '我还想核对另一笔订单的退款条件', '我有哪些在办工单？']
        else:
            candidates = ['查看我的工单进度', '我有哪些在办工单？', '帮我查看我的订单']
    elif intent == 'compliance_checker' or details.get('primary') == 'compliance':
        candidates = ['如何保护账户和验证码安全？', '查看我的工单进度', '转人工客服']
    elif intent == 'agentic_memory':
        stop = memory_trace.get('stop_reason')
        if stop == 'conversation_history_analysis':
            candidates = ['我最近还关注了哪些主题？', '帮我查看我的订单和退款申请条件', '我有哪些在办工单？']
        elif stop in {'previous_ticket_unavailable', 'no_evidence', 'no_pending_ticket'}:
            candidates = ['我有哪些在办工单？', '查看我的工单进度', '转人工客服']
        else:
            candidates = ['帮我查看我的订单和退款申请条件', '我有哪些在办工单？', '退货规则查询']
    else:
        if _has(query, '订单', '快递', '发货', '物流', '配送'):
            candidates = ['帮我查看我的订单状态', '我的订单符合退款申请条件吗？', '转人工客服']
        elif _has(query, '工单', '进度', '处理'):
            candidates = ['我有哪些在办工单？', '查看最近的工单处理记录', '转人工客服']
        elif _has(query, '退货', '退款', '无理由'):
            candidates = ['我的订单符合退货申请条件吗？', '帮我查看我的订单', '转人工客服']
        elif _has(query, '你好', '您好', '谢谢', '感谢', '再见', '在吗') or not query:
            candidates = ['哪些商品不适用七日无理由退货？请说明资料来源。', '帮我查看我的订单和退款申请条件', '我有哪些在办工单？']
        else:
            candidates = ['查看我的订单和退款申请条件', '我有哪些在办工单？', '转人工客服']
    result = []
    for question in candidates:
        if isinstance(question, str) and question.strip() and question not in result:
            result.append(question.strip())
    return result[:3]
