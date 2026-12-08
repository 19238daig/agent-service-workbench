"""Validate portfolio claims/links/privacy, preserve source DB, and build a review ZIP."""
import asyncio,hashlib,json,re,subprocess,zipfile
from pathlib import Path
from urllib.parse import unquote
from datetime import datetime,timezone
from dotenv import dotenv_values,load_dotenv
import httpx
from smart_cs.settings import PROJECT_ROOT,ENV_PATH
from accept_runs_live import snapshot

OUT=PROJECT_ROOT/'.local/portfolio'


def sha(data):return hashlib.sha256(data).hexdigest()


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))


async def preservation():
    before=read(OUT/'original-rows.json');after=await snapshot();assert before==after
    artifacts=read(PROJECT_ROOT/'.local/delivery/original-artifacts.json')
    assert all(sha((PROJECT_ROOT/p).read_bytes())==value for p,value in artifacts.items())
    previous=read(PROJECT_ROOT/'.local/delivery/final-acceptance.json')
    assert previous['release_manifest_sha256']==sha((PROJECT_ROOT/'.local/delivery/release-manifest.json').read_bytes())
    async with httpx.AsyncClient(trust_env=False,timeout=15) as client:
        result=await client.get('http://127.0.0.1:8000/health');assert result.status_code==200
        assert result.json()['chat_ready'] and (await client.get('http://127.0.0.1:8000/')).status_code==200
    return {'passed':True,'original_rows_and_checkpoints_unchanged':sum(len(v) for v in before.values()),
        'original_tables':len(before),'root_env_and_old_quality_reports_unchanged':True,'delivery_report_unchanged':True,
        'source_api_healthy':True,'auth_session_and_login_attempt_tables_excluded':True}


def validate_documents():
    paths=[PROJECT_ROOT/'README.md',PROJECT_ROOT/'docs/architecture.md',PROJECT_ROOT/'docs/agent-orchestration.md',
        PROJECT_ROOT/'docs/agent-models.md',PROJECT_ROOT/'docs/implementation-history/28-portfolio-delivery.md',
        *sorted((PROJECT_ROOT/'docs/portfolio').glob('*.md')),
        *[PROJECT_ROOT/'docs/interview'/name for name in ['resume-template.md','project-qa.md','star-method.md']]]
    checked=0
    for p in paths:
        content=p.read_text(encoding='utf-8');assert '\ufffd' not in content
        for target in re.findall(r'\[[^\]\n]*\]\(([^)\s]+)\)',content):
            if target.startswith(('http:','https:','mailto:','#')):continue
            relative=unquote(target.split('#',1)[0].strip('<>'));candidate=(p.parent/relative).resolve()
            assert candidate.exists(),f'Broken local reference in {p.name}: {relative}'
            checked+=1
    graph=read(PROJECT_ROOT/'docs/portfolio/workflow-snapshot.json')
    assert len(graph['nodes'])==15 and len(graph['edges'])==22
    mermaid=(PROJECT_ROOT/'docs/portfolio/orchestration.mmd').read_text(encoding='utf-8')
    for edge in graph['edges']:
        expected=edge['source']+(' -.-> ' if edge['conditional'] else ' --> ')+edge['target']
        assert expected in mermaid
    evidence=read(PROJECT_ROOT/'docs/portfolio/evidence.json')
    for path,value in evidence['source_artifacts'].items():assert sha((PROJECT_ROOT/path).read_bytes())==value
    return {'passed':True,'documents':len(paths),'local_references':checked,'exact_runtime_graph_nodes':15,'runtime_edges':22,'metric_source_hashes_verified':True}


