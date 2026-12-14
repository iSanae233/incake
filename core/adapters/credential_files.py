"""Observe and store local credentials behind the credential application."""

import json
from pathlib import Path

from core import secretbox
from core.adapters import run_records
from core.adapters.json_files import atomic_json
from core.adapters.read_storage import FileReadStorage, file_ref
from core.contracts.credential_values import VERIFICATION_FILE
from core.contracts.source_evidence import error
from core.contracts.source_formats import API_FILES


class FileCredentialAssets:
    SecretboxError = secretbox.SecretboxError
    @staticmethod
    def read_secret_file(path):
        return secretbox.read_secret_file(path)

    @staticmethod
    def write_secret_file(path, content):
        return secretbox.write_secret_file(path, content)

    @staticmethod
    def is_encrypted_file(path):
        return secretbox.is_encrypted_file(path)

    @staticmethod
    def migrate_dir(directory):
        return secretbox.migrate_dir(directory)

    @staticmethod
    def read_verification(root):
        return json.loads((Path(root) / VERIFICATION_FILE).read_text(encoding="utf-8"))

    @staticmethod
    def write_verification(root, value):
        atomic_json(Path(root) / VERIFICATION_FILE, value)

    @staticmethod
    def source_fingerprint(root, month, channel):
        name = API_FILES[channel]
        workspace = Path(root).resolve()
        storage = FileReadStorage()
        for path in (workspace / "config" / "secrets" / name, workspace / "imports" / month / name):
            ref = file_ref(path, root=workspace)
            if not Path(ref.physical_path).is_relative_to(workspace):
                raise error("来源资料的位置不属于当前账本。")
            if storage.probe(ref).revision.kind == "file":
                return storage.read_blob(ref).revision.content_revision.removeprefix("sha256:")
        return None

    @staticmethod
    def read_source_lease(root):
        lease = run_records.read_lock(root)
        return lease, run_records.lease_is_live(root, lease), run_records.owns_lease(root, lease)


files = FileCredentialAssets()
