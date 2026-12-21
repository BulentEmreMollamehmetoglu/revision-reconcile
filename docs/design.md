# Revision Reconcile design

Goal: demonstrate reliable concurrent document sync using immutable revisions, transactional receipts, ACL checks, field-level three-way reconciliation and human conflict review.

- merge.py: validate scalar/JSON objects, distinguish absent vs null, calculate edited fields from incoming patch and merge against latest head. Conflicting keys stage whole proposal; no partial writes.
- ledger.py: SQLite WAL, one connection per operation, BEGIN IMMEDIATE transaction with revision/head/receipt/review/audit changes; all writes serialized; reads use a consistent snapshot. ACL evaluated before receipt lookup. Review approval pinned to observed head; stale approval rejected.
- async_service.py: bounded concurrent execution via asyncio.to_thread, transaction remains sync within each dedicated thread. Demo and benchmark real concurrent work, duplicates and recovery.
- web.py: local HTTP JSON surface and small workbench. Demo actors simulated; no network deployment or actual authentication.
- tests: exercise merge, deletion/null, retries and mismatch, review, stale pin, permissions, concurrency, restart and API. Public release uses synthetic examples only.
