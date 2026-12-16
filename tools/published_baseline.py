"""Restore previously published bytes without parsing or re-signing old packages."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib import request
from urllib.parse import unquote, urlsplit

import catalog_v1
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


def restore(archive, site, root, verify, public_base=catalog_v1.PUBLIC_BASE, *, site_shell=False):
    """Use a verified offline archive if specified, otherwise durable signed Pages."""
    if archive:
        listing_reviews.extract_site(archive, site)
        catalog = catalog_v1.read(site, root, verify, public_base)
        listing_reviews.package_integrity(catalog, site)
        return catalog
    if public_base != catalog_v1.PUBLIC_BASE:
        raise ValueError("a custom Store root requires a signed local Pages archive")
    try:
        return restore_live(site, root, verify, live_fetch, site_shell=site_shell)
    except OSError as err:
        raise ValueError("Could not restore the signed Store on Pages. Retry or use a verified --published-base archive.") from err


def restore_live(site, root, verify, fetch, *, site_shell=False):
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

    catalog = catalog_v1.read_documents(save, root, verify)
    objects = {}
    for title in catalog["games"]:
        for entry in [title, *title.get("downloads", {}).values()]:
            size = entry.get("size")
            if type(size) is not int or not 1 <= size <= 100 << 20:
                raise ValueError("invalid published package size")
            name = asset_name(entry["url"], catalog_v1.PUBLIC_BASE)
            objects[name] = size
        for url in [title.get("cover"), *title.get("screenshots", [])]:
            if url:
                name = asset_name(url, catalog_v1.PUBLIC_BASE)
                objects[name] = 4 << 20
    # Paths came from a verified revision, but still only game assets are
    # carried to the output, not arbitrary paths or local build files.
    for name in objects:
        if not name.startswith("games/") or any(c in name for c in "?#"):
            raise ValueError("unexpected published game asset path")
    with ThreadPoolExecutor(max_workers=4) as workers:
        # Drain the bounded work before returning a snapshot, even on failure.
        list(workers.map(lambda item: save(*item), objects.items()))
    listing_reviews.package_integrity(catalog, site)
    if site_shell:
        for name in ("index.html", "motd.txt", "favicon.svg"):
            save(name, 1 << 20)
    return catalog


def convert_to_v1(site):
    # Change only the NEW output. The signed source archive/Pages is untouched.
    for name in ("catalog.json", "catalog.json.sig"):
        (Path(site) / name).unlink(missing_ok=True)
