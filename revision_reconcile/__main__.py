"""CLI for Revision Reconcile; uses local demo identity only."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
from .ledger import Ledger,LedgerError
from .web import make_server,strict_object,invalid_constant
from .demo import seed,run_demo,benchmark

def load(path):return json.loads(path.read_text(encoding="utf-8"),object_pairs_hook=strict_object,parse_constant=invalid_constant)
def output(x):print(json.dumps(x,indent=2))
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",default="revisions.db")
    sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("demo");sub.add_parser("seed")
    bench=sub.add_parser("bench");bench.add_argument("--operations",type=int,default=64);bench.add_argument("--concurrency",type=int,default=8)
    for name in ("show","history","reviews","audit","sync","review","access","revision"):
        cmd=sub.add_parser(name);cmd.add_argument("actor");cmd.add_argument("document")
        if name in ("sync","review","access"):cmd.add_argument("payload",type=Path)
        if name=="revision":cmd.add_argument("version",type=int)
    serve=sub.add_parser("serve");serve.add_argument("--port",type=int,default=8766)
    args=p.parse_args()
    try:
        if args.cmd=="demo":output(asyncio.run(run_demo()));return 0
        if args.cmd=="bench":output(asyncio.run(benchmark(args.operations,args.concurrency)));return 0
        ledger=Ledger(args.db)
        if args.cmd=="seed":output(seed(ledger));return 0
        if args.cmd=="serve":
            server=make_server(ledger,args.port)
            print(f"Local demo: http://127.0.0.1:{server.server_port}",flush=True)
            try:server.serve_forever()
            except KeyboardInterrupt:pass
            finally:server.server_close()
            return 0
        if args.cmd in ("show","history","reviews","audit"):output(getattr(ledger,args.cmd)(args.document,args.actor))
        elif args.cmd=="revision":output(ledger.revision(args.document,args.actor,args.version))
        elif args.cmd=="access":
            x=load(args.payload);output(ledger.access(args.document,args.actor,x["expected_epoch"],x["acl"]))
        elif args.cmd=="sync":
            x=load(args.payload);output(ledger.sync(args.document,args.actor,x["op"],x["base"],x["set"],x.get("unset",[])))
        elif args.cmd=="review":
            x=load(args.payload);output(ledger.review(args.document,args.actor,x["op"],x["review_id"],x["decision"],x.get("choices"),x["expected_head"]))
        return 0
    except (LedgerError,ValueError,TypeError,KeyError,OSError) as e:
        print(f"error: {e}",file=sys.stderr);return 2
if __name__=="__main__":raise SystemExit(main())
