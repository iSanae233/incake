""



from core.application.saved_review import recorded_items
from core.contracts import queue_identity
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re

import yaml


from core.adapters.wise_original_records import load, observed_fingerprint
from core.contracts.source_formats import WISE_ORIGINAL_CURRENCY_PATH as RELATIVE_PATH
REPORT_ENV = "LEDGER_WISE_ORIGINAL_REPORT"
from core.domain.source_transaction import ID_META_FIELDS


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))



def _economic(row):
    return {k:v for k,v in row.items() if k not in ("id", "observed_in_month", "fetched_at")}


def input_dependencies(root,month):
    doc=load(root,month)
    rows={kind:sorted((_economic(r) for r in doc[kind]),key=_json) for kind in ("records","activities","coverage")}
    if not any(rows.values()):
        return {}
    return {RELATIVE_PATH:hashlib.sha256(_json(rows).encode("utf-8")).hexdigest()}


def observed_input_dependencies(root, month):
    """Observe the pool without requiring a valid Wise record for unrelated review."""
    fingerprint = observed_fingerprint(root)
    return {RELATIVE_PATH: fingerprint} if fingerprint is not None else {}


def _number(value):
    try:
        number = Decimal(str(value))
        return format(number.normalize(), "f") if number.is_finite() else None
    except (ValueError, TypeError, InvalidOperation):
        return None


def _id(value):
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value) else None


def _fingerprint(row):
    return hashlib.sha256(_json(_economic(row)).encode("utf-8")).hexdigest()


def source_activity(activity,account,observed_in_month,primary,secondary,clean):
    """Only explicit API economic fields; never token, URL or fetch time."""
    activity_id=_id(activity.get("id"))
    resource=activity.get("resource") or {}
    resource_id=_id(resource.get("id")) if isinstance(resource,dict) else _id(resource)
    if not activity_id or not resource_id:
        return None
    try:
        raw=activity["createdOn"]
        timestamp=datetime.fromisoformat(raw.replace("Z","+00:00"))
        if timestamp.tzinfo is None:
            return None
        timestamp=timestamp.astimezone(timezone.utc)
    except (KeyError,TypeError,ValueError):
        return None
    chosen=secondary or primary
    if not chosen or not primary:
        return None
    positive=bool(primary[2] or secondary and secondary[2])
    signed=chosen[0].copy_abs() if positive else -chosen[0].copy_abs()
    clock=timestamp.time().isoformat().rstrip("0").rstrip(".") if timestamp.microsecond else timestamp.strftime("%H:%M:%S")
    money=lambda value: {"amount":_number(value[0].copy_abs()),"currency":value[1]} if value else None
    row={"provider":"wise","account":account,"activity_id":activity_id,"resource_id":resource_id,
         "type":str(activity.get("type") or ""),"created_at":timestamp.isoformat().replace("+00:00","Z"),
         "payee":clean(activity.get("title")),"narration":clean(activity.get("description")),
         "primary":money(primary),"secondary":money(secondary),
         "cash":{"date":timestamp.date().isoformat(),"time":clock,"payee":clean(activity.get("title")),
                 "amount":_number(signed),"currency":chosen[1]},"observed_in_month":observed_in_month}
    row["id"]=_fingerprint(row)
    return row


def inventory(root,account,month,*,current_txns=None,refund_files):
    ""
    from core.contracts import archive_paths
    from core.domain.refund_reference import _leg, _posted_ref
    result={}
    pinned=set()
    for m in refund_files.known_months(root):
        if m>month:
            continue
        source=Path(root)
        if refund_files.closed(root,m):
            archive=refund_files.latest_archive(root,m)
            if archive is None:
                continue
            source=archive_paths.inputs_root(root,m,archive)
        posted=refund_files.posted(source,m)
        for txn in posted.values():
            ref=_posted_ref(txn)
            if ref:
                pinned.add((ref.get("month"),ref.get("entry_id")))
        for item in recorded_items(root,m):
            ref=((item.get("decision") or {}).get("refund") or {}).get("original")
            if isinstance(ref,dict):
                pinned.add((ref.get("month"),ref.get("entry_id")))
        for tid,txn in posted.items():
            leg=_leg(txn)
            if (leg is not None and leg.account==account and leg.units.number<0
                    and (txn.meta or {}).get("payment_method")=="Wise"
                    and len(txn.postings)==2 and all(p.cost is None and p.price is None for p in txn.postings)):
                result[(m,tid)]=txn
    # The pending extraction is not published yet. Use its exact merged batch
    # IDs, while keeping already posted identities authoritative like candidates.
    if current_txns is not None and not refund_files.closed(root,month):
        for tid,txn in zip(queue_identity.txn_ids(current_txns),current_txns):
            leg=_leg(txn)
            if (str(txn.date)[:7]==month and leg is not None and leg.account==account
                    and leg.units.number<0 and (txn.meta or {}).get("payment_method")=="Wise"
                    and len(txn.postings)==2 and all(p.cost is None and p.price is None for p in txn.postings)):
                result.setdefault((month,tid),txn)
    return result,pinned


