"""Synthetic reproducible scenario and concurrency benchmark."""
import asyncio
import tempfile
import time
import math
from pathlib import Path
from collections import Counter
from .ledger import Ledger,Forbidden
from .async_service import AsyncLedger

ACL={"sam":"owner","alex":"editor","dev":"editor","reviewer":"reviewer","viewer":"viewer"}
BODY={"window":14,"channel":"email","flag":True}
def seed(ledger):
    return ledger.create("policy",BODY,ACL)

async def run_demo():
    with tempfile.TemporaryDirectory() as tmp:
        ledger=Ledger(Path(tmp)/"demo.db");seed(ledger); service=AsyncLedger(ledger)
        a=await service.sync("policy","alex","a",1,{"window":30})
        b=await service.sync("policy","dev","b",1,{"channel":"chat"})
        c=await service.sync("policy","dev","c",1,{"window":60,"flag":False})
        pre=await service.show("policy","viewer")
        reviewed=await service.review("policy","reviewer","approve",c["review_id"],"approve",{"window":"incoming"},expected_head=3)
        retry=await service.review("policy","reviewer","approve",c["review_id"],"approve",{"window":"incoming"},expected_head=3)
        final=await service.show("policy","viewer")
        ledger.access("policy","sam",1,{k:v for k,v in ACL.items() if k!="dev"})
        denied=False
        try: await service.sync("policy","dev","b",1,{"channel":"chat"})
        except Forbidden: denied=True
        assert a["status"]=="applied" and b["status"]=="merged"
        assert c["status"]=="review_required" and pre["body"]["flag"] is True
        assert final["body"]=={"window":60,"channel":"chat","flag":False}
        assert retry["replayed"] and denied
        return {"first":a,"disjoint":b,"conflict":c,"before_review":pre,"approved":reviewed,
                "approval_retry":retry,"final":final,"revoked_replay_denied":denied,
                "history":ledger.history("policy","viewer"),"audit":ledger.audit("policy","reviewer")}

def percentile(values,p):
    data=sorted(values);return data[max(0,math.ceil(p*len(data))-1)]

async def benchmark(operations=64,concurrency=8):
    if not 2<=operations<=256 or not 1<=concurrency<=32:raise ValueError("operations: 2..256, concurrency: 1..32")
    with tempfile.TemporaryDirectory() as tmp:
        ledger=Ledger(Path(tmp)/"bench.db");seed(ledger);service=AsyncLedger(ledger,concurrency)
        timings=[]
        async def change(i):
            t=time.perf_counter()
            result=await service.sync("policy","alex",f"entry-{i}",1,{f"entry_{i}":i})
            timings.append((time.perf_counter()-t)*1000)
            return result
        start=time.perf_counter()
        results=await asyncio.gather(*(change(i) for i in range(operations)))
        elapsed=time.perf_counter()-start
        status=Counter(r["status"] for r in results)
        final=ledger.show("policy","viewer")
        lost=sum(final["body"].get(f"entry_{i}")!=i for i in range(operations))
        dup=await asyncio.gather(*(service.sync("policy","dev","same-receipt",1,{"duplicate_probe":"ok"}) for _ in range(16)))
        new=sum(not r["replayed"] for r in dup)
        synced=Ledger(ledger.path)
        reopened=synced.show("policy","viewer")
        assert lost==0 and sum(status.values())==operations
        assert status["applied"]==1 and status["merged"]==operations-1
        assert new==1 and reopened["revision"]==operations+2
        return {"operations":operations,"concurrency_limit":concurrency,"elapsed_ms":round(elapsed*1000,2),
                "operations_per_second":round(operations/elapsed,1),"p50_ms":round(percentile(timings,.5),2),
                "p95_ms":round(percentile(timings,.95),2),"max_ms":round(max(timings),2),
                "status_counts":dict(status),"lost_fields":lost,"duplicate_submissions":len(dup),
                "duplicate_new_commits":new,"duplicate_replays":len(dup)-new,
                "final_revision_after_reopen":reopened["revision"]}
