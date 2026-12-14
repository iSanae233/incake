"""Private pytest host and exact-owned-item cleanup for tools/acceptance.py."""
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(REPO), str(REPO / "scripts")]
from tools.acceptance import load_context, write_json, reject_managed, absolute


def keychain_scope(context):
    if sys.platform != "darwin":
        return None
    from core import secretbox_macos as mac
    identity = context["identity"]
    if len(identity) != 32 or any(c not in "0123456789abcdef" for c in identity):
        raise ValueError("invalid acceptance identity")
    security = mac._security()
    account = mac.SERVICE + ".pm85-" + identity
    # Capture an exact query before pytest can monkeypatch module constants.
    query = {security.kSecClass: security.kSecClassGenericPassword,
             security.kSecAttrService: mac.SERVICE, security.kSecAttrAccount: account,
             security.kSecAttrSynchronizable: False}
    assert account != mac.SERVICE and account.startswith(mac.SERVICE + ".pm85-")
    return mac, security, account, query


def cleanup(context, scope):
    result = dict(applicable=scope is not None, cleaned=True, identity=context["identity"])
    if scope:
        _, security, account, query = scope
        status = security.SecItemDelete(query)
        result.update(account=account, native_status=int(status),
                      cleaned=status in (security.errSecSuccess, security.errSecItemNotFound))
    return result


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--cleanup":
        # Identity comes from the parent's retained value, not a manifest that
        # a failed/terminated test could have modified.
        work = absolute(sys.argv[2]); reject_managed(work)
        if work.is_symlink() or not work.is_dir():
            raise ValueError("invalid owned cleanup directory")
        context = dict(identity=sys.argv[3])
        result = cleanup(context, keychain_scope(context))
        write_json(work / "keychain-cleanup.json", result)
        return 0 if result["cleaned"] else 3
    context = load_context()
    if context is None:
        raise ValueError("explicit acceptance context required")
    work = Path(context["work_dir"])
    scope = keychain_scope(context)
    status = dict(identity=context["identity"], pytest_exit=None)
    if scope:
        mac, _, account, _ = scope
        mac.DEFAULT_KEY_ID = account
        status["keychain_account"] = account
    rc = 2
    try:
        import pytest
        rc = int(pytest.main(sys.argv[1:]))
        status["pytest_exit"] = rc
    finally:
        # Parent repeats this idempotently even if a signal killed this host.
        try:
            status["keychain"] = cleanup(context, scope)
        except Exception as exc:
            status["keychain"] = dict(cleaned=False, error_type=type(exc).__name__)
        write_json(work / "runner-result.json", status)
    return rc if rc else (0 if status["keychain"]["cleaned"] else 3)


if __name__ == "__main__":
    raise SystemExit(main())
