import argparse
import base64
from copy import deepcopy
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.adapters import format_protocol as wire
from core.adapters.format_store import Source


def public(key):
    return key.public_key().public_bytes_raw()


def rotate(previous, new, rotations):
    version = len(rotations) + 2
    payload = wire.rotation_message(public(previous), public(new), version)
    record = dict(version=version, key=public(new).hex(), old=previous.sign(payload).hex(),
                  new=new.sign(payload).hex())
    return [*rotations, record]


def entry(row, raw, *, changes, guide):
    item = dict(row=deepcopy(row), length=len(raw), protocol=wire.mapping_protocol(raw),
                changes=changes, guide=guide, withdrawn=False)
    wire.validate_item(item)
    wire.verify_package(item, raw)
    return item


def sign(key, *, root, sequence, issued, expires, formats, rotations=(), previous=None):
    doc = dict(schema=1, sequence=sequence, issued=issued, expires=expires,
               rotations=list(rotations), formats=list(formats))
    signature = key.sign(wire.CATALOG_DOMAIN + wire.canonical(doc))
    raw = wire.canonical(dict(signed=doc, signature=signature.hex()))
    catalog = wire.verify_catalog(raw, root)
    old = None if previous is None else wire.verify_catalog(previous, root)
    wire.advance(old, catalog, issued)
    return raw


def bundle(catalog_bytes, packages, *, root, now=None):
    catalog = wire.verify_catalog(catalog_bytes, root)
    catalog.fresh(int(time.time()) if now is None else now)
    selected = {wire.package_path(item): item for item in catalog.latest.values()
                if not item["withdrawn"] and item["protocol"] in wire.SUPPORTED_PROTOCOLS}
    values = {}
    for location, raw in packages.items():
        wire.require(location in selected, "invalid_bundle")
        wire.verify_package(selected[location], raw)
        values[location] = base64.b64encode(raw).decode("ascii")
    data = wire.canonical(dict(catalog=catalog.envelope, packages=values))
    wire.require(len(data) <= wire.BUNDLE_LIMIT, "size")
    return data


def offline_files(catalog_bytes, packages, *, root, now=None):
    """Same complete signed history, only the set of included payloads differs."""
    full = bundle(catalog_bytes, packages, root=root, now=now)
    catalog = wire.verify_catalog(catalog_bytes, root)
    legacy = {wire.package_path(i) for i in catalog.latest.values()
              if not i["withdrawn"] and i["protocol"] == 1}
    if packages.keys() <= legacy:
        return {"offline.json": full}
    old = {path: data for path, data in packages.items() if path in legacy}
    return {"offline.json": bundle(catalog_bytes, old, root=root, now=now),
            "offline-full.json": full}


def export(directory, catalog_bytes, packages, *, root, now=None, previous=None):
    catalog = wire.verify_catalog(catalog_bytes, root)
    enabled = {wire.package_path(item): item for item in catalog.latest.values()
               if not item["withdrawn"]}
    wire.require(set(enabled) == set(packages), "incomplete_release")
    bundles = offline_files(catalog_bytes, packages, root=root, now=now)
    directory = Path(directory)
    wire.require(not os.path.lexists(directory), "output_exists")
    staging = Path(tempfile.mkdtemp(dir=directory.parent, prefix=".incake-release-"))
    try:
        for location in enabled:
            target = staging / location
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(packages[location])
        for item in catalog.entries.values():
            location = wire.package_path(item)
            if location in enabled or item["withdrawn"] or previous is None:
                continue
            historical = _read(previous, location, wire.PACKAGE_LIMIT)
            wire.verify_package(item, historical)
            target = staging / location
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(historical)
        (staging / "catalog.json").write_bytes(catalog_bytes)
        for name, data in bundles.items():
            (staging / name).write_bytes(data)
        wire.require(not os.path.lexists(directory), "output_exists")
        staging.rename(directory)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


