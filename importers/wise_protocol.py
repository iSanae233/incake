"""Shared Wise profile response for verification and extraction."""
from core.contracts.source_errors import SourceError

API = "https://api.transferwise.com"


def default_profile(profiles):
    """A legacy baseAccount does not establish the owner of a Wise profile."""
    if isinstance(profiles, list) and len(profiles) > 1:
        raise SourceError("Wise", "账户资料", "profile_ambiguous")
    if (not isinstance(profiles, list) or not profiles or not isinstance(profiles[0], dict)
            or not profiles[0].get("id")):
        raise SourceError("Wise", "账户资料", "protocol")
    return profiles[0]
