"""Contain native Chroma initialization/GIL stalls in a bounded child process.

No network listener, SQL fallback, automatic write retry or database migration.
"""
import atexit
import multiprocessing
import threading
import time


class ChromaUnavailable(RuntimeError):
    pass


def _worker(pipe,path):
    try:
        import chromadb
        client=chromadb.PersistentClient(path=path)
        collections={}
        pipe.send(('ok',None))
        while True:
            message=pipe.recv()
            if message is None:break
            target,name,args,kwargs=message
            try:
                if target is None:
                    if name=='get_or_create_collection':
                        collection=client.get_or_create_collection(*args,**kwargs)
                        collections[collection.name]=collection
                        result=dict(name=collection.name)
                    elif name=='delete_collection':
                        result=client.delete_collection(*args,**kwargs)
                        collections.pop(kwargs.get('name',args[0] if args else None),None)
                    elif name=='list_collections':result=[dict(name=c.name) for c in client.list_collections(*args,**kwargs)]
                    else:raise ValueError('Unsupported client operation')
                else:
                    if name not in {'count','get','query','upsert','add','update','delete','modify'}:
                        raise ValueError('Unsupported collection operation')
                    if target not in collections:collections[target]=client.get_collection(target)
                    result=getattr(collections[target],name)(*args,**kwargs)
                pipe.send(('ok',result))
            except Exception as exc:pipe.send(('error',(type(exc).__name__,str(exc))))
    except (EOFError,BrokenPipeError):pass
    except BaseException as exc:
        try:pipe.send(('error',(type(exc).__name__,str(exc))))
        except (OSError,EOFError):pass
    finally:pipe.close()


class CollectionProxy:
    def __init__(self,client,name):self.client=client;self.name=name
    def count(self,*a,**kw):return self.client.call(self.name,'count',a,kw)
    def get(self,*a,**kw):return self.client.call(self.name,'get',a,kw)
    def query(self,*a,**kw):return self.client.call(self.name,'query',a,kw)
    def upsert(self,*a,**kw):return self.client.call(self.name,'upsert',a,kw)
    def add(self,*a,**kw):return self.client.call(self.name,'add',a,kw)
    def update(self,*a,**kw):return self.client.call(self.name,'update',a,kw)
    def delete(self,*a,**kw):return self.client.call(self.name,'delete',a,kw)
    def modify(self,*a,**kw):return self.client.call(self.name,'modify',a,kw)


class IsolatedChromaClient:
    def __init__(self,path,*,startup_timeout=180,operation_timeout=600,queue_timeout=30,worker_target=_worker):
        self.path=path;self.startup_timeout=startup_timeout;self.operation_timeout=operation_timeout
        self.queue_timeout=queue_timeout;self.worker_target=worker_target
        self.lock=threading.Lock();self.process=None;self.pipe=None;self.retry_after=0
        atexit.register(self.close)
    def _stop(self):
        if self.process is not None:
            if self.process.is_alive():self.process.terminate()
            self.process.join(timeout=1)
            if self.process.is_alive():self.process.kill();self.process.join(timeout=1)
        if self.pipe is not None:self.pipe.close()
        self.process=None;self.pipe=None
    def close(self):
        if self.lock.acquire(timeout=.1):
            try:self._stop()
            finally:self.lock.release()
    def _receive(self,timeout,phase):
        if not self.pipe.poll(timeout):
            self._stop();self.retry_after=time.monotonic()+15
            raise ChromaUnavailable(f'Knowledge-base {phase} timed out; chat remains available. No operation is automatically retried; a timed-out write may have committed and requires verification.')
        state,result=self.pipe.recv()
        if state!='ok':raise ChromaUnavailable('Knowledge-base operation failed: '+result[0]+': '+result[1])
        return result
    def _start(self):
        if self.process is not None and self.process.is_alive():return
        if time.monotonic()<self.retry_after:raise ChromaUnavailable('Knowledge base is recovering; retry shortly')
        self._stop();ctx=multiprocessing.get_context('spawn')
        self.pipe,child=ctx.Pipe()
        self.process=ctx.Process(target=self.worker_target,args=(child,self.path),daemon=True,name='ChromaIsolatedWorker')
        self.process.start();child.close()
        try:self._receive(self.startup_timeout,'initialization')
        except BaseException:
            self._stop();self.retry_after=time.monotonic()+15;raise
    def call(self,target,name,args,kwargs):
        if not self.lock.acquire(timeout=self.queue_timeout):raise ChromaUnavailable('Knowledge base is busy; retry shortly')
        try:
            self._start();self.pipe.send((target,name,args,kwargs))
            return self._receive(self.operation_timeout,'operation')
        except (EOFError,OSError) as exc:
            self._stop();self.retry_after=time.monotonic()+15
            raise ChromaUnavailable('Knowledge-base worker disconnected; operation not retried') from exc
        finally:self.lock.release()
    def get_or_create_collection(self,*args,**kwargs):
        result=self.call(None,'get_or_create_collection',args,kwargs)
        return CollectionProxy(self,result['name'])
    def delete_collection(self,*args,**kwargs):return self.call(None,'delete_collection',args,kwargs)
    def list_collections(self,*args,**kwargs):
        return [CollectionProxy(self,c['name']) for c in self.call(None,'list_collections',args,kwargs)]
