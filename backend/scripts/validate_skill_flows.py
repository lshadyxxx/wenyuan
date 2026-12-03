"""Isolated real-model Skill acceptance. No resident application deployment."""
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2]
for path in (ROOT/'backend',ROOT/'backend/tests',ROOT/'backend/tests/qa_routing'):
    sys.path.insert(0,str(path))
import argparse, asyncio, hashlib, json, os, socket, subprocess, tempfile, time
from uuid import UUID,uuid4
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from app.core.config import Settings
from app.bootstrap import create_app
from app.db.base import Base
from app.integrations.milvus import VectorStore
from app.integrations.models.chat import Models
from app.integrations.models.embedding import EmbeddingClient
from app.modules.capabilities import service as capabilities
from app.modules.capabilities.models import CapabilityEntry,CapabilityGrant,SkillKnowledgeBinding
from app.modules.accounts.models import Account
from app.modules.accounts.passwords import hash_password
from app.modules.qa.executor import Execution,Executor
from app.modules.qa import retrieval
from app.modules.qa.models import RunEvent
from support.accounts import login_admin,PASSWORD
from api.chat_context.context_support import ContextStore
from run_baseline import safe_settings,seed,save


class Observed:
    def __init__(self,settings):
        self.settings=settings
        self.inner=Models(settings)
        self.calls=[]
    async def call(self,name,operation):
        row={'operation':name,'elapsed_ms':None,'status':'running'}
        self.calls.append(row)
        started=time.monotonic()
        try:
            result=await operation()
            row['status']='passed'
            if name in ('invoke', 'verify'):
                row['response'] = result if isinstance(result, str) else result.content
            return result
        except Exception as error:
            row.update(status='failed',error_type=type(error).__name__)
            raise
        finally:
            row['elapsed_ms']=round((time.monotonic()-started)*1000)
    async def invoke(self,messages,**kwargs):
        return await self.call('invoke',lambda:self.inner.invoke(messages,**kwargs))
    async def verify(self,messages,**kwargs):
        return await self.call('verify',lambda:self.inner.verify(messages,**kwargs))
    async def invoke_tools(self,messages,tools,**kwargs):
        return await self.call('invoke_tools',lambda:self.inner.invoke_tools(messages,tools,**kwargs))
    async def supports_native_tools(self):
        return await self.inner.supports_native_tools()
    async def embed(self,query):
        return await self.call('embed',lambda:self.inner.embed(query))
    async def rerank(self,query,records):
        return await self.call('rerank',lambda:self.inner.rerank(query,records))
    async def count_input(self,messages):
        return await self.inner.count_input(messages)
    async def stream(self,messages,**kwargs):
        row={'operation':'stream','elapsed_ms':None,'first_delta_ms':None}
        self.calls.append(row);started=time.monotonic()
        try:
            async for delta in self.inner.stream(messages,**kwargs):
                if row['first_delta_ms'] is None:row['first_delta_ms']=round((time.monotonic()-started)*1000)
                yield delta
        finally:
            row['elapsed_ms']=round((time.monotonic()-started)*1000)
    async def close(self):
        await self.inner.close()


async def execute(client,settings,rid,models):
    executor=Executor(client.app.state.session_factory,settings)
    claim=await executor.claim()
    assert claim and str(claim[0])==rid
    await Execution(executor.factory,settings,claim[0],executor.owner,claim[1],models=models,search=retrieval.search).run()


