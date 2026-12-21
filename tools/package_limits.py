"""Native ARC wire bounds and provider policy, kept separate."""
import os
import re

GITHUB_BLOB_BYTES = 100 << 20   # provider's raw Git blob upload limit
MAX_ARC_BYTES = (1 << 32) - 1 # wire size; mobile readers may seek less
MAX_SYSTEM_PACKAGE = 15_999_999
# Leave headroom below this deployment provider's aggregate site limit.
MAX_PAGES_SITE = 950_000_000


def git_source_limit(default=GITHUB_BLOB_BYTES):
    raw = os.environ.get("ARCLET_STORE_GIT_BLOB_LIMIT_BYTES") or str(default)
    if not re.fullmatch(r"[1-9][0-9]{0,9}|0", raw) or not 0 <= int(raw) <= MAX_ARC_BYTES:
        raise ValueError("invalid configured Store Git source budget")
    return int(raw)
