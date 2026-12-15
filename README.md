# Arclet Store

The game catalogue of [Arclet](https://github.com/ostapyrih/Arclet), the open ESP32 game
console. Consoles read it from GitHub Pages and install games over Wi-Fi (Arclet spec 7.1).

- `store.json`: system app sources and the pinned versions and sources of the two original
  Store games. CI rebuilds these two games from Arclet for the native ABI transition.
- `motd.txt`: the message of the day used by the SDK's Online Clock example.
- `tools/publish.py`: builds system apps, packages approved Developer Console uploads without
  rebuilding them, and writes the signed catalog and site.
- `.github/workflows/publish.yml`: runs that on every push to `main` and deploys to Pages:
  `https://ostapyrih.github.io/Arclet-Store/catalog.json`, the console's default store address.

Everything is static files: no server of our own.

## Adding a game

Create a project in the [Developer Console](https://arclet.ostapyrih.com/developer/), fill in its
English listing, upload an `.arc`, and submit it for review. Publishing after review writes the
approved build and listing to the catalog. Raise the package version to ship an update.

The Store listing tab also accepts a cover, an optional square game icon and screenshots.
The icon is published in the catalog as a 16×16 RGB332 image, embedded as base64 for
launcher and web Store tiles. Existing listings keep their original author and license.

## Signing

Consoles trust a game and the catalog only when they are signed by the Arclet project key or by
a key the project key vouched for. The project key stays offline; CI signs with the store's own
key and a certificate for it:

```bash
# in the Arclet repository, once, offline
python3 sdk/tools/arckeys.py new project            # keys/project.key (secret) + keys/project.pub (commit)
python3 sdk/tools/arckeys.py publisher store        # keys/publishers/store.key
python3 sdk/tools/arckeys.py cert keys/project.key keys/publishers/store.pub store keys/publishers/store.cert
# here
gh secret set ARCLET_STORE_KEY < ../Arclet/keys/publishers/store.key
base64 < ../Arclet/keys/publishers/store.cert | gh secret set ARCLET_STORE_CERT
```

Until both secrets are set, the publish workflow stops with an error.

## Testing on a developer build

A console built with `ARCLET_DEV_MODE=1` also trusts your own `keys/dev.key`:

```bash
python3 tools/publish.py --arclet ../Arclet --out site --key ../Arclet/keys/dev.key --builds ../Arclet-Builds
cd site && python3 -m http.server 8000
# on the console's serial console: #http://<this computer's IP>:8000/catalog.json
```

## Licence

The tools and workflow here: MIT. Each game keeps its own licence (in the catalog and on the
game's page on the console).