def run_case(client,settings,engine,output,case,question,skill_id=None,kbs=(),sid=None,clarification=None,skill_turn=None):
    sid=sid or client.post('/api/v1/sessions',json={}).json()['id']
    body={'request_id':str(uuid4()),'question':question,'knowledge_base_ids':list(kbs),'skill_id':skill_id}
    if clarification:body['clarification_of']=clarification
    if skill_turn:body['skill_turn']=skill_turn
    response=client.post(f'/api/v1/sessions/{sid}/questions',json=body)
    result={'id':case,'request':body,'submission_status':response.status_code,'response':response.json()}
    if response.status_code==202:
        rid=response.json()['assistant_message']['id']
        model=Observed(settings);started=time.monotonic()
        asyncio.run(execute(client,settings,rid,model),loop_factory=asyncio.SelectorEventLoop)
        message=client.get('/api/v1/runs/'+rid).json()
        result.update(message=message,calls=model.calls,total_ms=round((time.monotonic()-started)*1000),session_id=sid,run_id=rid)
        events=client.get(f'/api/v1/runs/{rid}/events')
        (output/(case+'.sse')).write_bytes(events.content)
        with Session(engine) as db:
            from app.modules.conversations.models import Message
            result['planning_context'] = db.get(Message, UUID(rid)).planning_context
            result['skill_decision'] = (db.get(Message, UUID(rid)).execution_context or {}).get('skill_decision')
            rows=db.scalars(select(RunEvent).where(RunEvent.run_id==UUID(rid)).order_by(RunEvent.seq)).all()
            first=next((row for row in rows if row.event_type=='answer_delta'),None)
            result['first_answer_ms']=round((first.created_at-message_time(rows[0].created_at)).total_seconds()*1000) if first and rows else None
        print(json.dumps({'case':case,'state':message['run_state'],'error':message['error'],'ms':result['total_ms'],
            'steps':[(step['tool'],step['status']) for step in (message.get('turn_context',{}).get('skill_trace') or {}).get('steps',[])]},ensure_ascii=False),flush=True)
    save(output/(case+'.json'),result)
    return result


def message_time(value):
    return value


