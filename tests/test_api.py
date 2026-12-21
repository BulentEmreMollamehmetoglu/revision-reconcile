import concurrent.futures
import tempfile
import threading
import unittest
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from revision_reconcile.ledger import Ledger
from revision_reconcile.web import make_server

class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.ledger=Ledger(Path(self.temp.name)/'api.db')
        self.ledger.create('policy',{'window':14,'channel':'email'},{'owner':'owner','alice':'editor','bob':'editor','reviewer':'reviewer','view':'viewer'})
        self.server=make_server(self.ledger,0)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}'
    def tearDown(self):
        self.server.shutdown();self.thread.join();self.server.server_close();self.temp.cleanup()
    def req(self,actor,path,body=None):
        data=json.dumps(body).encode() if body is not None else None
        req=Request(self.url+path,data=data,headers={'X-Demo-Actor':actor,'Content-Type':'application/json'})
        with urlopen(req,timeout=10) as r:
            self.assertEqual(r.headers['Cache-Control'],'no-store')
            return json.load(r)
    def test_real_http_sync_conflict_review_and_access(self):
        path='/v1/documents/policy'
        self.assertEqual(self.req('view',path)['body']['window'],14)
        self.req('alice',path+'/sync',{'op':'1','base':1,'set':{'window':30}})
        p=self.req('bob',path+'/sync',{'op':'2','base':1,'set':{'window':60}})
        self.assertEqual(p['status'],'review_required')
        result=self.req('reviewer',path+'/review',{'op':'3','review_id':p['review_id'],'decision':'approve','choices':{'window':'incoming'},'expected_head':2})
        self.assertEqual(result['revision'],3)
        self.assertEqual(self.req('view',path)['body']['window'],60)
        self.assertEqual(len(self.req('view',path+'/history')),3)
        with self.assertRaises(HTTPError) as err:self.req('stranger',path)
        self.assertEqual(err.exception.code,403)
        with self.assertRaises(HTTPError) as err:self.req('view',path+'/reviews')
        self.assertEqual(err.exception.code,403)
    def test_actual_parallel_http_sync_has_no_lost_updates(self):
        path='/v1/documents/policy'
        def change(i):return self.req('alice',path+'/sync',{'op':f'p-{i}','base':1,'set':{f'field_{i}':i}})
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool: out=list(pool.map(change,range(12)))
        self.assertEqual(sum(r['status']=='applied' for r in out),1)
        body=self.req('view',path)['body']
        self.assertTrue(all(body[f'field_{i}']==i for i in range(12)))
        self.assertEqual(len(self.req('view',path+'/history')),13)
    def test_duplicate_json_keys_and_conflicting_operation_rejected(self):
        path='/v1/documents/policy/sync'
        raw=Request(self.url+path,data=b'{"op":"x","base":1,"set":{"window":30,"window":40}}',headers={'X-Demo-Actor':'alice','Content-Type':'application/json'})
        with self.assertRaises(HTTPError) as err:urlopen(raw)
        self.assertEqual(err.exception.code,400)
        self.req('alice',path,{'op':'x','base':1,'set':{'window':30}})
        with self.assertRaises(HTTPError) as err:self.req('alice',path,{'op':'x','base':1,'set':{'window':40}})
        self.assertEqual(err.exception.code,409)
    def test_revision_reads_and_revocation_via_owner_api(self):
        path='/v1/documents/policy'
        self.req('alice',path+'/sync',{'op':'1','base':1,'set':{'window':30}})
        self.assertEqual(self.req('view',path+'/revisions/1')['body']['window'],14)
        self.req('owner',path+'/access',{'expected_epoch':1,'acl':{'owner':'owner','bob':'editor','reviewer':'reviewer','view':'viewer'}})
        with self.assertRaises(HTTPError) as err:self.req('alice',path+'/sync',{'op':'1','base':1,'set':{'window':30}})
        self.assertEqual(err.exception.code,403)
        with self.assertRaises(HTTPError) as err:self.req('alice',path+'/revisions/1')
        self.assertEqual(err.exception.code,403)
    def test_workbench_html(self):
        with urlopen(self.url+'/') as r:self.assertIn(b'Revision Reconcile',r.read())

if __name__=='__main__':unittest.main()
