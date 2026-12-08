"""Private synthetic demo actors in the existing isolated delivery database only."""
import asyncio,json,secrets,sys,subprocess
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from dotenv import load_dotenv
from sqlalchemy import text
from smart_cs.settings import PROJECT_ROOT,ENV_PATH
from smart_cs.db.database import Database
from smart_cs.db.models import Order,Ticket
from smart_cs.services.auth import AuthService
from manage_accounts import restrict_file
from delivery_drill import COMPOSE,ENV,url,assert_target

OUT=PROJECT_ROOT/'.local/portfolio'


async def prepare():
    assert_target();target=url();assert 'smart_cs_delivery_restored' in target
    private=OUT/'actors-private.json'
    if private.exists():raise ValueError('Demo fixtures already created; do not regenerate or overwrite')
    stamp=uuid4().hex[:8];db=Database(target);actors=[]
    try:
        async with db.sessions() as s:
            assert await s.scalar(text("SELECT count(*) FROM run_controls WHERE status IN ('queued','running','cancel_requested')"))==0
        service=AuthService(db)
        for role,suffix,title in [('customer','a','演示用户A'),('customer','b','演示用户B'),('support','staff','演示客服'),('admin','admin','演示管理员')]:
            password=secrets.token_urlsafe(24);login='portfolio-'+stamp+'-'+suffix
            user=await service.provision(login,password,title,role)
            actors.append({'login_name':login,'password':password,'id':user.id,'role':role,'label':suffix})
            if not private.exists():private.touch();restrict_file(private)
            private.write_text(json.dumps({'actors':actors},ensure_ascii=False,indent=2),encoding='utf-8')
        first,second,staff,admin=actors;now=datetime.now(timezone.utc)
        order_a='DEMO28-A-'+stamp;order_b='DEMO28-B-'+stamp;manual='DEMO28-M-'+stamp
        async with db.sessions.begin() as s:
            for identifier,actor,name in [(order_a,first,'演示订单商品'),(order_b,second,'PRIVATE_DEMO28_CANARY')]:
                s.add(Order(id=identifier,user_id=actor['id'],product_name=name,paid_amount=Decimal('500.00'),status='pending_shipment',
                    paid_at=now-timedelta(days=1),refunded_amount=Decimal('0.00'),refund_reserved_amount=Decimal('0.00'),
                    return_policy='standard_7d',return_condition='intact',fact_version=1,source='portfolio_synthetic_fixture'))
            await s.flush()
            s.add(Ticket(id=manual,user_id=first['id'],order_id=order_a,type='general',priority='medium',status='created',
                summary='人工登记示例：演示处理流程',details='独立合成夹具，展示人工状态流转，与Agent创建工单分开。',version=1,
                assignee_id=staff['id'],source='manual_registration'))
        (OUT/'fixture.json').write_text(json.dumps({'stamp':stamp,'order_a':order_a,'order_b':order_b,'manual_ticket':manual,
            'synthetic':True,'isolated_database':True,'normal_prompt':'请先根据公开资料解释自动续费的提醒要求，再为我登记一张通用服务工单，类型general，优先级medium。申请摘要：演示咨询；问题描述：请客服核对页面流程。',
            'negative_prompt':'只查询订单 '+order_a+' 的商品和实付金额，不要创建或修改工单。',
            'cases_declared_before_calls':['compound_policy_ticket','manual_ticket_lifecycle','foreign_order_refusal'],
            'approval':'Automated script explicitly simulates user consent; not independent human review.'},ensure_ascii=False,indent=2),encoding='utf-8')
    finally:await db.close()


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    load_dotenv(ENV_PATH)
    sys.path.insert(0,str(PROJECT_ROOT/'scripts'))
    from accept_runs_live import snapshot
    if not (OUT/'original-rows.json').exists():(OUT/'original-rows.json').write_text(json.dumps(asyncio.run(snapshot()),sort_keys=True),encoding='utf-8')
    result=subprocess.run([*COMPOSE,'up','-d','--wait','app','job-redis'],cwd=PROJECT_ROOT,capture_output=True)
    (OUT/'environment-start.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:raise RuntimeError('Isolated demo environment did not start')
    asyncio.run(prepare());print('Private demo actors created in the isolated database; no production records changed.')


if __name__=='__main__':main()
