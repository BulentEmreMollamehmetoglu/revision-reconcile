"""Transactional SQLite revision ledger with idempotent sync and review."""
from contextlib import contextmanager
import json
import hashlib
import re
import sqlite3
from .merge import canonical,valid_record,apply_patch,reconcile,equal

class LedgerError(Exception): pass
class Forbidden(LedgerError): pass
class Conflict(LedgerError): pass
class NotFound(LedgerError): pass

ID=re.compile(r"[A-Za-z0-9_.:-]{1,128}")
ROLES={"owner","editor","reviewer","viewer"}
WRITE_ROLES={"owner","editor"}
REVIEW_ROLES={"owner","reviewer"}

def valid_id(value):
    if not isinstance(value,str) or not ID.fullmatch(value): raise ValueError("invalid ID")
    return value
def valid_version(value):
    if type(value) is not int or not 0<value<=2**63-1: raise ValueError("invalid version")
    return value
def valid_acl(acl):
    if not isinstance(acl,dict) or not acl or len(acl)>100: raise ValueError("invalid ACL")
    for actor,role in acl.items():
        valid_id(actor)
        if not isinstance(role,str) or role not in ROLES: raise ValueError("invalid role")
    if "owner" not in acl.values(): raise ValueError("ACL must retain an owner")
    return acl
def digest(payload):return hashlib.sha256(canonical(payload).encode()).hexdigest()
def from_json(row,key="body"):return json.loads(row[key])

SCHEMA="""
CREATE TABLE IF NOT EXISTS docs(
 id TEXT PRIMARY KEY, head INTEGER NOT NULL, acl_epoch INTEGER NOT NULL, acl TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS revisions(
 doc TEXT NOT NULL REFERENCES docs(id), revision INTEGER NOT NULL,
 parent INTEGER, base INTEGER, actor TEXT NOT NULL, operation TEXT NOT NULL, body TEXT NOT NULL,
 PRIMARY KEY(doc,revision));
CREATE TABLE IF NOT EXISTS receipts(
 doc TEXT NOT NULL REFERENCES docs(id), actor TEXT NOT NULL, operation TEXT NOT NULL,
 digest TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(doc,actor,operation));
CREATE TABLE IF NOT EXISTS reviews(
 doc TEXT NOT NULL REFERENCES docs(id), id TEXT NOT NULL, proposer TEXT NOT NULL,
 base INTEGER NOT NULL, observed_head INTEGER NOT NULL, incoming TEXT NOT NULL,
 merged TEXT NOT NULL, conflicts TEXT NOT NULL, status TEXT NOT NULL,
 PRIMARY KEY(doc,id));
CREATE TABLE IF NOT EXISTS events(
 seq INTEGER PRIMARY KEY, doc TEXT NOT NULL REFERENCES docs(id), actor TEXT NOT NULL,
 kind TEXT NOT NULL, revision INTEGER NOT NULL, review_id TEXT);
"""

