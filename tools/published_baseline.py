"""Restore previously published bytes without parsing or re-signing old packages."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
from urllib import error, request
from urllib.parse import unquote, urlsplit

import catalog_v1
import catalog_v2
import listing_reviews


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def live_fetch(name, limit):
    # This production source is fixed. No credentials or configurable hosts.
    opener = request.build_opener(NoRedirect)
    with opener.open(catalog_v1.PUBLIC_BASE + name, timeout=20) as response:
        if response.status != 200:
            raise ValueError(f"Store HTTP {response.status}: {name}")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Store object exceeds {limit} bytes: {name}")
    return data


def asset_name(url, public_base):
    prefix = urlsplit(public_base).path
    url = catalog_v1.absolute_url(url, public_base)
    # The canonical v1 validator already rejects escapes and external hosts.
    return unquote(urlsplit(url).path).removeprefix(prefix)


def read_site(site, root, verify, public_base=catalog_v1.PUBLIC_BASE, *, allow_legacy=False):
    if (Path(site) / "v2").exists():
        catalog = catalog_v2.read(site, root, verify, public_base)
        legacy = catalog_v1.read(site, root, verify, public_base)
        if legacy != catalog_v2.legacy_projection(catalog):
            raise ValueError("signed legacy catalog does not match the v2 projection")
        return catalog
    return catalog_v1.read(site, root, verify, public_base, allow_legacy=allow_legacy)


def restore(archive, site, root, verify, public_base=catalog_v1.PUBLIC_BASE, *, site_shell=False):
    """Use a verified offline archive if specified, otherwise durable signed Pages."""
    if archive:
        listing_reviews.extract_site(archive, site)
        catalog = read_site(site, root, verify, public_base)
        listing_reviews.package_integrity(catalog, site)
        return catalog
    if public_base != catalog_v1.PUBLIC_BASE:
        raise ValueError("a custom Store root requires a signed local Pages archive")
    try:
        return restore_live(site, root, verify, live_fetch, site_shell=site_shell, prefer_v2=True)
    except OSError as err:
        raise ValueError("Could not restore the signed Store on Pages. Retry or use a verified --published-base archive.") from err


def restore_live(site, root, verify, fetch, *, site_shell=False, prefer_v2=False):
    site = Path(site)
    site.mkdir()
    def save(name, limit):
        data = fetch(name, limit)
        if not data or len(data) > limit:
            raise ValueError(f"missing or oversized published input: {name}")
        path = site / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return data

    v2_index = None
    if prefer_v2:
        try:
            v2_index = save("v2/index.json", catalog_v1.INDEX_BYTES)
        except error.HTTPError as err:
            if err.code != 404:
                raise
            err.close()
    if v2_index is not None:
        # Only a missing v2 index during first rollout permits v1 fallback.
        # Once the v2 bytes are present, an invalid signature/missing child
        # fails the entire republish instead of dropping modern entries.
        catalog = catalog_v2.read_documents(
            lambda name, limit: v2_index if name == "v2/index.json" else save(name, limit), root, verify)
        legacy = catalog_v1.read_documents(save, root, verify)
        if legacy != catalog_v2.legacy_projection(catalog):
            raise ValueError("signed legacy catalog does not match the v2 projection")
    else:
        catalog = catalog_v1.read_documents(save, root, verify)
    objects = {}
    media = {}
    for title in catalog["games"]:
        for entry in catalog_v2.packages(title):
            size = entry["size"]
            if v2_index is None and size > 100 << 20:
                raise ValueError("invalid published package size")
            name = asset_name(entry["url"], catalog_v1.PUBLIC_BASE)
            if not re.fullmatch(r"games/[a-zA-Z0-9._-]+\.arc", name):
                raise ValueError("unexpected published package path")
            if name in objects and objects[name] != size:
                raise ValueError("catalog package sizes disagree")
            objects[name] = size
        for url in [title.get("cover"), *title.get("screenshots", [])]:
            if url:
                name = asset_name(url, catalog_v1.PUBLIC_BASE)
                if (not name.startswith("games/") and not re.fullmatch(
                        r"listing-media/[a-z0-9][a-z0-9_-]{0,26}/[1-9][0-9]*/(?:cover|screen[1-6])\.(?:png|jpeg)", name)
                        or any(c in name for c in "?#") or name in objects):
                    raise ValueError("unexpected published game asset path")
                media[name] = 4 << 20
    if set(objects) & set(media) or sum(objects.values()) > catalog_v2.MAX_PAGES_SITE:
        raise ValueError("published package set does not fit the Pages budget")
    with ThreadPoolExecutor(max_workers=4) as workers:
        # Release each downloaded byte buffer before the next object.
        def fetch_one(item):
            save(*item)
        list(workers.map(fetch_one, {**objects, **media}.items()))
    listing_reviews.package_integrity(catalog, site)
    catalog_v2.check_pages_budget(site)
    if site_shell:
        for name in ("index.html", "motd.txt", "favicon.svg"):
            save(name, 1 << 20)
    return catalog


def convert_to_v1(site):
    # Change only the NEW output. The signed source archive/Pages is untouched.
    for name in ("catalog.json", "catalog.json.sig"):
        (Path(site) / name).unlink(missing_ok=True)