def _cash_matches(txn,activity):
    from core.matching_facts import cash_leg
    leg=cash_leg(txn)
    meta=txn.meta or {}
    cash=activity.get("cash") or {}
    clock=str(meta.get("time") or "")
    if not re.fullmatch(r"\d{2}:\d{2}:\d{2}(?:\.\d+)?",clock):
        return False
    actual=str(cash.get("time") or "")
    if clock!=actual and not (len(clock)==8 and actual.startswith(clock+".")):
        return False
    if (leg is None or activity.get("provider")!="wise" or activity.get("account")!=leg.account
            or cash.get("date")!=str(txn.date) or cash.get("payee")!=(txn.payee or "")
            or cash.get("currency")!=leg.units.currency or _number(cash.get("amount"))!=_number(leg.units.number)):
        return False
    return all(not meta.get(key) or str(meta[key])==activity.get(field)
               for key,field in (("wise_activity_id","activity_id"),("wise_resource_id","resource_id")))


def history_months(root,account,month,currencies,*,refund_files):
    originals,pinned=inventory(root,account,month,refund_files=refund_files)
    supplemented={(r["original"]["month"],r["original"]["entry_id"]) for r in load(root,month)["records"]
                  if r.get("account")==account}
    return sorted({m for (m,tid),txn in originals.items() if m<month
        and ((m,tid) in supplemented or ((m,tid) not in pinned
             and any(ccy!=txn.postings[0].units.currency for ccy in currencies)))
        and not any(key in (txn.meta or {}) for key in ("fx_amount","fx_ccy"))})


def coverage(account,period,observed_in_month,activities):
    row={"provider":"wise","account":account,"month":period,"complete":True,
         "economic_ids":sorted({a["id"] for a in activities
             if a.get("account")==account and a.get("cash",{}).get("date","")[:7]==period}),
         "observed_in_month":observed_in_month}
    row["id"]=_fingerprint(row)
    return row


def _active_activities(doc,month):
    periods=defaultdict(list)
    for row in doc["coverage"]:
        if row.get("observed_in_month","9999-99")<=month and row.get("complete") is True:
            periods[(row.get("provider"),row.get("account"),row.get("month"))].append(row)
    result=[]
    for key,versions in periods.items():
        latest=max(r["observed_in_month"] for r in versions)
        current={r["id"]:r for r in versions if r["observed_in_month"]==latest}
        if len(current)!=1:
            continue
        ids=set(next(iter(current.values())).get("economic_ids") or [])
        result.extend(r for r in doc["activities"] if r.get("id") in ids
            and r.get("observed_in_month","9999-99")<=month
            and (r.get("provider"),r.get("account"),r.get("cash",{}).get("date","")[:7])==key)
    return result


def candidate_snapshot(root,month):
    """Fail closed for affected originals, without leaking paths or API details."""
    try:
        doc=load(root,month)
        for kind in ("records","activities","coverage"):
            for row in doc[kind]:
                if (row.get("id")!=_fingerprint(row) or row.get("provider")!="wise"
                        or not isinstance(row.get("account"),str)
                        or not re.fullmatch(r"\d{4}-\d{2}",str(row.get("observed_in_month") or ""))):
                    raise ValueError("invalid source")
                if kind!="coverage" and not isinstance(row.get("cash"),dict):
                    raise ValueError("invalid cash")
                if kind=="records" and (not isinstance(row.get("original"),dict)
                                         or not isinstance(row.get("original_money"),dict)):
                    raise ValueError("invalid original")
        return doc,_active_activities(doc,month),None
    except (OSError,ValueError,TypeError,KeyError,yaml.YAMLError):
        return None,[],"Wise 原币旁证无法读取或核验，请核对来源后重新识别；原关联保留，不能按零占用处理"


