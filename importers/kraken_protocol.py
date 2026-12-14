""
import base64
import hashlib
import hmac
import urllib.parse

API = "https://api.kraken.com"


def sign(path, payload, secret):
    post = urllib.parse.urlencode(payload)
    digest = hashlib.sha256((payload["nonce"] + post).encode()).digest()
    mac = hmac.new(base64.b64decode(secret), path.encode() + digest,
                   hashlib.sha512)
    return base64.b64encode(mac.digest()).decode()
