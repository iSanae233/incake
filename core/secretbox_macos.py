"""Authenticated credential envelopes using a master key in the login keychain."""
import re

from core.contracts.errors import SecretboxError

SERVICE = "io.github.leslieeeth.incake.secretbox.v1"
DEFAULT_KEY_ID = SERVICE
READ_SERVICES = (SERVICE,)


def _security():
    try:
        import Security
        return Security
    except ImportError:
        raise SecretboxError("这台 Mac 缺少凭据安全组件，请更新应用后重试。") from None


def _query(security, key_id):
    service = next((name for name in READ_SERVICES if isinstance(key_id, str)
                    and re.fullmatch(re.escape(name) + r"(?:\.[a-z0-9-]{1,80})?", key_id)), None)
    if not service:
        raise SecretboxError("凭据的钥匙串标记无效，请重新填写。")
    return {
        security.kSecClass: security.kSecClassGenericPassword,
        security.kSecAttrService: service,
        security.kSecAttrAccount: key_id,
        security.kSecAttrSynchronizable: False,
    }


def _key_bytes(security, key_id, *, create):
    query = _query(security, key_id)
    if create and query[security.kSecAttrService] != SERVICE:
        raise SecretboxError("旧密钥仅用于读取。")
    options = {
        **query,
        security.kSecReturnData: True,
        security.kSecMatchLimit: security.kSecMatchLimitOne,
        security.kSecUseAuthenticationUI: security.kSecUseAuthenticationUIFail,
    }
    status, raw = security.SecItemCopyMatching(options, None)
    if status == security.errSecItemNotFound and create:
        key, failure = security.SecKeyCreateRandomKey({
            security.kSecAttrKeyType: security.kSecAttrKeyTypeECSECPrimeRandom,
            security.kSecAttrKeySizeInBits: 256,
        }, None)
        if key is None or failure is not None:
            raise SecretboxError("无法生成凭据加密密钥，原凭据已保留。")
        raw, failure = security.SecKeyCopyExternalRepresentation(key, None)
        if raw is None or failure is not None:
            raise SecretboxError("无法保存凭据加密密钥，原凭据已保留。")
        # Generic password identity is unique by service + account. Concurrent
        # first writers re-read the winner instead of creating competing keys.
        status, _ = security.SecItemAdd({
            **query,
            security.kSecAttrLabel: "incake 凭据加密",
            security.kSecValueData: raw,
        }, None)
        if status not in (security.errSecSuccess, security.errSecDuplicateItem):
            raise SecretboxError(f"钥匙串未能保存凭据密钥（状态 {status}），原凭据已保留。")
        status, raw = security.SecItemCopyMatching(options, None)
    if status == security.errSecItemNotFound:
        raise SecretboxError("未找到原密钥，请重新连接。原凭据已保留。")
    if status == security.errSecInteractionNotAllowed:
        raise SecretboxError("请解锁钥匙串并允许访问后重试。原凭据已保留。")
    if status != security.errSecSuccess:
        raise SecretboxError("钥匙串未允许访问，请检查授权。原凭据已保留。")
    return raw


def _private_key(security, key_id, *, create):
    raw = _key_bytes(security, key_id, create=create)
    key, failure = security.SecKeyCreateWithData(raw, {
        security.kSecAttrKeyType: security.kSecAttrKeyTypeECSECPrimeRandom,
        security.kSecAttrKeyClass: security.kSecAttrKeyClassPrivate,
    }, None)
    if key is None or failure is not None:
        raise SecretboxError("钥匙串中的凭据密钥无法使用，原凭据已保留。")
    return key


def encrypt(plain):
    security = _security()
    key = _private_key(security, DEFAULT_KEY_ID, create=True)
    public_key = security.SecKeyCopyPublicKey(key)
    encrypted, failure = security.SecKeyCreateEncryptedData(
        public_key, security.kSecKeyAlgorithmECIESEncryptionCofactorX963SHA256AESGCM,
        plain, None)
    if encrypted is None or failure is not None:
        raise SecretboxError("凭据加密失败，原凭据已保留。")
    return DEFAULT_KEY_ID, bytes(encrypted)


def decrypt(key_id, encrypted):
    security = _security()
    key = _private_key(security, key_id, create=False)
    plain, failure = security.SecKeyCreateDecryptedData(
        key, security.kSecKeyAlgorithmECIESEncryptionCofactorX963SHA256AESGCM,
        encrypted, None)
    if plain is None or failure is not None:
        raise SecretboxError("凭据无法解密或内容已损坏，请重新填写。")
    return bytes(plain)