class SyntheticRepository:
    def __init__(self, clock=None):
        self.clock = clock or (lambda: int(time.time()))
        self.key = Ed25519PrivateKey.generate()
        self.source = Source(public(self.key), self.read)
        self.rotations = []
        self.sequence = 0
        self.files = {}
        self.calls = []
        self.entries = {}
        self.online = True

    def read(self, path, limit):
        self.calls.append(path)
        if not self.online:
            raise OSError()
        if path not in self.files:
            raise wire.StoreError("not_published" if path == "catalog.json" else "not_found")
        return self.files[path]

    def rotate(self):
        new = Ed25519PrivateKey.generate()
        self.rotations = rotate(self.key, new, self.rotations)
        self.key = new

    def publish(self, revision=None, *, withdraw=False, format_id="spruce-deposit",
                product="deposit", ttl=604800, protocol=None, date_style="YMD"):
        latest = max((r for name, r in self.entries if name == format_id), default=1)
        version = latest if revision is None else revision
        releases = deepcopy(self.entries)
        if withdraw:
            releases[format_id, version]["withdrawn"] = True
        else:
            card = product == "credit_card"
            mapping = dict(id=format_id, revision=version, product=product, encoding="utf-8-sig",
                           delimiter=",", date=date_style, decimal=".",
                           columns=dict(booking_date="Date", description="Description",
                                        delta="Amount" if version == 1 else "Change"))
            raw = wire.canonical(mapping)
            row = dict(institution_id="spruce-synthetic", region="CA", name="云杉测试银行",
                       name_en="Spruce Test Bank", aliases=["Spruce", "云杉"], product=product,
                       format_id=format_id, export_name="信用卡明细" if card else "存款明细",
                       export_name_en="Card CSV" if card else "Deposit CSV", revision=version,
                       mapping_sha256=wire.digest(raw), status="active", holder_verified=True,
                       posting_verified=True, distribution_reviewed=True)
            item = entry(row, raw, changes="初版" if version == 1 else "金额列改为 Change",
                         guide="导出单一账户的 CSV 明细")
            if protocol is not None:
                item["protocol"] = protocol
            releases[format_id, version] = item
            self.files[wire.package_path(item)] = raw
        now = self.clock()
        raw = sign(self.key, root=self.source.root, sequence=self.sequence + 1,
                   issued=now, expires=now + ttl, formats=releases.values(), rotations=self.rotations,
                   previous=self.files.get("catalog.json"))
        self.files["catalog.json"] = raw
        self.sequence += 1
        self.entries = releases
        return releases[format_id, version]["row"].copy()

    def packages(self):
        catalog = wire.verify_catalog(self.files["catalog.json"], self.source.root)
        return {wire.package_path(item): self.files[wire.package_path(item)]
                for item in catalog.latest.values() if not item["withdrawn"]}

    def bundle(self):
        return bundle(self.files["catalog.json"], self.packages(), root=self.source.root, now=self.clock())

    @staticmethod
    def sample(revision=1):
        field = "Amount" if revision == 1 else "Change"
        return f"Date,Description,{field}\n2026-12-03,Paper,-7.00\n2026-12-04,Refund,1.00\n".encode()


def _seed(path, forbidden):
    import stat
    path = Path(path)
    try:
        wire.require(not path.is_symlink() and not any(path.resolve().is_relative_to(p.resolve())
                                                       for p in forbidden), "key_location")
        wire.require(stat.S_ISREG(path.lstat().st_mode), "key_file")
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) |
                               getattr(os, "O_BINARY", 0)), "rb") as stream:
            info = os.fstat(stream.fileno())
            wire.require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == 32, "key_file")
            if os.name == "posix":
                wire.require(info.st_uid == os.getuid() and not (info.st_mode & 0o077), "key_permissions")
            raw = stream.read(33)
        wire.require(len(raw) == 32, "key_file")
        return Ed25519PrivateKey.from_private_bytes(raw)
    except OSError:
        raise wire.StoreError("key_file") from None


def _read(root, filename, limit):
    from incake_connectors import institutions
    try:
        return institutions._read(root, Path(filename).parts, limit)
    except institutions.Unavailable:
        raise wire.StoreError("release_input") from None


def _reviewed(directory):
    from incake_connectors import institutions, review
    wire.require(directory.is_dir() and not directory.is_symlink(), "reviewed")
    try:
        if (directory / "connectors").exists():
            listing = review.data_review(directory)
        else:
            listing = wire.decode(_read(directory, "catalog.json", 262144), 262144)
            wire.require(listing == {"version": 1, "formats": []}, "invalid_catalog")
        institutions.validate_directory(root=directory)
        rows = institutions._index(directory, "institutions.json", "format_id", strict=True)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, ArithmeticError):
        raise wire.StoreError("review_failed") from None
    plan = wire.decode(_read(directory, "publication.json", 262144), 262144)
    wire.require(type(plan) is dict and set(plan) == {"version", "formats", "withdraw"}
                 and wire.number(plan["version"]) and plan["version"] == 1
                 and type(plan["formats"]) is dict and type(plan["withdraw"]) is list, "publication")
    approved = {k for k, row in rows.items() if row["status"] == "active"}
    wire.require(set(plan["formats"]) == approved, "review_scope")
    descriptors, packages = [], {}
    for ref in listing["formats"]:
        slug = ref["id"]
        if slug not in approved:
            continue
        details = plan["formats"][slug]
        wire.require(type(details) is dict and set(details) == {"changes", "guide"}, "publication")
        raw = _read(directory, f"connectors/{slug}/mapping.json", wire.PACKAGE_LIMIT)
        item = entry(rows[slug], raw, **details)
        descriptors.append(item)
        packages[wire.package_path(item)] = raw
    return descriptors, packages, plan["withdraw"]


