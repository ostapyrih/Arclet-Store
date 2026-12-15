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

## Listing-only publishing

The Developer Console sends an approved snapshot with `kind: "listing"`.
The same Publish workflow restores the latest **successful** Pages artifact,
verifies its signed catalog and every primary/per-chip package hash, then signs
a new catalog after changing only that game's listing metadata. It skips
PlatformIO entirely. Its signed `listing_review_id` is separate from the
existing build review ID and digest. The listing registry re-applies that
snapshot on future full builds until a newer reviewed release supersedes it.

Roll out the Store workflow first, then update Network and apply migration 029.
Pages artifacts are retained for 90 days. The listing-only job fails closed if
the latest successfully deployed artifact has expired or cannot be verified;
it never falls back to an older deployment or rebuilds binaries. An operator
must refresh the baseline in a normal authorized Store deploy before retrying.
A failed listing deploy leaves the preceding Pages release intact.

To test locally with synthetic signed packages:

```bash
ARCLET_SDK=../Arclet python3 -m unittest discover -s tools -p 'test_listing_reviews.py'
```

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
