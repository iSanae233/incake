"""Canonical credential locations and errors shared by protected operations."""

VERIFICATION_FILE = "config/credential-verification.json"


class CredentialError(Exception):
    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field


class VerificationFailed(CredentialError):
    def __init__(self, verification):
        super().__init__(verification["message"])
        self.verification = verification


class CredentialConflict(CredentialError):
    pass
