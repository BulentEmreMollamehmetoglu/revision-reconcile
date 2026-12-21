import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
class CliTests(unittest.TestCase):
    def test_cli_seed_sync_review_and_acl_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"cli.db"
            def run(*args,fail=False):
                p=subprocess.run([sys.executable,"-m","revision_reconcile","--db",str(db),*args],capture_output=True,text=True)
                if fail:
                    self.assertEqual(p.returncode,2,p.stderr);return p.stderr
                self.assertEqual(p.returncode,0,p.stderr);return json.loads(p.stdout)
            self.assertEqual(run("seed")["revision"],1)
            first=run("sync","alex","policy","examples/edit-a.json")
            self.assertEqual(first["status"],"applied")
            self.assertEqual(run("revision","viewer","policy","1")["body"]["window"],14)
            self.assertTrue(run("sync","alex","policy","examples/edit-a.json")["replayed"])
            self.assertEqual(run("sync","dev","policy","examples/edit-b.json")["status"],"merged")
            staged=run("sync","dev","policy","examples/edit-conflict.json")
            self.assertEqual(staged["status"],"review_required")
            review=Path(tmp)/"review.json"
            review.write_text(json.dumps({"op":"approve","review_id":staged["review_id"],"decision":"approve","expected_head":3,"choices":{"window":"incoming"}}))
            self.assertEqual(run("review","reviewer","policy",str(review))["revision"],4)
            self.assertEqual(run("show","viewer","policy")["body"]["window"],60)
            self.assertEqual(run("access","sam","policy","examples/revoke-dev.json")["acl_epoch"],2)
            self.assertIn("permission denied",run("sync","dev","policy","examples/edit-b.json",fail=True))
    def test_cli_benchmark_checks_invariants(self):
        p=subprocess.run([sys.executable,"-m","revision_reconcile","bench","--operations","20","--concurrency","4"],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stderr)
        d=json.loads(p.stdout)
        self.assertEqual(d["lost_fields"],0)
        self.assertEqual(d["duplicate_new_commits"],1)
        self.assertEqual(d["duplicate_replays"],15)
        self.assertEqual(d["final_revision_after_reopen"],22)
