"""Isolated live acceptance for Day 05/05.

Uses a temporary Redis container, a temporary API/worker and real configured
Postgres, MinIO and OpenSandbox. Deletes only files and StudioRuns it created.
Environment requires the two LAB_* passwords and OPEN_SANDBOX_API_KEY.
"""
import asyncio
from contextlib import ExitStack
from datetime import datetime, timezone
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from uuid import uuid4

from dotenv import load_dotenv
import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from packages.database.models import AssetFile, AssetFileVersion, StudioRun, TaskFileBinding
from packages.database.session import build_database_url
from packages.storage.object_store import get_object_store

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / '.env')


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def wait_http(client, path, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if client.get(path).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    raise RuntimeError('API did not become ready')


def expect(resp, status):
    if resp.status_code != status:
        raise AssertionError(f'{resp.request.method} {resp.request.url.path}: expected {status}, got {resp.status_code}: {resp.text[:500]}')
    return resp.json()


async def create_runs(owner, run_ids):
    engine = create_async_engine(build_database_url(admin=True), poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions.begin() as db:
            for rid in run_ids:
                db.add(StudioRun(id=rid, tenant=owner['tenant_id'], owner=owner['user_id'],
                    updated=datetime.now(timezone.utc), doc={'id':rid,'name':'day05-05-e2e',
                    'mode':'lab','rev':0,'state':{},'events':[], 'status':'completed'}))
    finally:
        await engine.dispose()


async def cleanup(run_ids, file_ids):
    if not run_ids and not file_ids:
        return
    engine = create_async_engine(build_database_url(admin=True), poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions.begin() as db:
            keys = (await db.scalars(select(AssetFileVersion.object_key).where(AssetFileVersion.file_id.in_(file_ids)))).all()
            for key in keys:
                get_object_store().delete(key)
            await db.execute(delete(TaskFileBinding).where(TaskFileBinding.run_id.in_(run_ids)))
            await db.execute(delete(AssetFile).where(AssetFile.id.in_(file_ids)))
            await db.execute(delete(StudioRun).where(StudioRun.id.in_(run_ids)))
    finally:
        await engine.dispose()


def main():
    if not os.getenv('OPEN_SANDBOX_API_KEY'):
        raise RuntimeError('OPEN_SANDBOX_API_KEY is required for live OpenSandbox acceptance')
    container = 'day0505-e2e-' + uuid4().hex[:12]
    redis_port, api_port = free_port(), free_port()
    run_ids, file_ids = [], []
    processes = []
    with tempfile.TemporaryDirectory(prefix='day0505-e2e-') as temp_dir, ExitStack() as stack:
        logs = stack.enter_context(open(Path(temp_dir)/'process.log','w+'))
        try:
            subprocess.run(['docker','run','-d','--rm','--name',container,'-p',f'127.0.0.1:{redis_port}:6379','redis:7'], check=True, stdout=subprocess.DEVNULL)
            env = os.environ.copy()
            env['AUDIT_QUEUE_NAMESPACE'] = container
            env['CELERY_BROKER_URL'] = f'redis://127.0.0.1:{redis_port}/0'
            if env.get('DAY05_E2E_USE_ADMIN_DB') == '1':
                env['PLATFORM_DB_USER'] = env['POSTGRES_USER']
                env['PLATFORM_DB_PASSWORD'] = env['POSTGRES_PASSWORD']
                print('NOTE | isolated API/Worker use admin DB credentials', flush=True)
            api = subprocess.Popen(['uv','run','uvicorn','apps.admin_api.main:app','--host','127.0.0.1','--port',str(api_port)],cwd=ROOT,env=env,stdout=logs,stderr=subprocess.STDOUT)
            processes.append(api)
            with httpx.Client(base_url=f'http://127.0.0.1:{api_port}',timeout=30,trust_env=False) as client:
                wait_http(client,'/health')
                def login(name, password_key):
                    token = expect(client.post('/api/v1/auth/login',json={'username':name,'password':os.environ[password_key]}),200)['access_token']
                    return {'Authorization': f'Bearer {token}'}
                owner_headers = login('advisor','LAB_ADVISOR_PASSWORD')
                other_headers = login('shanghai','LAB_SHANGHAI_PASSWORD')
                owner = expect(client.get('/api/v1/auth/me',headers=owner_headers),200)['user']
                other = expect(client.get('/api/v1/auth/me',headers=other_headers),200)['user']
                assert owner['tenant_id'] != other['tenant_id'], 'Cross-tenant test requires distinct tenants'
                run_ids.extend([uuid4().hex, uuid4().hex, uuid4().hex])
                original_tasks = {}
                asyncio.run(create_runs(owner,run_ids))
                for rid in run_ids:
                    upload = expect(client.post('/api/v1/files',headers=owner_headers,
                        data={'project_id':'day0505-e2e','publish':'true'},
                        files={'file':('test.txt','镜头01 测试\n镜头02 测试\n'.encode(),'text/plain')}),201)
                    fid = upload['id']; file_ids.append(fid)
                    expect(client.post('/api/v1/files/bindings',headers=owner_headers,json={'run_id':rid,'file_id':fid}),201)
                    submitted = expect(client.post(f'/api/v1/files/bindings/{rid}/sandbox-audit',headers=owner_headers),202)
                    assert submitted['status'] == 'queued'
                    original_tasks[rid] = submitted['task_id']
                    queued = expect(client.get(f'/api/v1/files/bindings/{rid}/sandbox-audit',headers=owner_headers),200)
                    assert queued['status'] == 'queued'
                    denied = client.get(f'/api/v1/files/bindings/{rid}/sandbox-audit',headers=other_headers)
                    assert denied.status_code in (403,404), denied.status_code
                expect(client.patch(f'/api/v1/files/{file_ids[1]}/status',headers=owner_headers,json={'status':'archived'}),200)
                expect(client.post('/api/v1/files', headers=owner_headers,
                    data={'project_id':'day0505-e2e','publish':'true','file_id':file_ids[2]},
                    files={'file':('test.txt','镜头01 新版本\n'.encode(),'text/plain')}),201)
                expect(client.post('/api/v1/files/bindings',headers=owner_headers,
                    json={'run_id':run_ids[2],'file_id':file_ids[2],'version':2}),201)
                worker = subprocess.Popen(['uv','run','celery','-A','packages.queue.celery_app:celery_app','worker','--loglevel=WARNING','--concurrency=1'],cwd=ROOT,env=env,stdout=logs,stderr=subprocess.STDOUT)
                processes.append(worker)
                statuses = {}
                deadline = time.monotonic()+240
                while time.monotonic() < deadline:
                    for rid in run_ids:
                        statuses[rid] = expect(client.get(f'/api/v1/files/bindings/{rid}/sandbox-audit',headers=owner_headers),200)
                    if all(s['status'] in {'completed','failed','denied','partial'} for s in statuses.values()):
                        break
                    if worker.poll() is not None: raise RuntimeError('Worker exited before jobs finished')
                    time.sleep(1)
                good, revoked, rebound = (statuses[rid] for rid in run_ids)
                assert good['status'] == 'completed', f'normal job: {good}'
                assert good['report']['all_verified'] is True
                assert good['report']['total_shots'] == 2
                assert good['report']['file_count'] == 1
                assert good['report']['items'][0]['file_id'] == file_ids[0]
                assert good['report']['items'][0]['sha256_verified'] is True
                assert revoked['status'] == 'denied', f'authorization revocation: {revoked}'
                assert rebound['status'] == 'failed' and rebound['error_code'] == 'BINDINGS_CHANGED', rebound
                expect(client.patch(f'/api/v1/files/{file_ids[1]}/status',headers=owner_headers,json={'status':'published'}),200)
                retried = expect(client.post(f'/api/v1/files/bindings/{run_ids[1]}/sandbox-audit',headers=owner_headers),202)
                assert retried['task_id'] != original_tasks[run_ids[1]]
                retried_status = None
                deadline = time.monotonic()+180
                while time.monotonic() < deadline:
                    retried_status = expect(client.get(f'/api/v1/files/bindings/{run_ids[1]}/sandbox-audit',headers=owner_headers),200)
                    if retried_status['status'] in {'completed','failed','denied','partial'}:
                        break
                    time.sleep(1)
                assert retried_status['status'] == 'completed', retried_status
                assert retried_status['error_code'] is None, retried_status
                print('PASS | live API → Redis → Celery Worker → OpenSandbox → full persisted report')
                print('PASS | queued before Worker, cross-tenant denied, archived attachment denied on execution')
                print('PASS | changed bindings rejected, new attempt has new ID, old errors cleared on success')
        except Exception:
            logs.flush(); logs.seek(0)
            print('Isolated service log tail:')
            print(''.join(logs.readlines()[-35:]))
            raise
        finally:
            for process in reversed(processes):
                process.terminate()
                try: process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait(timeout=5)
            try:
                asyncio.run(cleanup(run_ids,file_ids))
            finally:
                subprocess.run(['docker','rm','-f',container],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
            print('Cleanup | temporary test rows, objects, processes and Redis container removed')

if __name__ == '__main__':
    main()
