"""Restore previously published bytes without parsing or re-signing old packages."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
from urllib import request
from urllib.parse import unquote, urlsplit

import catalog_v1
import listing_reviews
from package_limits import MAX_PAGES_SITE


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


def live_fetch_to(name, limit, destination):
    """Persist large signed objects without a payload-sized memory allocation."""
    opener = request.build_opener(NoRedirect)
    with opener.open(catalog_v1.PUBLIC_BASE + name, timeout=20) as response:
        if response.status != 200:
            raise ValueError(f"Store HTTP {response.status}: {name}")
        with destination.open("wb") as stream:
            count = 0
            while block := response.read(min(256 << 10, limit + 1 - count)):
                count += len(block)
                if count > limit:
                    raise ValueError(f"Store object exceeds {limit} bytes: {name}")
                stream.write(block)
    if not count:
        raise ValueError(f"missing published Store object: {name}")



def asset_name(url, public_base):
    prefix = urlsplit(public_base).path
    url = catalog_v1.absolute_url(url, public_base)
    # The canonical v1 validator already rejects escapes and external hosts.
    return unquote(urlsplit(url).path).removeprefix(prefix)


def read_site(site, root, verify, public_base=catalog_v1.PUBLIC_BASE):
    site = Path(site)
    if any((site / name).exists() for name in ("v2", "catalog.json", "catalog.json.sig")):
        raise ValueError("mixed Store output; use a single canonical v1 Pages archive")
    return catalog_v1.read(site, root, verify, public_base)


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
        return restore_live(site, root, verify, live_fetch, site_shell=site_shell, fetch_to=live_fetch_to)
    except OSError as err:
        raise ValueError("Could not restore the signed Store on Pages. Retry or use a verified --published-base archive.") from err


def restore_live(site, root, verify, fetch, *, site_shell=False, fetch_to=None):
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
    media = {}
    for title in catalog["games"]:
        for entry in catalog_v1.packages(title):
            size = entry["size"]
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
    if set(objects) & set(media) or sum(objects.values()) > MAX_PAGES_SITE:
        raise ValueError("published package set does not fit the Pages budget")
    with ThreadPoolExecutor(max_workers=4) as workers:
        def fetch_one(item):
            name, limit = item
            if fetch_to is None:
                save(name, limit)  # in-memory dependency injection for bounded fixtures
                return
            path = site / name
            path.parent.mkdir(parents=True, exist_ok=True)
            fetch_to(name, limit, path)
        list(workers.map(fetch_one, {**objects, **media}.items()))
    listing_reviews.package_integrity(catalog, site)
    catalog_v1.check_pages_budget(site)
    if site_shell:
        for name in ("index.html", "motd.txt", "favicon.svg"):
            save(name, 1 << 20)
    return catalog
