"""Shared Wise profile response for verification and extraction."""
from core.contracts.source_errors import SourceError

API = "https://api.transferwise.com"


def default_profile(profiles):
    """Keep the importer's established first-profile target and shape guard."""
    if (not isinstance(profiles, list) or not profiles or not isinstance(profiles[0], dict)
            or not profiles[0].get("id")):
        raise SourceError("Wise", "账户资料", "protocol")
    return profiles[0]
