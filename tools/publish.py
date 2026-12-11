#!/usr/bin/env python3
"""Builds the store site: every game in store.json as a signed .arc, catalog.json and
catalog.json.sig (Arclet spec 7.1), motd.txt, and a small index page.

  python3 tools/publish.py --arclet ../Arclet --out site --key KEY [--cert CERT] [--base-url URL]

  --arclet   a checkout of the Arclet repository (SDK, tools, the games listed as arclet:)
  --key      signs the games and the catalog: the store key with --cert (CI), or a root
             key such as the Arclet checkout's keys/dev.key for testing on a dev build
  --cert     store.cert: the root's certificate for the store key, name "store"
"""
import argparse
import datetime
import html
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arclet", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--cert")
    ap.add_argument("--base-url", default="")
    a = ap.parse_args()
    arclet = os.path.abspath(a.arclet)
    out = os.path.abspath(a.out)
    key, cert = os.path.abspath(a.key), os.path.abspath(a.cert) if a.cert else None
    cfg = json.load(open(os.path.join(HERE, "store.json")))

    env = dict(os.environ, ARCLET_SIGN_KEY=key)
    if cert:
        env["ARCLET_SIGN_CERT"] = cert
    games = []
    for g in cfg["games"]:
        src = os.path.join(arclet, g[len("arclet:"):]) if g.startswith("arclet:") else os.path.join(HERE, g)
        if not os.path.isfile(os.path.join(src, "game.json")):
            sys.exit(f"publish: {g}: no game.json in {src}")
        print(f"publish: building {g}", flush=True)
        subprocess.run([os.path.join(arclet, "arclet"), "build", src], cwd=arclet, env=env, check=True)
        meta = json.load(open(os.path.join(src, "game.json")))
        gid = meta["id"]
        # A system app gets the console's privileged API: only the ones named here.
        if meta.get("kind", "game") != "game" and gid not in cfg.get("system_apps", []):
            sys.exit(f"publish: {g}: kind {meta['kind']!r} is allowed only for system_apps in store.json")
        games.append(f"{src}={os.path.join(arclet, 'build', 'games', gid + '.arc')}")

    if os.path.isdir(out):
        shutil.rmtree(out)
    cmd = [sys.executable, os.path.join(arclet, "sdk", "tools", "arccatalog.py"), "--out", out, "--key", key,
           "--date", datetime.date.today().isoformat()]
    if cert:
        cmd += ["--cert", cert]
    if a.base_url:
        cmd += ["--base-url", a.base_url]
    subprocess.run(cmd + games, check=True)
    shutil.copy(os.path.join(HERE, "motd.txt"), os.path.join(out, "motd.txt"))

    catalog = json.load(open(os.path.join(out, "catalog.json")))
    rows = "\n".join(
        f"<tr><td>{html.escape(g['name']['en'])}</td><td>{html.escape(g['version'])}</td>"
        f"<td>{html.escape(g.get('description', {}).get('en', ''))}</td>"
        f"<td><a href=\"{html.escape(g['url'])}\">.arc</a></td></tr>" for g in catalog["games"] if g.get("kind") != "system")
    open(os.path.join(out, "index.html"), "w").write(
        "<!DOCTYPE html><meta charset=utf-8><title>Arclet Store</title>"
        "<style>body{font:15px system-ui;max-width:52rem;margin:2rem auto;padding:0 1rem}"
        "td,th{padding:.3rem .6rem;text-align:left;border-bottom:1px solid #ddd}</style>"
        f"<h1>Arclet Store</h1><p>Games for <a href=\"https://github.com/ostapyrih/Arclet\">Arclet</a> consoles, "
        f"updated {html.escape(catalog['date'])}. The console reads <a href=catalog.json>catalog.json</a>; "
        "install from Store on the console.</p>"
        f"<table><tr><th>Game</th><th>Version</th><th>About</th><th></th></tr>{rows}</table>\n")
    print(f"publish: {out}: {len(catalog['games'])} games")


if __name__ == "__main__":
    main()
