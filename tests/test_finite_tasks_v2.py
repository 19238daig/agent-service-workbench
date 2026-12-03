"""Exercise phase-one semantics through the production scheduler and authorized business tools."""
import unittest
from unittest.mock import patch

from langchain_core.messages import HumanMessage

from smart_cs.schemas.tasks import PROTOCOL, PROTOCOL_V2, parse_task_plan, public_plan
from smart_cs.services.access import principal_context
from smart_cs.services.tasks import TaskOrchestrator, task_policy_query
from test_action_plans import ActionPlanFixture


class FiniteTasksV2Tests(ActionPlanFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.orchestrator=TaskOrchestrator(self.service,None)
        self.addCleanup(principal_context.reset,principal_context.set(self.a))

    async def run_tasks(self,goal,kinds,slots,*,clauses=None,evidence=None):
        state={'messages':[HumanMessage(content=goal,id='message-a')],'session_id':'session-a',
               'turn_id':'turn-a','task_protocol':PROTOCOL_V2,'intent_details':{'confidence':.99},
               'task_proposal':{'tasks':kinds,'slots':slots,'clauses':clauses or {}}}
        state.update(await self.orchestrator.initialize(state))
        queries=[]
        while state['task_plan']['status']=='running':
            state.update(await self.orchestrator.dispatch(state))
            route=self.orchestrator.route(state)
            if route=='finish':
                break
            if route=='knowledge_rag':
                queries.append(task_policy_query(state['task_plan']))
                state['knowledge_evidence']=evidence or {'status':'clarify','reason_code':'no_evidence'}
                state['sub_results']['knowledge_rag']='时效资料 [1]' if evidence else '资料不足'
            else:
                state=await self.orchestrator.business(state)
            state.update(await self.orchestrator.collect(state))
        return state,queries

    async def test_order_survives_missing_policy_and_uses_exact_clause(self):
        before=await self.facts()
        goal=f'退款什么时候到账？同时帮我查询订单 {self.order}'
        state,queries=await self.run_tasks(goal,['policy_lookup','order_query'],{'order_id':self.order})
        self.assertEqual(len(queries),1)
        self.assertIn('退款什么时候到账',queries[0])
        self.assertNotIn('订单',queries[0])
        policy,order=state['task_plan']['tasks']
        self.assertEqual(policy['source']['text'],goal[policy['source']['start']:policy['source']['end']])
        self.assertEqual(policy['source']['message_id'],'message-a')
        self.assertEqual((policy['status'],order['status'],order['depends_on']),('blocked','completed',[]))
        self.assertIn('到账',state['sub_results'][policy['id']])
        self.assertIn(self.order,state['sub_results'][order['id']])
        self.assertEqual(public_plan(state['task_plan'])['status'],'partial')
        self.assertNotIn('source',public_plan(state['task_plan'])['tasks'][0])
        self.assertEqual(before,await self.facts())

    async def test_current_policy_and_order_both_complete(self):
        goal=f'只查退货运费由谁承担，同时查询订单 {self.order}'
        state,queries=await self.run_tasks(goal,['policy_lookup','order_query'],{'order_id':self.order},
            clauses={'policy_lookup':'运费由谁承担','order_query':self.order},
            evidence={'protocol':'grounded-rag-v1','status':'answered','citations':[{'document_id':'fixture'}]})
        self.assertEqual(queries,['只查退货运费由谁承担'])
        self.assertEqual(state['task_plan']['status'],'completed')
        self.assertEqual(state['sub_results']['t1'],'时效资料 [1]')
        self.assertIn(self.order,state['sub_results']['t2'])

    async def test_conditional_prerequisite_failure_prevents_draft(self):
        before=await self.facts()
        policy='请说明退款运费政策'
        order=f'核验订单 {self.order}'
        write='如果根据这条政策可以办理就帮我申请退款100元'
        state,_=await self.run_tasks('，'.join([policy,order,write]),['policy_lookup','order_eligibility','ticket_create'],
                {'type':'refund','order_id':self.order,'requested_amount':'100.00','summary':'退款申请','details':'商品不合适'},
                clauses={'policy_lookup':policy,'order_eligibility':order,'ticket_create':write})
        self.assertEqual(state['task_plan']['status'],'partial')
        self.assertEqual(state['task_plan']['tasks'][-1]['reason_code'],'TASK_DEPENDENCY_UNSATISFIED')
        self.assertFalse((state.get('action_plan') or {}).get('tool')=='ticket_create')
        self.assertEqual(before,await self.facts())

    async def test_ambiguous_resource_clarifies_and_independent_read_finishes(self):
        goal=f'查询 TK-one 和 TK-two 的事件，同时查询订单 {self.order}'
        state,_=await self.run_tasks(goal,['ticket_events','order_query'],{'ticket_id':'TK-one','order_id':self.order})
        self.assertEqual(state['task_plan']['status'],'needs_information')
        self.assertEqual(state['task_plan']['missing_fields'],['ticket_id'])
        self.assertIn(self.order,state['sub_results']['t1'])
        self.assertEqual(state['task_plan']['tasks'][-1]['status'],'needs_information')

    async def test_list_and_events_verify_each_resource_and_keep_foreign_ids_private(self):
        state,_=await self.run_tasks('列出我的工单，再查刚才那张的事件记录',['ticket_list','ticket_events'],{})
        self.assertEqual(state['task_plan']['status'],'completed')
        self.assertEqual(state['task_plan']['tasks'][1]['depends_on'],['t1'])
        self.assertIn(self.ticket,state['sub_results']['t1'])
        self.assertIn('事件',state['sub_results']['t2'])
        state,_=await self.run_tasks('列出我的工单，再查 TK-foreign 的事件记录',
                                     ['ticket_list','ticket_events'],{'ticket_id':'TK-foreign'})
        self.assertEqual(state['task_plan']['status'],'partial')
        self.assertEqual(state['task_plan']['tasks'][1]['reason_code'],'TASK_VALIDATION_FAILED')
        self.assertNotIn('TK-foreign',state['sub_results']['t2'])

    async def test_untraceable_model_quote_requests_clarification_and_v1_remains_readable(self):
        state,queries=await self.run_tasks(f'退款什么时候到账，同时查订单 {self.order}',
            ['policy_lookup','order_query'],{'order_id':self.order},clauses={'policy_lookup':'七日无理由退货'})
        self.assertEqual(state['task_plan']['status'],'blocked')
        self.assertFalse(queries)
        self.assertEqual(state['task_plan']['tasks'][0]['reason_code'],'TASK_SOURCE_AMBIGUOUS')
        plan={'id':'old','actor_id':'a','session_id':'s','context_hash':'','goal':'旧问题',
              'tasks':[{'id':'t1','kind':'policy_lookup'}]}
        self.assertEqual(parse_task_plan(plan).protocol,PROTOCOL)