def build_site(reviewed, output, *, key_file, previous=None, previous_key_file=None,
               root_public_key=None, sequence=None, ttl_days=7, now=None):
    reviewed, output = Path(reviewed), Path(output)
    wire.require(not os.path.lexists(output), "output_exists")
    wire.require(wire.number(ttl_days) and ttl_days <= 31, "expiry")
    wire.require(not output.resolve().is_relative_to(reviewed.resolve()), "output_location")
    descriptors, packages, withdrawals = _reviewed(reviewed)
    forbidden = [reviewed, output, Path(__file__).resolve().parents[1]]
    if previous is not None:
        previous = Path(previous)
        wire.require(not output.resolve().is_relative_to(previous.resolve()), "output_location")
        forbidden.append(previous)
    key = _seed(key_file, forbidden)
    root = public(key) if root_public_key is None else wire._hex(root_public_key, 32)
    rotations, index, previous_bytes = [], {}, None
    prior_version = 0
    if previous is not None:
        previous_bytes = _read(previous, "catalog.json", wire.CATALOG_LIMIT)
        old = wire.verify_catalog(previous_bytes, root)
        prior_version = old.signed["sequence"]
        rotations = old.signed["rotations"]
        index.update(old.entries)
    if previous_key_file is not None:
        wire.require(previous is not None and root_public_key is not None, "rotation")
        old_key = _seed(previous_key_file, forbidden)
        wire.require(public(old_key) == wire.trusted_key(root, rotations), "rotation")
        rotations = rotate(old_key, key, rotations)
    wire.require(public(key) == wire.trusted_key(root, rotations), "rotation")
    for item in descriptors:
        slug, rev, checksum = wire.item_pin(item)
        index[slug, rev] = item
    for record in withdrawals:
        wire.require(type(record) is dict and set(record) == {"format_id", "revision", "mapping_sha256"},
                     "withdrawal")
        proof = wire.pin(**record)
        old = index.get(proof[:2])
        wire.require(old and wire.item_pin(old) == proof, "withdrawal")
        index[proof[:2]] = {**old, "withdrawn": True}
    issued = int(time.time()) if now is None else now
    next_version = prior_version + 1 if sequence is None else sequence
    wire.require(wire.number(next_version) and next_version > prior_version, "rollback")
    raw = sign(key, root=root, sequence=next_version, issued=issued, expires=issued+ttl_days*86400,
               formats=[index[k] for k in sorted(index)], rotations=rotations, previous=previous_bytes)
    current = wire.verify_catalog(raw, root)
    live = {wire.package_path(item):item for item in current.latest.values() if not item["withdrawn"]}
    wire.require(live.keys() <= packages.keys(), "missing_active_format")
    export(output, raw, {k:packages[k] for k in live}, root=root, now=issued, previous=previous)
    return {"sequence": next_version, "formats":len(live), "catalog_sha256":wire.digest(raw)}


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    select = parser.add_mutually_exclusive_group(required=True)
    select.add_argument("--rehearse", type=Path)
    select.add_argument("--reviewed", type=Path)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--previous-key-file", type=Path)
    parser.add_argument("--root-public-key")
    parser.add_argument("--sequence", type=int)
    parser.add_argument("--ttl-days", type=int, default=7)
    args = parser.parse_args()
    try:
        if args.rehearse is not None:
            wire.require(not any((args.key_file, args.previous_key_file, args.root_public_key,
                                  args.output, args.previous, args.sequence)), "invalid_arguments")
            repo = SyntheticRepository()
            repo.publish()
            repo.rotate()
            repo.publish(revision=2)
            export(args.rehearse, repo.files["catalog.json"], repo.packages(), root=repo.source.root)
            print(repo.source.root.hex())
        else:
            wire.require(args.key_file and args.output, "invalid_arguments")
            result = build_site(args.reviewed, args.output, key_file=args.key_file, previous=args.previous,
                                previous_key_file=args.previous_key_file, root_public_key=args.root_public_key,
                                sequence=args.sequence, ttl_days=args.ttl_days)
            print(wire.canonical(result).decode())
    except wire.StoreError as exc:
        parser.exit(2, exc.code + "\n")
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        parser.exit(2, "release_failed\n")


if __name__ == "__main__":
    main()