def prepare(root,month,activities,covered=(),*,current_txns=None,refund_files):
    """Merge observations; add only missing currency facts with unique identity."""
    doc=load(root)
    by_id={row["id"]:row for row in doc["activities"] if row.get("id")}
    for row in activities:
        if (not isinstance(row,dict) or row.get("provider")!="wise" or row.get("id")!=_fingerprint(row)
                or row.get("observed_in_month")!=month):
            continue
        old=by_id.get(row["id"])
        by_id[row["id"]]=old if old and old.get("observed_in_month",month)<=month else row
    doc["activities"]=sorted(by_id.values(),key=lambda r:r["id"])
    for row in covered:
        if (row.get("provider")!="wise" or row.get("complete") is not True
                or row.get("observed_in_month")!=month or row.get("id")!=_fingerprint(row)):
            continue
        key=(row["account"],row["month"])
        versions=[r for r in doc["coverage"] if (r.get("account"),r.get("month"))==key
                  and r.get("observed_in_month","9999-99")<=month]
        latest=max(versions,key=lambda r:r["observed_in_month"]) if versions else None
        if latest is not None and _economic(latest)==_economic(row):
            continue
        doc["coverage"]=[r for r in doc["coverage"] if not ((r.get("account"),r.get("month"))==key
                        and r.get("observed_in_month")==month)]
        doc["coverage"].append(row)
    doc["coverage"].sort(key=lambda r:(r["account"],r["month"],r["observed_in_month"],r["id"]))
    visible=_active_activities(doc,month)
    currencies=defaultdict(set)
    for row in visible:
        cash=row["cash"]
        if Decimal(cash["amount"])>0 and cash["date"][:7]==month:
            currencies[row["account"]].add(cash["currency"])
    for record in doc["records"]:
        if record.get("observed_in_month","9999-99")<=month:
            currencies[record["account"]].add(record["original_money"]["currency"])
    for account,needed in currencies.items():
        originals,pinned=inventory(root,account,month,current_txns=current_txns,refund_files=refund_files)
        supplemented={(r["original"]["month"],r["original"]["entry_id"]) for r in doc["records"]
                      if r.get("account")==account and r.get("observed_in_month","9999-99")<=month}
        eligible={identity:txn for identity,txn in originals.items() if (identity not in pinned or identity in supplemented)
            and any(ccy!=txn.postings[0].units.currency for ccy in needed)
            and not any(k in (txn.meta or {}) for k in ("fx_amount","fx_ccy"))}
        edges={identity:[a for a in visible if a.get("type")=="CARD_PAYMENT" and _cash_matches(txn,a)]
               for identity,txn in eligible.items()}
        reverse=defaultdict(set)
        for identity,rows in edges.items():
            for a in rows:
                reverse[(a.get("account"),a.get("activity_id"),a.get("resource_id"))].add(identity)
        for identity,rows in edges.items():
            if len(rows)!=1:
                continue
            activity=rows[0]
            key=(activity["account"],activity["activity_id"],activity["resource_id"])
            money=activity.get("primary") or {}
            if len(reverse[key])!=1 or money.get("currency") not in needed or money.get("currency")==activity["cash"]["currency"]:
                continue
            record={"provider":"wise","account":account,"original":{"month":identity[0],"entry_id":identity[1]},
                    "cash":activity["cash"],"original_money":money,"activity_id":activity["activity_id"],
                    "resource_id":activity["resource_id"],"observed_in_month":month}
            record["id"]=_fingerprint(record)
            versions=[r for r in doc["records"] if r.get("original")==record["original"]
                      and r.get("account")==account and r.get("observed_in_month","9999-99")<=month]
            latest=max(versions,key=lambda r:r["observed_in_month"]) if versions else None
            if latest is not None and _economic(latest)==_economic(record):
                continue
            doc["records"]=[r for r in doc["records"] if not (r.get("original")==record["original"]
                            and r.get("account")==account and r.get("observed_in_month")==month)]
            doc["records"].append(record)
    doc["records"].sort(key=lambda r:(r["id"],r["observed_in_month"]))
    return doc


def supplemental(root,month,original,txn,currency,*,doc=None,active=None):
    if (txn.meta or {}).get("payment_method")!="Wise" or any(k in (txn.meta or {}) for k in ("fx_amount","fx_ccy")):
        return None
    doc=load(root,month) if doc is None else doc
    matches=[r for r in doc["records"] if r.get("original")==original
             and (r.get("original_money") or {}).get("currency")==currency and _cash_matches(txn,r)]
    if not matches:
        return None
    latest=max(r["observed_in_month"] for r in matches)
    current=[r for r in matches if r["observed_in_month"]==latest]
    if len(current)!=1:
        return None
    record=current[0]
    active=[a for a in (_active_activities(doc,month) if active is None else active)
            if (a.get("account"),a.get("activity_id"),a.get("resource_id"))==
               (record["account"],record["activity_id"],record["resource_id"])]
    if (len(active)!=1 or active[0].get("primary")!=record["original_money"]
            or active[0].get("cash")!=record["cash"]):
        return None
    return record
