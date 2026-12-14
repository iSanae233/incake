"""Reuse a completed single-image OCR observation with its original input and engine."""
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal
from functools import cached_property
from hashlib import sha256
import json
from pathlib import Path
import sys

from core.contracts.errors import CorrectionError
from core.contracts.storage_values import ReadChangedError
from core.contracts.source_formats import shot_month
from importers import wechathk_shots as shots


def engine():
    if sys.platform != "darwin":
        return None
    from importers import macos_ocr
    try:
        return [shots.VERSION, *macos_ocr.recognition_identity(shots.OCR_LANG),
                shots.OCR_SCALE, list(shots.FALLBACK_SCALES)]
    except shots.OcrUnavailable:
        return None


def encode(doc):
    return {**doc, "items": [asdict(item) for item in doc["items"]]}


def decode(doc):
    items = [shots.ShotItem(**{**row, "amount": Decimal(row["amount"]),
             "refund_requested_amount": Decimal(row["refund_requested_amount"])
             if row.get("refund_requested_amount") is not None else None}) for row in doc["items"]]
    return {**doc, "items": items}


def seal(name, original_sha, basis, doc):
    payload = json.dumps([name, original_sha, basis, doc], ensure_ascii=False,
                         sort_keys=True, separators=(",", ":"), default=str)
    return sha256(payload.encode()).hexdigest()


class PreviousMonth:
    def __init__(self, root, month, saved, expected_dependencies=None):
        self.root = Path(root)
        self.month = (date.fromisoformat(month + "-01") - timedelta(days=1)).strftime("%Y-%m")
        self.folder = self.root / "imports" / self.month
        self.saved = saved if isinstance(saved, dict) else {}
        self.expected_dependencies = expected_dependencies
        self.observed = {}

    @cached_property
    def basis(self):
        return engine()

    @cached_property
    def published(self):
        from core.source_evidence import read_index_snapshot
        try:
            index, _ = read_index_snapshot(self.root, self.month)
        except (CorrectionError, ReadChangedError, OSError):
            return {}
        captures = {}
        for bundle in (index or {}).get("sources", {}).values():
            if not isinstance(bundle, dict):
                continue
            descriptor, versions, inputs, groups = (bundle.get(key) for key in ("descriptor", "versions", "inputs", "groups"))
            if (not isinstance(descriptor, dict) or descriptor.get("channel_id") != shots.CHANNEL
                    or not isinstance(versions, dict) or versions.get(shots.CHANNEL) != shots.VERSION
                    or not isinstance(inputs, dict) or not isinstance(groups, list)):
                continue
            for group in groups:
                if not isinstance(group, dict) or not isinstance(name := group.get("name"), str):
                    continue
                if group.get("shot_engine") == self.basis and group.get("shot_seal"):
                    captures[name] = {"sha256": inputs.get(name), "shot": group.get("shot"),
                                      "seal": group["shot_seal"]}
        return captures

    def parse(self, path):
        path = Path(path)
        if path.parent != self.folder or shot_month(path.name) != self.month:
            return shots.parse_file(path)
        image = path.read_bytes()
        digest = sha256(image).hexdigest()
        name = path.name
        if self.expected_dependencies is not None:
            expected = self.expected_dependencies.get(f"@wechat_bill/imports/{self.month}/{name}")
            if digest != expected:
                raise ReadChangedError("前月微信香港截图已变动，请重新识别。")
        if self.basis is None:
            return shots.parse_snapshot(path, image)
        files = self.saved.get("files")
        old = files.get(name) if isinstance(files, dict) and self.saved.get("engine") == self.basis else None
        if not old or not isinstance(old, dict) or old.get("sha256") != digest:
            old = self.published.get(name)
        if isinstance(old, dict) and old.get("sha256") == digest:
            doc = old.get("shot")
            if (isinstance(doc, dict) and doc.get("items") and not doc.get("unreadable")
                    and old.get("seal") == seal(name, digest, self.basis, doc)):
                try:
                    parsed = decode(doc)
                except (KeyError, TypeError, ValueError, ArithmeticError):
                    pass
                else:
                    self.observed[name] = old
                    return parsed
        parsed = shots.parse_snapshot(path, image)
        if parsed.get("items") and not parsed.get("unreadable"):
            doc = encode(parsed)
            self.observed[name] = {"sha256": digest, "shot": doc, "seal": seal(name, digest, self.basis, doc)}
        return parsed

    def receipt(self):
        return {"engine": self.basis, "files": self.observed} if self.observed else None
