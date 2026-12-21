"""Deterministic field-level three-way reconciliation of JSON records."""
import json
import re

MISSING = object()
KEY = re.compile(r"[A-Za-z0-9_.:-]{1,96}")

def canonical(value):
    # Canonical JSON comparison also distinguishes bool from numeric values.
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False)

def valid_record(value):
    if not isinstance(value,dict) or len(value)>512:
        raise ValueError("record must have at most 512 top-level fields")
    if any(not isinstance(k,str) or not KEY.fullmatch(k) for k in value):
        raise ValueError("invalid field name")
    def check(v,depth=0):
        if depth>16: raise ValueError("JSON is too deeply nested")
        if isinstance(v,dict):
            if any(not isinstance(k,str) for k in v): raise ValueError("JSON keys must be strings")
            for x in v.values(): check(x,depth+1)
        elif isinstance(v,list):
            for x in v: check(x,depth+1)
        elif v is not None and type(v) not in (str,bool,int,float):
            raise ValueError("unsupported JSON value")
    check(value)
    try: data=canonical(value)
    except (ValueError,TypeError,RecursionError): raise ValueError("invalid JSON record") from None
    if len(data)>65536: raise ValueError("record exceeds 64 KiB canonical JSON")
    return value

def equal(left,right):
    if left is MISSING or right is MISSING: return left is right
    return canonical(left)==canonical(right)

def apply_patch(base, changes, unset):
    valid_record(base); valid_record(changes)
    if not isinstance(unset,(list,tuple)) or any(not isinstance(k,str) or not KEY.fullmatch(k) for k in unset):
        raise ValueError("unset must be a list of field names")
    if len(unset)!=len(set(unset)) or set(changes)&set(unset):
        raise ValueError("duplicate/conflicting patch keys")
    result=dict(base); result.update(changes)
    for key in unset: result.pop(key,None)
    return valid_record(result)

def reconcile(base,head,incoming):
    """Return proposed merge and sorted conflicts. Do not persist conflicted proposals."""
    valid_record(base);valid_record(head);valid_record(incoming)
    merged=dict(head); conflicts=[]
    for key in sorted(set(base)|set(incoming)):
        old=base.get(key,MISSING); proposed=incoming.get(key,MISSING); latest=head.get(key,MISSING)
        if equal(old,proposed): continue
        if not equal(old,latest) and not equal(proposed,latest):
            conflicts.append(key);continue
        if proposed is MISSING: merged.pop(key,None)
        else: merged[key]=proposed
    return valid_record(merged),conflicts
