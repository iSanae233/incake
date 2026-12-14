"""Read durable asset records and the established estimate revision."""
import hashlib
import json
from pathlib import Path

import yaml

from core.domain.accounting_policy import make_id
from core.contracts.errors import CloseError
from core.adapters.root_lock import locked_workspace




def _path(root):
    return Path(root) / "config" / "durables.yaml"


def rev_of(root):
    p = _path(root)
    return hashlib.sha256(p.read_bytes() if p.exists() else b"").hexdigest()[:16]


def read_items(path):
    """Observe original durable rows without assigning legacy identities."""
    from core.read_context import fresh_optional_yaml
    return fresh_optional_yaml(Path(path), missing=[]) or []



def read_register_items(root):
    """Read observed durable records for this ledger's register view."""
    return read_items(_path(root))


def read_workbook_items(root):
    """Read the worksheet's existing durable records without allocating new IDs."""
    path = _path(root)
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or []) if path.is_file() else []


def load(root):
    """台账条目（只读视图）。缺 id 的老行合成 id，但**不回写**——
    id 在下一次写入操作（append_estimate / close_month 登记）时才落盘。"""
    items = read_items(_path(root))
    for it in items:
        if not it.get("id"):
            it["id"] = make_id(it.get("name", ""), str(it.get("date", "")),
                               it.get("cost", 0))
    return items


def estimates_digest(root, month):
    """该月生效的逐件折旧口径摘要（stale 归因用，内容比对不看 mtime）。

    输入 = 逐件顶层三字段 + from ≤ month 的 estimates——净零变更
    （加了又删）摘要不变，不误报「政策已变更」。
    """
    root = Path(root)
    view = []
    for it in load(root):
        # A later acquisition cannot alter depreciation estimates of an earlier edition.
        if it.get("date") and str(it["date"])[:7] > str(month):
            continue
        view.append({
            "id": it["id"],
            "life_months": it.get("life_months"),
            "residual_rate": it.get("residual_rate"),
            "method": it.get("method"),
            "estimates": [
                {k: e.get(k) for k in
                 ("from", "life_months", "residual_rate", "method")}
                for e in sorted((it.get("estimates") or []),
                                key=lambda e: str(e.get("from", "")))
                if str(e.get("from", "")) <= str(month)
            ],
        })
    return hashlib.sha256(
        json.dumps(view, sort_keys=True, ensure_ascii=False,
                   default=str).encode("utf-8")).hexdigest()[:16]


def _purchase_owner(item):
    if item.get("source_month") and item.get("source_item"):
        return item["source_month"], tuple(item.get("source_members") or (item["source_item"],))
    return None


def register(root, new_items, *, writer=None):
    """Append purchases by source ownership and retain legacy standalone registration."""
    root = Path(root)
    p = _path(root)
    header = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.startswith("#"):
                header.append(line)
            else:
                break
    items = load(root)
    have = {(d.get("name"), str(d.get("date"))) for d in items}
    by_id = {d["id"]: d for d in items}
    by_owner = {owner: d["id"] for d in items if (owner := _purchase_owner(d)) is not None}
    added = 0
    for d in new_items:
        legacy_id = make_id(d["name"], d["date"], d["cost"])
        identity = d.get("id", legacy_id)
        owner = _purchase_owner(d)
        if owner is not None:
            existing = by_id.get(identity)
            if ((existing is not None and _purchase_owner(existing) != owner)
                    or by_owner.get(owner, identity) != identity):
                raise CloseError("固定资产编号或购置来源与已有登记冲突，请先核对台账。")
            if existing is not None:
                continue
            by_owner[owner] = identity
        elif identity in by_id or (identity == legacy_id and (d["name"], str(d["date"])) in have):
            continue
        items.append({"id": identity, **d})
        by_id[identity] = d
        added += 1
    if added:
        body = yaml.safe_dump(items, allow_unicode=True, sort_keys=False)
        text = ("\n".join(header) + "\n" if header else "") + body
        if writer is None:
            p.write_text(text, encoding="utf-8", newline="\n")
        else:
            writer.replace(p, text.encode("utf-8"))
    return added


class FileEstimateEdits:
    """Replace the durable register while the caller owns the root write lock."""
    locked = staticmethod(locked_workspace)
    revision = staticmethod(rev_of)

    def replace(self, root, items):
        path = _path(root)
        header = []
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.startswith("#"):
                    header.append(line)
                else:
                    break
        body = yaml.safe_dump(items, allow_unicode=True, sort_keys=False)
        path.write_text(("\n".join(header) + "\n" if header else "") + body,
                        encoding="utf-8", newline="\n")
