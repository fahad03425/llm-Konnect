import ctypes
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.ingestion.chroma_process import IsolatedChromaClient,ChromaUnavailable
from app.ingestion.chroma_metadata import collection_stats,metadata_connection
from app.core.config import Settings,BACKEND_ROOT


def native_stall(pipe,path):
    # PyDLL deliberately retains the worker interpreter lock during native sleep.
    pipe.send(('entered',None))
    if sys.platform=='win32':ctypes.PyDLL('kernel32.dll').Sleep(30000)
    else:ctypes.PyDLL(None).sleep(30)


def write_then_stall(pipe,path):
    pipe.send(('ok',None))
    pipe.recv()
    with open(Path(path)/'attempts.txt','a') as f:f.write('one attempt\n')
    if sys.platform=='win32':ctypes.PyDLL('kernel32.dll').Sleep(30000)
    else:ctypes.PyDLL(None).sleep(30)


def blocked_start(pipe,path):
    # No successful startup handshake; this simulates native initialization stuck.
    if sys.platform=='win32':ctypes.PyDLL('kernel32.dll').Sleep(30000)
    else:ctypes.PyDLL(None).sleep(30)


class ContainmentTests(unittest.TestCase):
    def setUp(self):
        root=Path(__file__).resolve().parents[1]/'.test-tmp/chroma-containment';root.mkdir(parents=True,exist_ok=True)
        self.tmp=tempfile.TemporaryDirectory(dir=root);self.path=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def database(self):
        c=sqlite3.connect(self.path/'chroma.sqlite3')
        c.executescript('CREATE TABLE collections(id TEXT PRIMARY KEY,name TEXT);CREATE TABLE segments(id TEXT PRIMARY KEY,collection TEXT);CREATE TABLE embeddings(id INTEGER PRIMARY KEY,segment_id TEXT);INSERT INTO collections VALUES("c","active"),("s","stage");INSERT INTO segments VALUES("one","c"),("two","s");INSERT INTO embeddings VALUES(1,"one"),(2,"one"),(3,"two");')
        c.close()
    def test_stats_are_read_only_collection_scoped_and_do_not_start_chroma(self):
        self.database();before=(self.path/'chroma.sqlite3').read_bytes()
        self.assertEqual(collection_stats(self.path,'active')['total_chunks'],2)
        self.assertEqual((self.path/'chroma.sqlite3').read_bytes(),before)
        with metadata_connection(self.path) as c:
            with self.assertRaises(sqlite3.OperationalError):c.execute('DELETE FROM embeddings')
    def test_locked_database_fails_promptly_not_fake_zero(self):
        self.database();locked=sqlite3.connect(self.path/'chroma.sqlite3');locked.execute('BEGIN EXCLUSIVE')
        try:
            start=time.monotonic()
            with self.assertRaises(ChromaUnavailable):collection_stats(self.path,'active')
            self.assertLess(time.monotonic()-start,2)
        finally:locked.rollback();locked.close()
    def test_query_budget_interrupts_runaway_sql(self):
        self.database()
        with self.assertRaises(ChromaUnavailable):
            with metadata_connection(self.path,seconds=.01) as c:
                c.execute('WITH RECURSIVE seq(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM seq WHERE x<100000000) SELECT SUM(x) FROM seq').fetchone()
    def test_dashboard_candidate_query_excludes_staging_collection(self):
        self.database();c=sqlite3.connect(self.path/'chroma.sqlite3')
        c.executescript('ALTER TABLE embeddings ADD COLUMN embedding_id TEXT;UPDATE embeddings SET embedding_id="chunk-"||id;CREATE TABLE embedding_metadata(id INTEGER,key TEXT,string_value TEXT,int_value INTEGER,float_value REAL,bool_value INTEGER);INSERT INTO embedding_metadata VALUES(1,"file_id","chosen",NULL,NULL,NULL),(3,"file_id","chosen",NULL,NULL,NULL);')
        c.close()
        from app.api.analytics import _fetch_metadatas_from_sqlite
        rows=_fetch_metadatas_from_sqlite(str(self.path),'file_id',['chosen'],collection_name='active')
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['chunk_id'],'chunk-1')
    def test_relative_chroma_paths_are_independent_of_launch_directory(self):
        settings=Settings(chroma_dir='custom-vectors',_env_file=None)
        self.assertEqual(Path(settings.chroma_dir),(BACKEND_ROOT/'custom-vectors').resolve())
    def test_native_gil_stall_cannot_freeze_parent(self):
        client=IsolatedChromaClient(str(self.path),startup_timeout=.8,worker_target=blocked_start)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(client.get_or_create_collection,'active')
                # Parent Python remains schedulable while native worker holds its own GIL.
                count=sum(range(10000));self.assertEqual(count,49995000)
                with self.assertRaises(ChromaUnavailable):future.result(timeout=5)
            self.assertIsNone(client.process)
        finally:client.close()
    def test_timed_out_write_is_never_retried(self):
        client=IsolatedChromaClient(str(self.path),operation_timeout=.3,worker_target=write_then_stall)
        try:
            with self.assertRaises(ChromaUnavailable):client.call('active','upsert',(),{})
            self.assertEqual((self.path/'attempts.txt').read_text().splitlines(),['one attempt'])
            with self.assertRaises(ChromaUnavailable):client.call('active','upsert',(),{})
            self.assertEqual((self.path/'attempts.txt').read_text().splitlines(),['one attempt'])
        finally:client.close()
    def test_concurrent_cold_start_reuses_worker_and_collection(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            client = IsolatedChromaClient(str(self.path))
            try:
                def write(index):
                    collection = client.get_or_create_collection("concurrent_start")
                    collection.upsert(ids=[str(index)], embeddings=[[1., 0.]], documents=[str(index)])
                    return client.process.pid

                pids = list(pool.map(write, range(3)))
                self.assertEqual(len(set(pids)), 1)
                records = client.get_or_create_collection("concurrent_start").get(include=["documents"])
                self.assertEqual(set(records["ids"]), {"0", "1", "2"})
            finally:
                client.close()

    def test_stats_and_records_survive_worker_restart(self):
        name = "persistence_check"
        metadata = {"source_file": "fixture.pdf", "source_page": 2}
        client = IsolatedChromaClient(str(self.path), operation_timeout=10)
        try:
            collection = client.get_or_create_collection(name)
            collection.upsert(ids=["stable-id"], embeddings=[[1., 0., 0.]],
                              metadatas=[metadata], documents=["Stable content"])
            self.assertEqual(collection.count(), 1)
            self.assertEqual(collection_stats(self.path, name)["total_chunks"], 1)
        finally:
            client.close()
        reopened = IsolatedChromaClient(str(self.path), operation_timeout=10)
        try:
            collection = reopened.get_or_create_collection(name)
            result = collection.get(ids=["stable-id"], include=["documents", "metadatas"])
            self.assertEqual(result["ids"], ["stable-id"])
            self.assertEqual(result["documents"], ["Stable content"])
            self.assertEqual(result["metadatas"], [metadata])
            self.assertEqual(collection.count(), collection_stats(self.path, name)["total_chunks"])
        finally:
            reopened.close()

    def test_real_chroma_collection_roundtrip_in_child(self):
        client=IsolatedChromaClient(str(self.path),operation_timeout=10)
        try:
            collection=client.get_or_create_collection('containment_test')
            collection.upsert(ids=['a','b'],embeddings=[[1.,0.,0.],[0.,1.,0.]],metadatas=[{'source':'one'},{'source':'two'}],documents=['A','B'])
            self.assertEqual(collection.count(),2)
            self.assertEqual(collection.get(ids=['a'],include=['metadatas'])['metadatas'],[{'source':'one'}])
            self.assertEqual(collection.query(query_embeddings=[[1.,0.,0.]],n_results=1)['ids'],[['a']])
            collection.delete(ids=['a']);self.assertEqual(collection.count(),1)
            client.delete_collection('containment_test')
        finally:client.close()


if __name__=='__main__':unittest.main()