class Ledger:
    def __init__(self,path):
        self.path=str(path)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def _connection(self):
        db=sqlite3.connect(self.path,isolation_level=None,timeout=5)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("PRAGMA synchronous=FULL")
        try: yield db
        finally: db.close()
    @contextmanager
    def _transaction(self,write=False):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction: db.execute("ROLLBACK")
                raise

    def _doc(self,db,doc,actor,allowed=ROLES):
        valid_id(doc);valid_id(actor)
        row=db.execute("SELECT * FROM docs WHERE id=?",(doc,)).fetchone()
        # Fail closed without distinguishing absent from inaccessible document.
        if row is None or from_json(row,"acl").get(actor) not in allowed:
            raise Forbidden("document unavailable or permission denied")
        return row

    def _revision(self,db,doc,version):
        row=db.execute("SELECT body FROM revisions WHERE doc=? AND revision=?",(doc,version)).fetchone()
        if row is None: raise NotFound("base revision unavailable")
        return from_json(row)

    def _receipt(self,db,doc,actor,op,expected):
        row=db.execute("SELECT digest,result FROM receipts WHERE doc=? AND actor=? AND operation=?",(doc,actor,op)).fetchone()
        if row is None:return None
        if row["digest"]!=expected: raise Conflict("operation ID already used with different input")
        return {**from_json(row,"result"),"replayed":True}

    def _save_receipt(self,db,doc,actor,op,fingerprint,result):
        db.execute("INSERT INTO receipts VALUES(?,?,?,?,?)",(doc,actor,op,fingerprint,canonical(result)))
        return {**result,"replayed":False}

    def _event(self,db,doc,actor,kind,revision,review_id=None):
        db.execute("INSERT INTO events(doc,actor,kind,revision,review_id) VALUES(?,?,?,?,?)",(doc,actor,kind,revision,review_id))

    def _append(self,db,doc,head,base,actor,operation,body):
        version=head+1
        db.execute("INSERT INTO revisions VALUES(?,?,?,?,?,?,?)",(doc,version,head,base,actor,operation,canonical(body)))
        # Additional explicit head compare-and-set protects the projection invariant.
        row=db.execute("UPDATE docs SET head=? WHERE id=? AND head=?",(version,doc,head))
        if row.rowcount!=1: raise Conflict("head moved during write")
        return version

    def create(self,doc,body,acl):
        """Trusted local provisioning only, not exposed as a client API."""
        valid_id(doc);valid_record(body);valid_acl(acl)
        with self._transaction(write=True) as db:
            if db.execute("SELECT 1 FROM docs WHERE id=?",(doc,)).fetchone():raise Conflict("document exists")
            owner=sorted(actor for actor,role in acl.items() if role=="owner")[0]
            db.execute("INSERT INTO docs VALUES(?,?,?,?)",(doc,1,1,canonical(acl)))
            db.execute("INSERT INTO revisions VALUES(?,?,?,?,?,?,?)",(doc,1,None,None,owner,"create",canonical(body)))
            self._event(db,doc,owner,"created",1)
            return {"document":doc,"revision":1}

    def show(self,doc,actor):
        with self._transaction() as db:
            row=self._doc(db,doc,actor)
            return {"document":doc,"revision":row["head"],"acl_epoch":row["acl_epoch"],"body":self._revision(db,doc,row["head"])}

    def revision(self,doc,actor,version):
        valid_version(version)
        with self._transaction() as db:
            self._doc(db,doc,actor)
            return {"document":doc,"revision":version,"body":self._revision(db,doc,version)}

    def history(self,doc,actor):
        with self._transaction() as db:
            self._doc(db,doc,actor)
            return [dict(row) for row in db.execute("SELECT revision,parent,base,actor,operation FROM revisions WHERE doc=? ORDER BY revision",(doc,))]

    def audit(self,doc,actor):
        with self._transaction() as db:
            self._doc(db,doc,actor,REVIEW_ROLES)
            return [dict(row) for row in db.execute("SELECT seq,actor,kind,revision,review_id FROM events WHERE doc=? ORDER BY seq",(doc,))]

    def reviews(self,doc,actor):
        with self._transaction() as db:
            self._doc(db,doc,actor,REVIEW_ROLES)
            return [{"id":r["id"],"proposer":r["proposer"],"base":r["base"],"observed_head":r["observed_head"],"status":r["status"],
                     "conflicts":from_json(r,"conflicts"),"incoming":from_json(r,"incoming"),"merge_candidate":from_json(r,"merged")}
                    for r in db.execute("SELECT * FROM reviews WHERE doc=? ORDER BY rowid",(doc,))]

    def sync(self,doc,actor,op,base,changes,unset=()):
        valid_id(op);valid_version(base);valid_record(changes)
        # Validate shape before hashing without relying on document content.
        apply_patch({},changes,unset)
        fingerprint=digest({"kind":"sync","base":base,"set":changes,"unset":sorted(unset)})
        with self._transaction(write=True) as db:
            row=self._doc(db,doc,actor,WRITE_ROLES)
            previous=self._receipt(db,doc,actor,op,fingerprint)
            if previous is not None:return previous
            head=row["head"]; original=self._revision(db,doc,base); latest=self._revision(db,doc,head)
            incoming=apply_patch(original,changes,unset)
            merged,conflicts=reconcile(original,latest,incoming)
            result={"document":doc,"revision":head}
            if conflicts:
                rid=digest({"doc":doc,"actor":actor,"op":op})[:32]
                db.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?,?,?,?)",(doc,rid,actor,base,head,canonical(incoming),canonical(merged),canonical(conflicts),"pending"))
                result.update(status="review_required",review_id=rid,conflicts=conflicts)
                self._event(db,doc,actor,"review_required",head,rid)
            elif equal(merged,latest):
                result["status"]="noop"
                self._event(db,doc,actor,"noop",head)
            else:
                version=self._append(db,doc,head,base,actor,op,merged)
                status="applied" if base==head else "merged"
                result.update(status=status,revision=version)
                self._event(db,doc,actor,status,version)
            return self._save_receipt(db,doc,actor,op,fingerprint,result)

    def review(self,doc,actor,op,review_id,decision,choices=None,expected_head=None):
        valid_id(op);valid_id(review_id);valid_version(expected_head)
        choices={} if choices is None else choices
        if decision not in ("approve","reject") or not isinstance(choices,dict) or any(v not in ("current","incoming") for v in choices.values()):
            raise ValueError("invalid review decision or choices")
        if decision=="reject" and choices:raise ValueError("reject does not take choices")
        fingerprint=digest({"kind":"review","id":review_id,"decision":decision,"expected":expected_head,"choices":choices})
        with self._transaction(write=True) as db:
            row=self._doc(db,doc,actor,REVIEW_ROLES)
            previous=self._receipt(db,doc,actor,op,fingerprint)
            if previous is not None:return previous
            r=db.execute("SELECT * FROM reviews WHERE doc=? AND id=?",(doc,review_id)).fetchone()
            if r is None:raise NotFound("review unavailable")
            if r["proposer"]==actor:raise Forbidden("reviewer must not be proposer")
            if r["status"]!="pending":raise Conflict("review already decided")
            if expected_head!=r["observed_head"]:raise Conflict("review pin mismatch")
            head=row["head"]
            if decision=="approve":
                if head!=expected_head:raise Conflict("stale review; resubmit against current revision")
                conflicts=from_json(r,"conflicts")
                if set(choices)!=set(conflicts):raise ValueError("resolve every conflicting field once")
                selected=from_json(r,"merged");incoming=from_json(r,"incoming")
                for key,choice in choices.items():
                    if choice=="incoming":
                        if key in incoming:selected[key]=incoming[key]
                        else:selected.pop(key,None)
                valid_record(selected)
                if not equal(selected,self._revision(db,doc,head)):
                    head=self._append(db,doc,head,r["base"],actor,op,selected)
                status="approved"
            else:status="rejected"
            db.execute("UPDATE reviews SET status=? WHERE doc=? AND id=?",(status,doc,review_id))
            self._event(db,doc,actor,status,head,review_id)
            return self._save_receipt(db,doc,actor,op,fingerprint,{"document":doc,"revision":head,"review_id":review_id,"status":status})

    def access(self,doc,actor,expected_epoch,acl):
        valid_version(expected_epoch);valid_acl(acl)
        with self._transaction(write=True) as db:
            row=self._doc(db,doc,actor,{"owner"})
            if row["acl_epoch"]!=expected_epoch:raise Conflict("stale ACL version")
            epoch=expected_epoch+1
            db.execute("UPDATE docs SET acl=?,acl_epoch=? WHERE id=?",(canonical(acl),epoch,doc))
            self._event(db,doc,actor,"acl_changed",row["head"])
            return {"document":doc,"acl_epoch":epoch}
