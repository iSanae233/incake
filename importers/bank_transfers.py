"""Read structured transfer fields, never arbitrary numbers in a payment description."""
import re

_TRANSFER = r"(?:LOCAL TRANSFER|TRANSFER TO|FPS TRANSFER|BANK TRANSFER|轉賬至|转账至|轉帳至|本地轉賬|本地转账)"
_WISE = re.compile(rf"{_TRANSFER}\s+(?:本地轉賬\s+|本地转账\s+)?WISE PAYMENTS LIMITED\s+[0-9]+\*{{4}}[0-9]+", re.I | re.ASCII)
# A mask immediately in the destination slot, or an explicitly labelled
# account number. No free-form payee, reference or trailing memo is allowed.
_TO = r"(?:(?:(?:LOCAL |FPS |BANK )?TRANSFER TO)\s+|(?:轉賬至|转账至|轉帳至)\s*)"
_ACCOUNT = r"(?:(?:(?:BENEFICIARY|RECIPIENT|PAYEE)\s+)?(?:ACCOUNT|ACCT|A/C)\b(?:\s+NO\.?)?|收款[账帳賬][号號])"
_DESTINATION = re.compile(
    rf"(?:{_TO}[0-9]*\*{{4}}|(?:{_TO}|{_TRANSFER}\s+){_ACCOUNT}\s*[:：]?\s*[0-9]*(?:\*{{4}})?)([0-9]{{4}})",
    re.I | re.ASCII,
)
_INCOMING = re.compile(r"(?:TRANSFER FROM|INWARD TRANSFER|FPS TRANSFER FROM|轉賬自|转账自|轉帳自|轉入|转入)(?:\s+.+)?", re.I | re.ASCII)


def wise_transfer(text):
    return bool(_WISE.fullmatch(" ".join(text.split())))


def incoming_transfer(text):
    return bool(_INCOMING.fullmatch(" ".join(text.split())))


def own_target(text, source, references, *, providers=None):
    text = " ".join(text.split())
    match = _DESTINATION.fullmatch(text)
    if match:
        target = references.get(match[1])
    else:
        # Some statements print a bank code before the masked account. It
        # must agree with the configured provider of that exact destination.
        coded = re.fullmatch(rf"{_TO}([A-Z]+)\s+\*{{4}}([0-9]{{4}})", text, re.I | re.ASCII)
        if not coded:
            return None
        target = references.get(coded[2])
        if (providers or {}).get(target) != coded[1].lower():
            return None
    return target if target and target != source else None
