"""Original transaction facts used by funding and refund identity proofs."""

ID_META_FIELDS = ("wise_activity_id", "wise_resource_id")


def txn_basis(txn):
    # Parser locations change on unrelated line insertions/copies. Source file,
    # source serial, FX facts and all original business metadata remain included.
    return {"date": str(txn.date), "payee": txn.payee, "narration": txn.narration,
            "flag": txn.flag, "tags": sorted(txn.tags or ()), "links": sorted(txn.links or ()),
            "meta": {k: v for k, v in (txn.meta or {}).items() if k not in ("filename", "lineno", *ID_META_FIELDS)},
            "postings": [{"account": p.account, "units": str(p.units),
                          "cost": str(p.cost), "price": str(p.price),
                          "meta": {k: v for k, v in (p.meta or {}).items()
                                   if k not in ("filename", "lineno")}}
                         for p in txn.postings]}
