"""Additive modern catalog and byte-compatible legacy projection."""

from pathlib import Path

import catalog_v1
from package_limits import MAX_GAME_PACKAGE, MAX_LEGACY_PACKAGE, MAX_PAGES_SITE

PROTOCOL = 2


def ordinary_game(row):
    return row.get("kind") in (None, "", "game")


def packages(row):
    variants = row.get("downloads", {})
    if not isinstance(variants, dict):
        raise ValueError("invalid catalog downloads")
    for entry in (row, *variants.values()):
        if not isinstance(entry, dict) or type(entry.get("size")) is not int or entry["size"] < 1:
            raise ValueError("invalid signed package size")
        yield entry


def validate(catalog):
    for row in catalog["games"]:
        limit = MAX_GAME_PACKAGE if ordinary_game(row) else MAX_LEGACY_PACKAGE
        for entry in packages(row):
            if entry["size"] > limit:
                raise ValueError(f"{row.get('id')!r} final signed package exceeds {limit} bytes")


def legacy_projection(catalog):
    # Hide the complete row, even when only one architecture exceeds the
    # legacy limit. An oversized summary poisons a whole legacy page, and
    # rewriting its size would break signed install verification.
    validate(catalog)
    return dict(catalog, games=[
        row for row in catalog["games"]
        if not ordinary_game(row) or all(entry["size"] <= MAX_LEGACY_PACKAGE for entry in packages(row))
    ])


def write(site, catalog, key, certificate, sign, public_base=catalog_v1.PUBLIC_BASE):
    validate(catalog)
    catalog_v1.write(site, catalog, key, certificate, sign, public_base, protocol=PROTOCOL)


def read_documents(fetch, root, verify, public_base=catalog_v1.PUBLIC_BASE):
    catalog = catalog_v1.read_documents(fetch, root, verify, public_base, protocol=PROTOCOL)
    validate(catalog)
    return catalog


def read(site, root, verify, public_base=catalog_v1.PUBLIC_BASE):
    site = Path(site)
    return read_documents(lambda name, limit: catalog_v1.read_limited(site / name, limit), root, verify, public_base)


def check_pages_budget(site):
    total = sum(path.stat().st_size for path in Path(site).rglob("*") if path.is_file())
    if total > MAX_PAGES_SITE:
        raise ValueError(f"Store site exceeds the {MAX_PAGES_SITE}-byte Pages budget")