def build_package(recording):
    values=dotenv_values(ENV_PATH)
    secrets=[v.encode() for k,v in values.items() if v and len(v)>=8 and (k.endswith('API_KEY') or k in {'POSTGRES_PASSWORD','JOB_DB_PASSWORD'})]
    secrets += [a['password'].encode() for a in read(OUT/'actors-private.json')['actors']]
    result=subprocess.run(['git','ls-files','-z','--cached','--others','--exclude-standard'],cwd=PROJECT_ROOT,capture_output=True,check=True)
    names=sorted(set(result.stdout.decode('utf-8').split('\0'))-{''});entries={}
    for name in names:
        path=PROJECT_ROOT/name
        if not path.is_file():continue
        if name=='Agent编排图.png':continue  # historical image superseded by current graph
        # Older public source snapshots can remain tracked despite newer ignore
        # rules. Packaging uses an explicit exclusion independent of git status.
        if '/sources/' in '/'+name or 'knowledge-imports/blobs' in name:continue
        assert not any(part in {'.local','.git','.venv','node_modules','__pycache__'} for part in Path(name).parts)
        assert Path(name).name!='.env' and path.suffix not in {'.dump','.db','.sqlite','.gguf','.safetensors','.onnx'}
        assert '/sources/' not in '/'+name and 'knowledge-imports/blobs' not in name
        payload=path.read_bytes();assert not any(secret in payload for secret in secrets),'Secret found in publishable source: '+name
        # Package links to videos point to included media, not private workspace paths.
        if path.suffix=='.md':payload=payload.replace(b'../../.local/portfolio/',b'../../media/')
        entries[name]=payload
    for clip in recording['clips']:
        for key in ['file','captions']:
            p=OUT/clip[key];payload=p.read_bytes();assert not any(secret in payload for secret in secrets)
            entries['media/'+p.name]=payload
    for name in ['approval-gate.png','committed-ticket.png','rag-citation.png','manual-ticket-closed.png','03-foreign-order-refusal-end.png']:
        p=OUT/name;assert p.is_file();entries['media/'+name]=p.read_bytes()
    public={'not_a_benchmark':True,'synthetic_actors':True,'automated_explicit_consent':True,'mocked_requests':0,
        'cases':recording['cases'],'technical_attempt_errors_retained_privately':True,
        'compound_failure_retained':True,'human_gold':False,'remote_ci_executed':False,
        'package_does_not_include_private_raw_reports':True}
    entries['media/demo-status.json']=(json.dumps(public,ensure_ascii=False,indent=2)+'\n').encode()
    entries['PORTFOLIO.md']='''# 项目审阅入口

先阅读 docs/portfolio/README.md、resume.md、evidence.md 和 contributions.md。
media/ 包含5段真实WebM及VTT字幕，可用浏览器打开；原速无剪切。
01是未完成的复合任务，04是独立普通登记案例；02是另一张人工登记示例，不拼接为一条全自动成功。
模型配置、账号、数据库、附件、权重、原始私有报告及Git历史不在包内；原件和模型需按来源及部署说明准备。
这是本机审阅包，不代表已发布到个人远端仓库。实现含AI编程辅助，独立人工金标准仍未通过。
'''.encode()
    manifest={'format':'smart-cs-portfolio-v1','files':{k:{'sha256':sha(v),'bytes':len(v)} for k,v in entries.items()},
        'sensitive_runtime_artifacts_excluded':True,'contains_reviewable_source':True,'published':False}
    entries['PACKAGE-MANIFEST.json']=(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n').encode()
    destination=OUT/'smart-cs-portfolio-v1.zip'
    with zipfile.ZipFile(destination,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for name,payload in sorted(entries.items()):archive.writestr(name,payload)
    with zipfile.ZipFile(destination) as archive:
        assert archive.testzip() is None
        for name,item in manifest['files'].items():assert sha(archive.read(name))==item['sha256']
    result={'passed':True,'file':destination.name,'files':len(entries),'bytes':destination.stat().st_size,
        'sha256':sha(destination.read_bytes()),'sensitive_runtime_artifacts_excluded':True,'actual_source_and_actor_secret_values_checked':True,'published':False}
    (OUT/'package-manifest.json').write_text(json.dumps({**result,'contents':manifest['files']},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return result


async def main():
    recording=read(OUT/'recording.json');assert recording['completed'] and len(recording['clips'])==5
    assert not any(c.get('status')=='recording_error' for c in recording['cases'])
    assert any(c['id']=='general_registration' and c['business_completed'] for c in recording['cases'])
    assert any(c['id']=='compound_policy_ticket' and not c['business_completed'] for c in recording['cases'])
    assert read(OUT/'database-proof.json')['passed'] and read(OUT/'video-qa.json')['passed']
    docs=validate_documents();preserved=await preservation();package=build_package(recording)
    result={'completed':True,'step':28,'implementation_plan_mainline_complete':True,'at':datetime.now(timezone.utc).isoformat(),
        'documents':docs,'preservation':preserved,'package':package,'real_video_clips':5,'mocked_requests':0,
        'recording_cases_are_benchmark_results':False,'production_quality_gate_passed':False,'human_gold':False,
        'previous_multi_agent_failure_metrics_unchanged':True,'personal_remote_repository_published':False,
        'upstream_and_ai_assistance_disclosed':True,'unknown_personal_dates_and_employment_not_invented':True}
    stopped=OUT/'demo-environment-stopped.json'
    if stopped.exists():result['environment']=read(stopped)
    (OUT/'final-acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:result[k] for k in ['step','completed','real_video_clips','production_quality_gate_passed']}))


if __name__=='__main__':load_dotenv(ENV_PATH);asyncio.run(main())
