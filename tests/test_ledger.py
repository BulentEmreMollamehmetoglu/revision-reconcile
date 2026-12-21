import tempfile
import unittest
import asyncio
import subprocess
import sys
from pathlib import Path
from revision_reconcile.ledger import Ledger,Forbidden,Conflict,NotFound
from revision_reconcile.async_service import AsyncLedger

ACL={'sam':'owner','alex':'editor','dev':'editor','reviewer':'reviewer','viewer':'viewer'}
class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/'ledger.db'
        self.ledger=Ledger(self.path)
        self.ledger.create('policy',{'window':14,'channel':'email','flag':True},ACL)
    def tearDown(self): self.temp.cleanup()
    def test_stale_disjoint_edit_reconciles(self):
        self.assertEqual(self.ledger.sync('policy','alex','r1',1,{'window':30})['status'],'applied')
        second=self.ledger.sync('policy','dev','r2',1,{'channel':'chat'})
        self.assertEqual(second['status'],'merged')
        self.assertEqual(self.ledger.show('policy','viewer')['body'],{'window':30,'channel':'chat','flag':True})
        self.assertEqual(self.ledger.show('policy','viewer')['revision'],3)
    def test_retry_receipt_and_mismatch(self):
        first=self.ledger.sync('policy','alex','r1',1,{'window':30})
        self.assertFalse(first['replayed'])
        repeated=self.ledger.sync('policy','alex','r1',1,{'window':30})
        self.assertEqual(repeated['revision'],first['revision'])
        self.assertTrue(repeated['replayed'])
        self.assertEqual(len(self.ledger.history('policy','viewer')),2)
        with self.assertRaises(Conflict): self.ledger.sync('policy','alex','r1',1,{'window':60})
    def test_conflict_stages_whole_patch_and_approves(self):
        self.ledger.sync('policy','alex','r1',1,{'window':30})
        result=self.ledger.sync('policy','dev','r2',1,{'window':60,'channel':'phone'})
        self.assertEqual(result['status'],'review_required')
        self.assertEqual(result['conflicts'],['window'])
        self.assertEqual(self.ledger.show('policy','viewer')['body']['channel'],'email')
        approval=self.ledger.review('policy','reviewer','approve-1',result['review_id'],'approve',{'window':'incoming'},expected_head=2)
        self.assertEqual(approval['status'],'approved')
        self.assertEqual(self.ledger.show('policy','viewer')['body'],{'window':60,'channel':'phone','flag':True})
        replay=self.ledger.review('policy','reviewer','approve-1',result['review_id'],'approve',{'window':'incoming'},expected_head=2)
        self.assertTrue(replay['replayed'])
        self.assertEqual(len(self.ledger.history('policy','viewer')),3)
    def test_stale_review_rejected_without_partial_write(self):
        self.ledger.sync('policy','alex','r1',1,{'window':30})
        r=self.ledger.sync('policy','dev','r2',1,{'window':60})
        self.ledger.sync('policy','alex','r3',2,{'flag':False})
        with self.assertRaises(Conflict): self.ledger.review('policy','reviewer','approve',r['review_id'],'approve',{'window':'incoming'},expected_head=2)
        self.assertEqual(self.ledger.show('policy','viewer')['body']['window'],30)
    def test_review_rejection_no_revision(self):
        self.ledger.sync('policy','alex','r1',1,{'window':30})
        r=self.ledger.sync('policy','dev','r2',1,{'window':60})
        out=self.ledger.review('policy','reviewer','reject',r['review_id'],'reject',{},expected_head=2)
        self.assertEqual(out['status'],'rejected')
        self.assertEqual(len(self.ledger.history('policy','viewer')),2)
    def test_noop_after_convergence_does_not_create_revision(self):
        self.ledger.sync('policy','alex','r1',1,{'window':30})
        result=self.ledger.sync('policy','dev','r2',1,{'window':30})
        self.assertEqual(result['status'],'noop')
        self.assertEqual(len(self.ledger.history('policy','viewer')),2)
    def test_role_checks_and_scope(self):
        with self.assertRaises(Forbidden): self.ledger.show('policy','stranger')
        with self.assertRaises(Forbidden): self.ledger.sync('policy','viewer','r1',1,{'window':30})
        with self.assertRaises(Forbidden): self.ledger.history('policy','stranger')
        with self.assertRaises(Forbidden): self.ledger.reviews('policy','viewer')
        with self.assertRaises(Forbidden): self.ledger.access('policy','alex',1,ACL)
    def test_current_acl_rechecked_before_replay(self):
        self.ledger.sync('policy','alex','r1',1,{'window':30})
        renewed={k:v for k,v in ACL.items() if k!='alex'}
        self.ledger.access('policy','sam',1,renewed)
        with self.assertRaises(Forbidden): self.ledger.sync('policy','alex','r1',1,{'window':30})
        with self.assertRaises(Forbidden): self.ledger.show('policy','alex')
        with self.assertRaises(Conflict): self.ledger.access('policy','sam',1,ACL)
    def test_optimistic_wrong_base_is_rejected(self):
        with self.assertRaises(NotFound): self.ledger.sync('policy','alex','r1',99,{'window':30})
    def test_unset_grants_no_partial_write(self):
        self.ledger.sync('policy','alex','r1',1,{},['flag'])
        self.assertNotIn('flag',self.ledger.show('policy','viewer')['body'])
        r=self.ledger.sync('policy','dev','r2',1,{'flag':False,'channel':'chat'})
        self.assertEqual(r['status'],'review_required')
        self.assertEqual(self.ledger.show('policy','viewer')['body']['channel'],'email')
    def test_committed_retry_survives_reopen(self):
        first=self.ledger.sync('policy','alex','r1',1,{'window':30})
        second=Ledger(self.path).sync('policy','alex','r1',1,{'window':30})
        self.assertEqual(first['revision'],second['revision'])
        self.assertTrue(second['replayed'])
    def test_committed_retry_survives_process_exit(self):
        code="from revision_reconcile.ledger import Ledger; import os,sys; Ledger(sys.argv[1]).sync('policy','alex','crash-retry',1,{'window':42}); os._exit(0)"
        process=subprocess.run([sys.executable,'-c',code,str(self.path)])
        self.assertEqual(process.returncode,0)
        result=Ledger(self.path).sync('policy','alex','crash-retry',1,{'window':42})
        self.assertTrue(result['replayed'])
        self.assertEqual(result['revision'],2)
    def test_concurrent_disjoint_writers_and_duplicate_receipts(self):
        async def exercise():
            service=AsyncLedger(self.ledger,limit=6)
            results=await asyncio.gather(*(service.sync('policy','alex',f'job-{i}',1,{f'field_{i}':i}) for i in range(18)))
            duplicates=await asyncio.gather(*(service.sync('policy','dev','same-key',1,{'shared':'yes'}) for _ in range(12)))
            return results,duplicates
        results,duplicates=asyncio.run(exercise())
        self.assertEqual(sum(x['status']=='applied' for x in results),1)
        self.assertEqual(sum(x['status']=='merged' for x in results),17)
        self.assertEqual(sum(not x['replayed'] for x in duplicates),1)
        self.assertEqual(len(self.ledger.history('policy','viewer')),20)
        body=self.ledger.show('policy','viewer')['body']
        self.assertTrue(all(body[f'field_{i}']==i for i in range(18)))

    def test_revision_lookup_is_immutable_and_acl_checked(self):
        self.ledger.sync('policy','alex','r1',1,{'window':30})
        self.assertEqual(self.ledger.revision('policy','viewer',1)['body']['window'],14)
        self.assertEqual(self.ledger.revision('policy','viewer',2)['body']['window'],30)
        self.ledger.access('policy','sam',1,{k:v for k,v in ACL.items() if k!='viewer'})
        with self.assertRaises(Forbidden):self.ledger.revision('policy','viewer',1)
    def test_failed_transaction_does_not_advance_head_or_store_receipt(self):
        from unittest.mock import patch
        with patch.object(self.ledger,'_event',side_effect=RuntimeError('injected failure')):
            with self.assertRaises(RuntimeError):self.ledger.sync('policy','alex','atomic',1,{'window':30})
        self.assertEqual(self.ledger.show('policy','viewer')['revision'],1)
        self.assertEqual(len(self.ledger.history('policy','viewer')),1)
        retry=self.ledger.sync('policy','alex','atomic',1,{'window':30})
        self.assertFalse(retry['replayed'])
        self.assertEqual(retry['revision'],2)
    def test_owner_cannot_review_own_conflicting_submission(self):
        self.ledger.sync('policy','alex','r1',1,{'window':30})
        r=self.ledger.sync('policy','sam','r2',1,{'window':60})
        with self.assertRaises(Forbidden):self.ledger.review('policy','sam','self-review',r['review_id'],'approve',{'window':'incoming'},expected_head=2)
