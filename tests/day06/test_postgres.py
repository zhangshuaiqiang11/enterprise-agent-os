"""Optional, disposable local cluster only. Does not use the application DATABASE_URL."""
import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4


@unittest.skipUnless(os.getenv("DAY06_DISPOSABLE_PG")=="YES", "disposable PG fixture only")
class DatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.connect = lambda: psycopg.connect(host="127.0.0.1",port=15488,dbname="postgres",
            user="fixture",password=os.environ["DAY06_FIXTURE_PASSWORD"],connect_timeout=3)
        self.name = "fixture_"+uuid4().hex
        self.db = self.connect()
        self.addCleanup(self.db.close)

    def test_rls(self):
        db,role = self.db,self.name
        db.execute(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS")
        db.execute(f"CREATE TABLE {role}(tenant text, actor text, cents int)")
        db.execute(f"INSERT INTO {role} VALUES ('sz','a',120000),('sz','a',120000),('sz','b',130000),('sh','a',900000)")
        db.execute(f"ALTER TABLE {role} ENABLE ROW LEVEL SECURITY")
        db.execute(f"""CREATE POLICY own ON {role} FOR SELECT TO {role} USING
                     (tenant=current_setting('fixture.tenant',true) AND actor=current_setting('fixture.actor',true))""")
        db.execute(f"GRANT SELECT ON {role} TO {role}")
        db.execute(f"SET LOCAL ROLE {role}")
        self.assertEqual(db.execute(f"SELECT count(*) FROM {role}").fetchone(),(0,))
        db.execute("SET LOCAL fixture.tenant='sz'")
        db.execute("SET LOCAL fixture.actor='a'")
        self.assertEqual(db.execute(f"SELECT count(*), sum(cents), max(cents) FROM {role}").fetchone(),(2,240000,120000))
        with self.assertRaisesRegex(Exception,"permission denied") as denied:
            db.execute(f"UPDATE {role} SET cents=0")
        self.assertEqual(denied.exception.sqlstate, "42501")

    def test_readonly(self):
        self.db.execute("SET TRANSACTION READ ONLY")
        with self.assertRaises(Exception) as denied:
            self.db.execute(f"CREATE TABLE {self.name}(id int)")
        self.assertEqual(denied.exception.sqlstate,"25006")

    def test_claim(self):
        n=self.name
        self.db.execute(f"CREATE TABLE {n}(id int primary key, epoch int, state text)")
        self.db.execute(f"INSERT INTO {n} VALUES (1,0,'ready')")
        self.db.commit()
        def clean():
            self.db.rollback()
            self.db.execute(f"DROP TABLE {n}")
            self.db.commit()
        self.addCleanup(clean)
        lock=threading.Barrier(2,timeout=5)
        def acquire(_):
            with self.connect() as db:
                db.execute("SET LOCAL lock_timeout='3s'")
                lock.wait()
                return db.execute(f"""UPDATE {n} SET epoch=epoch+1,state='running'
                    WHERE id=1 AND state='ready' RETURNING epoch""").fetchall()
        with ThreadPoolExecutor(2) as pool:
            outcomes=list(pool.map(acquire,range(2)))
        self.assertCountEqual(outcomes, [[(1,)],[]])
        self.db.execute(f"UPDATE {n} SET epoch=2 WHERE id=1")
        for token, expected in [(1,0),(2,1),(2,0)]:
            rows=self.db.execute(f"UPDATE {n} SET state='done' WHERE id=1 AND state='running' AND epoch=%s",(token,))
            self.assertEqual(rows.rowcount,expected)

    def test_scoped_studio_query(self):
        import asyncio,sys
        from types import SimpleNamespace
        from unittest.mock import patch
        from sqlalchemy import Column,String,JSON
        from sqlalchemy.orm import declarative_base
        from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
        from sqlalchemy.engine import URL
        from apps.admin_api.routers.day06_evidence import scoped_doc
        model=type("StudioRun",(declarative_base(),),{
            "__tablename__":self.name,"id":Column(String,primary_key=True),
            "tenant":Column(String),"owner":Column(String),"doc":Column(JSON)})
        async def verify():
            url=URL.create("postgresql+psycopg",username="fixture",password=os.environ["DAY06_FIXTURE_PASSWORD"],
                           host="127.0.0.1",port=15488,database="postgres")
            engine=create_async_engine(url)
            try:
                async with engine.begin() as conn:
                    await conn.run_sync(model.metadata.create_all)
                    await conn.execute(model.__table__.insert().values(id="r",tenant="sz",owner="a",doc={"events":[]}))
                replacements={"packages.database.models":SimpleNamespace(StudioRun=model),
                    "packages.database.session":SimpleNamespace(SessionLocal=async_sessionmaker(engine))}
                with patch.dict(sys.modules,replacements):
                    self.assertEqual(await scoped_doc("sz","a","r"),{"events":[]})
                    self.assertIsNone(await scoped_doc("sh","a","r"))
                    self.assertIsNone(await scoped_doc("sz","b","r"))
            finally:
                async with engine.begin() as conn:
                    await conn.run_sync(model.metadata.drop_all)
                await engine.dispose()
        asyncio.run(verify())

    def test_project_sql_execution(self):
        """Run actual generated SQL with frozen independent expected results."""
        from packages.data_sources.query_plan import parse, compile_query
        from types import SimpleNamespace
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import URL
        url=URL.create("postgresql+psycopg",username="fixture",password=os.environ["DAY06_FIXTURE_PASSWORD"],
                       host="127.0.0.1",port=15488,database="postgres")
        engine=create_engine(url)
        try:
            with engine.connect() as db:
                # No existing IAM schema is touched; all test DDL rolls back.
                assert db.scalar(text("select to_regnamespace('iam')")) is None
                db.execute(text("CREATE SCHEMA iam"))
                db.execute(text("CREATE TABLE iam.quotes(id text, tenant_id text, status text, title text, price_cents int)"))
                db.execute(text("CREATE TABLE iam.quote_grants(quote_id text, user_id text, action text)"))
                db.execute(text("INSERT INTO iam.quotes VALUES ('1','sz','published','A',120000),('2','sz','published','B',120000),('3','sz','published','C',800000),('4','sh','published','D',900000),('5','sz','draft','E',1000000)"))
                db.execute(text("INSERT INTO iam.quote_grants VALUES ('1','a','quote:read'),('2','a','quote:read'),('3','b','quote:read'),('4','a','quote:read'),('5','a','quote:read')"))
                catalog=[{"name":"quotes","columns":[{"name":k} for k in ("id","tenant_id","status","title","price_cents")]}]
                user=SimpleNamespace(permissions=("agent:invoke","quote:read"),tenant_id="sz",user_id="a")
                for question,expected in [("报价数量",2),("报价总金额",2400),
                                          ("报价平均金额",1200),("超过1300元的报价数量",0)]:
                    query=compile_query(parse(question),catalog,user)
                    self.assertEqual(db.scalar(text(query.sql),query.params),expected)
                db.rollback()
        finally:
            engine.dispose()

    def test_project_file_list_acl(self):
        """Actual FileService list query against disposable PostgreSQL."""
        import asyncio
        from types import SimpleNamespace as NS
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
        from sqlalchemy.engine import URL
        from packages.services.file_service import FileService, FileServiceError
        async def verify():
            url=URL.create("postgresql+psycopg",username="fixture",password=os.environ["DAY06_FIXTURE_PASSWORD"],
                           host="127.0.0.1",port=15488,database="postgres")
            engine=create_async_engine(url)
            try:
                async with engine.connect() as conn:
                    assert await conn.scalar(text("select to_regnamespace('iam')")) is None
                    await conn.execute(text("CREATE SCHEMA iam"))
                    await conn.execute(text("""CREATE TABLE iam.asset_files(
                      id text primary key, tenant_id text, project_id text, owner_id text, filename text,
                      media_kind text, mime_type text, status text, current_version int, created_at timestamptz, updated_at timestamptz)"""))
                    await conn.execute(text("""CREATE TABLE iam.asset_file_grants(
                      file_id text, user_id text, action text, granted_by text, created_at timestamptz)"""))
                    await conn.execute(text("""CREATE TABLE iam.asset_file_versions(
                      id text, file_id text, tenant_id text, version int, bucket text, object_key text, etag text,
                      size_bytes int, sha256 text, mime_type text, metadata_json json, uploaded_by text, created_at timestamptz)"""))
                    for ident,tenant,owner,status in [
                        ("own","sz","a","draft"),("shared","sz","b","published"),("draft","sz","b","draft"),
                        ("archived","sz","b","archived"),("private","sz","b","published"),("foreign","sh","b","published")]:
                        await conn.execute(text("""INSERT INTO iam.asset_files VALUES
                          (:i,:t,'p',:o,:i,'text','text/plain',:status,1,now(),now())"""),
                          {"i":ident,"t":tenant,"o":owner,"status":status})
                    for ident in ("shared","draft","archived","foreign"):
                        await conn.execute(text("INSERT INTO iam.asset_file_grants VALUES (:i,'a','file:read','b',now())"),{"i":ident})
                    async with AsyncSession(bind=conn) as session:
                        svc=FileService(session,None)
                        user=NS(tenant_id="sz",user_id="a",roles=(),permissions=("agent:invoke","file:read"))
                        self.assertEqual({f.id for f,_ in await svc.list_files(user)},{"own","shared"})
                        with self.assertRaises(FileServiceError):
                            await svc.list_files(NS(**{**vars(user),"permissions":("file:read",)}))
                    await conn.rollback()
            finally:
                await engine.dispose()
        asyncio.run(verify())
