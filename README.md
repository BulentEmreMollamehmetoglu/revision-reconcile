# Revision Reconcile

**Concurrent document synchronization with immutable versions, automatic reconciliation and an explicit conflict-review gate.**

A backend portfolio project for exploring the consistency layer of an enterprise knowledge system. Two editors can start from the same old version; independent changes reconcile automatically, while overlapping edits stop at a reviewer decision. Replaying an operation is safe, and current document permissions are checked before any cached result can be returned.

Python 3.10+ · SQLite WAL · bounded asyncio concurrency · JSON/HTTP · no external dependencies

## Quick start

From this repository root:

```sh
python -m unittest discover -s tests -v
python -m revision_reconcile demo
python -m revision_reconcile bench --operations 64 --concurrency 8
python -m revision_reconcile --db demo.db seed
python -m revision_reconcile --db demo.db serve
```

Open [http://127.0.0.1:8766](http://127.0.0.1:8766). The local workbench lets you submit changes with a base revision, inspect immutable history, stage a conflict and approve it as a separate reviewer.

**The actor selector and `X-Demo-Actor` header simulate identity. They are not authentication.** The service binds to loopback and uses fictional data; do not expose it to a real network or enter private records.

## Design

```text
  Editor operation {actor, doc, op, base, set, unset}
                       │
           asyncio bounded service pool
                       │
         SQLite BEGIN IMMEDIATE transaction
                       │
        current ACL ── receipt fingerprint
         (fail closed)    └─ exact replay
                       │
       immutable base ─── current head
                       │
             three-way field diff
                       │
       ┌───────────────┼────────────────┐
   disjoint         converged        conflict
   append rev       no new rev       stage full proposal
       │                 │                │
       └─ head + audit + receipt ─── human decision
                                         │
                              current ACL + pinned head
                                         │
                             approve/reject (atomic)
```

The persistence model consists of five tables:

| Table | Responsibility |
|---|---|
| `docs` | Current revision pointer and ACL epoch |
| `revisions` | Immutable snapshots, parent/base pointers and operation provenance |
| `receipts` | Digested request and result, keyed by document/actor/operation |
| `reviews` | Staged conflicting proposal, observed head, candidate merge and resolution state |
| `events` | Ordered application audit trail for writes, review and ACL transitions |

Each accepted mutation stores the revision (if needed), updates the head, writes the audit event and saves the receipt in one SQLite transaction. The explicit head compare-and-set protects the projection invariant. A new connection is opened per operation; SQLite serializes writers via `BEGIN IMMEDIATE`, WAL provides concurrent read snapshots, and `synchronous=FULL` is enabled. The async service limits concurrent worker submissions with a semaphore and uses `asyncio.to_thread` to isolate blocking SQLite operations. The HTTP adapter uses a threaded local server and the same transactional service.

### Merge rule

Three-way comparison uses **immutable base**, **current head** and the **incoming state**. Each top-level JSON field is atomic (nested objects and arrays are values, not recursively merged).

| Base | Current | Incoming | Result |
|---|---|---|---|
| window=14 | window=30 | different field changed | automatic merge |
| window=14 | window=30 | window=30 | converged; no revision |
| window=14 | window=30 | window=60 | human review |
| field=1 | field=null | field deleted | conflict; absent is not null |

If any field conflicts, the whole proposal is staged; disjoint fields in that proposal do not leak into the current document before approval. A reviewer chooses current/incoming for each conflicting field, and approval is pinned to the observed head. If another edit advanced the head, the review remains pending and approval fails instead of overwriting it. A reviewer may reject a stale proposal or the editor may resubmit against the latest version.

## Reproduce a stale edit and a conflict

Use the fresh `demo.db` seeded above (or another new database):

```sh
python -m revision_reconcile --db demo.db sync alex policy examples/edit-a.json
python -m revision_reconcile --db demo.db sync dev policy examples/edit-b.json
python -m revision_reconcile --db demo.db sync dev policy examples/edit-conflict.json
python -m revision_reconcile --db demo.db show viewer policy
python -m revision_reconcile --db demo.db reviews reviewer policy
```

Expected: applied v2, merged v3, then `review_required` at v3. Before review, the window is 30 days, channel is chat and flag remains true. The conflict record contains its review ID and observed head; use the browser's review form or create a JSON decision file from that response:

```json
{"op":"approve-1","review_id":"COPY_ID_FROM_RESPONSE","decision":"approve","expected_head":3,"choices":{"window":"incoming"}}
```

```sh
python -m revision_reconcile --db demo.db review reviewer policy decision.json
python -m revision_reconcile --db demo.db revision viewer policy 1
python -m revision_reconcile --db demo.db show viewer policy
python -m revision_reconcile --db demo.db audit reviewer policy
```

After approval, v4 contains the 60-day window and false flag. The historical v1 still contains the original 14-day window. The output of `demo` includes the entire deterministic scenario and audit trail in a disposable database.

### Retry and permission failure

Sending identical `(document, actor, op)` input again returns the original receipt marked `replayed:true`; it does not create a new revision. A reused key with altered input is rejected. Current roles are checked before receipt lookup. Revoke editor access and attempt an old retry:

```sh
python -m revision_reconcile --db demo.db access sam policy examples/revoke-dev.json
python -m revision_reconcile --db demo.db sync dev policy examples/edit-b.json
```

The retry is forbidden because `dev` no longer has a current role. The original receipt remains stored but is not returned to that actor.

### HTTP interface

All requests except the local HTML workbench and health require `X-Demo-Actor`. Example for a seeded fresh database:

```sh
curl -H 'X-Demo-Actor: viewer' http://127.0.0.1:8766/v1/documents/policy
curl -H 'X-Demo-Actor: alex' -H 'Content-Type: application/json' \
  --data-binary @examples/edit-a.json http://127.0.0.1:8766/v1/documents/policy/sync
```

| Method | Path suffix after `/v1/documents/{id}` | Access |
|---|---|---|
| GET | (no suffix) | current authorized principal |
| GET | `/history`, `/revisions/{n}` | current authorized principal |
| GET | `/reviews`, `/audit` | reviewer/owner |
| POST | `/sync` | editor/owner |
| POST | `/review` | reviewer/owner other than proposal author |
| POST | `/access` | owner, with expected ACL epoch |

JSON responses do not cache. Unknown/unauthorized documents return the same generic denial. Invalid inputs and ambiguous duplicate JSON keys fail with 400; authorization 403; unavailable versions/reviews 404; conflicting operation IDs or stale review pins 409; temporary SQLite availability failure 503. A staged conflict is an accepted sync result (200 with `review_required`).

## Verification

The test suite exercises real CLI subprocesses, real concurrent HTTP requests, parallel asyncio writers, authorization before receipt lookup, immutable history, reviewer separation and conflict pinning. A failure injected after revision insertion rolls back both the head and receipt; a subprocess that exits immediately after a committed write is reopened and safely retried. These tests do not prove power-loss or distributed crash durability.

See [test output](docs/test-results.txt), [deterministic scenario](docs/demo.json) and [benchmark trials](docs/benchmark.json).

Benchmark explanation: submit 64 disjoint updates against the same base version with an asyncio capacity of eight. End-to-end latency includes queueing, lock acquisition and commit. Run a separate burst of 16 identical requests and reopen the database. Correctness checks require zero lost fields, 63 merged edits after the first, one new duplicate-burst commit, 15 replay responses, and final revision 66. The machine and SQLite workload are local; latency and throughput are illustrative, not production service-level guarantees.

| Trial | Ops/s | P50 ms | P95 ms | Lost fields | Duplicate commits / replays | Final revision |
|---|---:|---:|---:|---:|---|---:|
| 1 | 439.7 | 82.15 | 125.5 | 0 | 1 / 15 | 66 |
| 2 | 551.7 | 56.75 | 100.14 | 0 | 1 / 15 | 66 |
| 3 | 586.0 | 61.86 | 95.87 | 0 | 1 / 15 | 66 |

## Limitations and next steps

- Single SQLite file and serialized writers. No distributed consensus, multi-host consistency, external source connector, remote queue, load balancer or throughput claim.
- Current ACL authorizes the document's history as a whole; real enterprise policy may need per-revision or per-field permissions. Already delivered information cannot be recalled. Simulated actors are user-supplied strings with no IdP, authentication or tenant isolation.
- Review proposals are retained, and reviewer authorization is current; revoking a submitter does not automatically reject previously accepted pending proposals. A real policy may invalidate these automatically.
- All snapshots, receipts, conflict candidates and audit events grow over time; no retention, compaction, cryptographic audit immutability, encryption or erasure policy.
- Edits merge top-level fields; nested paths, ordered arrays, collaboration on text, vector retrieval and semantic search are outside this prototype. Exact equality is canonical JSON equality, including distinct number/boolean/missing/null representations.
- Cancellation cannot forcibly stop a dispatched SQLite operation; a retry must use the same operation ID. The semaphore bounds in-flight work in one async service. The local HTTP server is deliberately not hardened or rate-limited.

This is an original AI-assisted portfolio prototype using synthetic data, not a production deployment or a claim of commercial experience.
