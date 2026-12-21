"""Limits on published byte sizes, never on a claimed manifest size."""

GIT_SOURCE_MAX = 100 << 20    # original private Git source limit; larger inputs must be archived
MAX_GAME_PACKAGE = 128 << 20   # final .arc with the Store signature envelope, inclusive
MAX_SYSTEM_PACKAGE = 15_999_999
# Leave headroom below the published site/documented upload support ceiling.
MAX_PAGES_SITE = 950_000_000