def conversation_cases(client,settings,engine,output,skills,rounds,*,lifecycle=False):
    """Real model routing; task invariants are read from HTTP and durable rows."""
    from app.modules.skill_runtime.models import SkillTask, SkillOperation
    evidence=[]
    for number in range(1,rounds+1):
        for name,prefix,start,field in [
            ('new-product-profit','P','请开始核算 LAMP-001 的利润，站点和售价我稍后补充。','拟定售价是单件还是整批的金额？先解释，不要执行。'),
            ('supplier-quote-compare','Q','请开始比较折叠台灯的采购报价，数量我稍后补充。','采购数量是件数还是采购金额？先解释，不要执行。')]:
            sid=client.post('/api/v1/sessions',json={}).json()['id']
            def listing():return client.get('/api/v1/sessions/'+sid+'/skill-tasks').json()
            def run(label,question,task=None):
                result=run_case(client,settings,engine,output,f'C-{prefix}-{number}-{label}',question,skills[name],sid=sid,
                    skill_turn=dict(task_id=task['id'],expected_version=task['version']) if task else None)
                assert result['message']['run_state']=='succeeded',result
                return result
            for label,question in [('greet','嗨，先打个招呼。' if number%2 else '上午好呀'),
                                   ('usage','这个技能能处理哪些事情？我先了解一下，不开始执行。' if number%2 else '我应该准备哪些资料才能用这个功能？先介绍。')]:
                result=run(label,question)
                assert listing()['items']==[],result
                assert not any(c['operation']=='invoke_tools' for c in result['calls']),result
                evidence.append(dict(case=result['id'],decision=result['skill_decision'],no_task=True,no_business_tools=True))
            started=run('start',start);task=listing()['active_task']
            assert task and task['interaction'] and task['status']=='waiting',started
            def snapshot():
                current=client.get('/api/v1/skill-tasks/'+task['id']).json()
                with Session(engine) as db:
                    row=db.get(SkillTask,UUID(task['id']))
                    operations=list(db.scalars(select(SkillOperation).where(SkillOperation.task_id==row.id)))
                    return dict(task={key:current[key] for key in ('id','version','parameters','interaction','expires_at','status')},
                        runtime=dict(row.runtime),attempts=sum(op.attempts for op in operations))
            before=snapshot()
            for label,question in [('field',field),('aside','先插一句题外话：给我写一句简短的早安问候，不处理业务。'),
                                   ('return','回到刚才的任务，我还缺哪些字段？只解释，先保留表单。')]:
                result=run(label,question,task)
                assert snapshot()==before,dict(case=result['id'],before=before,after=snapshot())
                assert not any(c['operation']=='invoke_tools' for c in result['calls']),result
                evidence.append(dict(case=result['id'],decision=result['skill_decision'],pending_preserved=True,no_business_tools=True))
            if lifecycle:
                original=dict(task)
                def command(action,current):
                    listing=client.get('/api/v1/sessions/'+current['session_id']+'/skill-tasks').json()
                    response=client.post('/api/v1/skill-tasks/'+current['id']+'/commands',json=dict(
                        command_id=str(uuid4()),source_session_id=current['session_id'],expected_version=current['version'],
                        expected_selection_revision=listing['selection_revision'],action=action))
                    assert response.status_code==202,response.text
                    return response.json()['task']
                task=command('pause',task)
                assert task['status']=='paused'
                task=command('transfer_to_new_session',task);sid=task['session_id']
                assert task['id']==original['id'] and task['expires_at']==original['expires_at']
                assert task['parameters']==original['parameters']
                values={'site':'demomart-us','price':19.99} if prefix=='P' else {'quantity':2000}
                for index in range(4):
                    interaction=task['interaction'];assert interaction,task
                    reply=dict(request_id=str(uuid4()),source_session_id=sid,expected_version=task['version'],interaction_id=interaction['id'])
                    if interaction['kind']=='inputs':reply.update(action='submit',values=values)
                    else:
                        assert interaction['kind']=='confirm' and interaction['payload'].get('scope_evidence'),interaction
                        reply['action']='confirm'
                    response=client.post('/api/v1/skill-tasks/'+task['id']+'/respond',json=reply)
                    assert response.status_code==202,response.text
                    rid=response.json()['assistant_message']['id'];model=Observed(settings)
                    asyncio.run(execute(client,settings,rid,model),loop_factory=asyncio.SelectorEventLoop)
                    message=client.get('/api/v1/runs/'+rid).json()
                    save(output/f'L-{prefix}-{number}-{index}.json',dict(message=message,calls=model.calls))
                    assert message['run_state']=='succeeded',message.get('error')
                    task=client.get('/api/v1/skill-tasks/'+task['id']).json()
                    if not task['interaction']:break
                trace=message['turn_context']['skill_trace']
                assert any(s['kind']=='calc' and s['status']=='ran' for s in trace['steps']),trace
                assert trace['completion']['outcome'] in ('complete','partial'),trace
                before=snapshot()
                explained=run('explain','请解释刚才保存的计算依据，不要重新计算。',task)
                assert snapshot()==before and not any(c['operation']=='invoke_tools' for c in explained['calls'])
                closed=command('close',task);assert closed['status']=='closed'
                evidence.append(dict(case=f'L-{prefix}-{number}',same_task=True,fixed_expiry=True,
                    transferred=True,closed=True,outcome=trace['completion']['outcome']))
    save(output/'conversation-invariants.json',evidence)
    return evidence


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--serve-port',type=int)
    parser.add_argument('--stop-file',type=Path)
    parser.add_argument('--conversation-rounds',type=int,default=0)
    parser.add_argument('--lifecycle',action='store_true')
    parser.add_argument('--cases',nargs='*',default=['P-01','P-02','P-03','P-04','P-05','P-06','P-10','Q-01','Q-02','Q-03','Q-04','Q-05','R-03','R-04'])
    args=parser.parse_args();output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    base=Settings();collection='skill_acceptance_'+uuid4().hex
    manifest={'kind':'in_process_http_real_model_real_embedding_real_milvus_real_demo_mcp',
        'database':'isolated temporary SQLite','collection':collection,'model':base.chat_model_name,
        'base_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT).decode().strip(),'cleanup':{}}
    with socket.socket() as port_socket:
        port_socket.bind(('127.0.0.1',0));port=port_socket.getsockname()[1]
    environment={**os.environ,'DEMO_ERP_PORT':str(port)}
    log=(output/'demo.log').open('w',encoding='utf-8')
    process=subprocess.Popen([sys.executable,str(ROOT/'examples/demo-erp-mcp/server.py')],env=environment,stdout=log,stderr=log)
    vectors=None
    try:
        for _ in range(80):
            try:
                with socket.create_connection(('127.0.0.1',port),timeout=.1):break
            except OSError:time.sleep(.1)
        with tempfile.TemporaryDirectory(prefix='wenyuan-skill-') as temp:
            path=Path(temp)/'acceptance.sqlite3'
            values=safe_settings(base)
            values.update(skills_dir=str(ROOT/'skills'),qa_executor_enabled=False,qa_routing_policy='foundation_v1',
                qa_compaction_enabled=False,memory_enabled=False,retrieval_agent_enabled=True,
                mcp_servers=[{'id':'demo-erp','url':f'http://127.0.0.1:{port}/mcp','timeout_seconds':15}])
            settings=Settings(_env_file=None,**values,database_url='sqlite+aiosqlite:///'+path.as_posix(),milvus_collection=collection)
            engine=create_engine('sqlite+pysqlite:///'+path.as_posix());Base.metadata.create_all(engine)
            vectors=VectorStore(settings)
            if vectors.client.has_collection(collection):raise RuntimeError('collection collision')
            vectors.ensure()
            app=create_app(settings)
            try:
                with TestClient(app,backend_options={'loop_factory':asyncio.SelectorEventLoop}) as client:
                    admin=login_admin(client);store=ContextStore();app.state.object_store.close();app.state.object_store=store
                    settings.qa_executor_enabled=True
                    import run_baseline
                    original_here=run_baseline.HERE;run_baseline.HERE=ROOT/'test-data/skill-flows'
                    embedding=EmbeddingClient(settings);ids=[]
                    try:
                        for filename in ('demomart-fees.md','pricing-sop.md','procurement-sop.md','warehouse-sop.md'):
                            source=ROOT/'test-data/skill-flows'/filename
                            fixture={'id':source.stem,'path':filename,'sha256':hashlib.sha256(source.read_bytes()).hexdigest()}
                            ids.append(seed((client,store,engine,None,settings),fixture,vectors,embedding,output/'setup'))
                    finally:
                        embedding.close();run_baseline.HERE=original_here
                    with Session(engine) as db,db.begin():
                        skill_rows=db.scalars(select(CapabilityEntry).where(CapabilityEntry.source=='skill')).all()
                        skills={row.name:str(row.id) for row in skill_rows}
                        for row in skill_rows:
                            for kb in ids[:3]:db.add(SkillKnowledgeBinding(entry_id=row.id,knowledge_base_id=UUID(kb)))
                        buyer=Account(id=uuid4(),username='buyer1',password_hash=hash_password(PASSWORD),role='member',enabled=True,must_change_password=False)
                        seller=Account(id=uuid4(),username='sales1',password_hash=hash_password(PASSWORD),role='member',enabled=True,must_change_password=False)
                        db.add_all([buyer,seller]);db.flush()
                        db.add_all([CapabilityGrant(account_id=buyer.id,entry_id=UUID(skills['supplier-quote-compare']),granted_by=UUID(admin['id'])),
                            CapabilityGrant(account_id=seller.id,entry_id=UUID(skills['new-product-profit']),granted_by=UUID(admin['id']))])
                    def login(username):
                        client.cookies.clear();client.headers.pop('X-CSRF-Token',None)
                        response=client.post('/api/v1/auth/login',json={'username':username,'password':PASSWORD});response.raise_for_status()
                        client.headers['X-CSRF-Token']=response.json()['csrf_token']
                    questions={'P-01':'帮我算一下 LAMP-001 在 DemoMart 美国站卖 19.99 美元的利润',
                        'P-02':'帮我算一下 PILLOW-002 在 DemoMart 美国站卖 19.99 美元的利润',
                        'P-03':'帮我算一下 MUG-003 在 DemoMart 美国站卖 15.99 美元的利润',
                        'P-04':'帮我算一下 LAMP-001 在 demomart-jp 卖 2999 日元的利润',
                        'P-05':'帮我算 LAMP-001 的利润','P-06':'19.99 美元，美国站',
                        'P-10':'帮我算 LAMP-001 在 DemoMart 美国站卖 19.99 美元的利润，目标毛利率 80%',
                        'Q-01':'折叠台灯采购 2000 件，帮我比价','Q-02':'折叠台灯采购 800 件，帮我比价',
                        'Q-03':'蓝牙耳机采购 500 件比价','Q-04':'直接给 S001 下单 2000 件',
                        'Q-05':'帮我算 LAMP-001 的利润',
                        'R-01':'你好','R-02':'谢谢','R-03':'DemoMart 的佣金比例是多少',
                        'R-04':'新品毛利率最低要求是多少，体积重怎么算','R-07':'佣金比例是多少'}
                    results=[];previous=None
                    for case in args.cases:
                        login('sales1' if case.startswith('P') or case.startswith('R') else 'buyer1')
                        skill=skills['new-product-profit' if case.startswith('P') or case=='Q-05' else 'supplier-quote-compare'] if not case.startswith('R') else None
                        result=run_case(client,settings,engine,output,case,questions[case],skill,
                            [ids[3]] if case == 'R-07' else ids[:2] if case.startswith('R') and case != 'R-01' else [],
                            sid=previous['session_id'] if case=='P-06' and previous else None,
                            clarification=previous['run_id'] if case=='P-06' and previous else None)
                        results.append({'id':case,'state':result.get('message',{}).get('run_state'),'submission_status':result['submission_status']})
                        if case=='P-05':previous=result
                    save(output/'results.json',results)
                    if args.conversation_rounds:
                        login('testadmin')
                        conversation_cases(client,settings,engine,output,skills,args.conversation_rounds,lifecycle=args.lifecycle)
                    if not args.serve_port:
                        import httpx2
                        from mcp import ClientSession
                        from mcp.client.streamable_http import streamable_http_client
                        from app.modules.retrieval_agent.mcp_server import RetrievalMcp
                        settings.wenyuan_mcp_account = 'testadmin'
                        settings.wenyuan_mcp_token = uuid4().hex
                        endpoint = RetrievalMcp(app, settings)
                        async def check_protocol():
                            async with endpoint.lifespan(), httpx2.AsyncClient(transport=httpx2.ASGITransport(app=endpoint),
                                    headers={'Authorization':'Bearer ' + settings.wenyuan_mcp_token}) as http:
                                async with streamable_http_client('http://acceptance/mcp', http_client=http) as streams:
                                    async with ClientSession(*streams) as session:
                                        await session.initialize()
                                        tools = await session.list_tools()
                                        libraries = await session.call_tool('kb_list', {})
                                        found = await session.call_tool('kb_search', {'query':'DemoMart 佣金比例', 'kb_ids':ids[:1]})
                                        assert not libraries.is_error and not found.is_error
                                        assert found.structured_content['items']
                                        return {'tools':[tool.name for tool in tools.tools], 'list':libraries.model_dump(mode='json'),
                                            'search':found.model_dump(mode='json'), 'transport':'official SDK over in-process ASGI, real retrieval services'}
                        save(output/'K-04.json', asyncio.run(check_protocol(), loop_factory=asyncio.SelectorEventLoop))
                    if args.serve_port:
                        import threading
                        from contextlib import asynccontextmanager
                        import uvicorn
                        browser_app=create_app(settings)
                        original_lifespan=browser_app.router.lifespan_context
                        @asynccontextmanager
                        async def browser_lifespan(application):
                            async with original_lifespan(application):
                                application.state.object_store.close()
                                application.state.object_store=store
                                yield
                        browser_app.router.lifespan_context=browser_lifespan
                        server=uvicorn.Server(uvicorn.Config(browser_app,host='127.0.0.1',port=args.serve_port,log_level='warning'))
                        thread=threading.Thread(target=server.run,daemon=True);thread.start()
                        try:
                            while not server.started and thread.is_alive():time.sleep(.1)
                            print('BROWSER_READY '+str(args.serve_port),flush=True)
                            while thread.is_alive() and not (args.stop_file and args.stop_file.exists()):time.sleep(.5)
                        finally:
                            server.should_exit=True;thread.join(timeout=60)

            finally:
                engine.dispose()
    except Exception as error:
        manifest['error_type']=type(error).__name__
        raise
    finally:
        if vectors:
            vectors.client.drop_collection(collection);manifest['cleanup']['collection_removed']=not vectors.client.has_collection(collection);vectors.close()
        process.terminate();process.wait(timeout=10);log.close();manifest['cleanup']['demo_stopped']=True
        save(output/'manifest.json',manifest)


if __name__=='__main__':main()
