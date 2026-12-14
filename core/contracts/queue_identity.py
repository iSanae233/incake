"""Frozen legacy queue identities and deterministic collision ordering."""
import hashlib
import re


SUFFIX_RE = re.compile(r"#(\d+)$")


PAYEE_RAW_META = "payee_raw"


def txn_id(e):
    ""













    units = ""
    for p in e.postings:
        if p.units is not None:
            units = str(p.units)
            break
    payee = (e.meta or {}).get(PAYEE_RAW_META, e.payee)
    raw = f"{e.date}|{units}|{payee or ''}|{e.narration or ''}"
    meta=e.meta or {}
    if meta.get('source_instance_version')==2 and re.fullmatch(r'acct-[0-9]{4,}',str(meta.get('source_account_id') or '')):
        raw+='|wallet:'+meta['source_account_id']
    return f"{e.date:%m%d}-{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:6]}"


def txn_ids(txns):
    ""























    seen, out = {}, []
    for e in txns:
        retained=(e.meta or {}).get('source_entry_id')
        if retained:
            base=base_id(retained);match=SUFFIX_RE.search(retained)
            seen[base]=max(seen.get(base,0),int(match.group(1)) if match else 1)
            out.append(retained)
            continue
        base = txn_id(e)
        n = seen[base] = seen.get(base, 0) + 1
        out.append(base if n == 1 else f"{base}#{n}")
    return out


def order_collisions(pairs):
    ""















    from collections import defaultdict

    groups = defaultdict(list)
    for i, (_src, e) in enumerate(pairs):
        groups[txn_id(e)].append(i)
    out = list(pairs)
    for pos in groups.values():
        if len(pos) < 2 or len({pairs[i][0] for i in pos}) < 2:
            continue
        members = sorted((pairs[i] for i in pos),
                         key=lambda p: (p[0] or "",
                                        (p[1].meta or {}).get("lineno") or 0))
        for i, m in zip(pos, members):
            out[i] = m
    return out


def base_id(item_id):
    ""
    return SUFFIX_RE.sub("", str(item_id or ""))
