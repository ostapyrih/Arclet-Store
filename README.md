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

## Paginated catalog v1

The online catalog starts at
[`v1/index.json`](https://ostapyrih.github.io/Arclet-Store/v1/index.json).
Every document is compact UTF-8 JSON with a detached `.sig` beside it,
written with the same certified Store signing key as the packages. Verify the
exact downloaded bytes and certificate before parsing or trusting any URLs.

| Path from the Store root | Shape | Byte limit |
| --- | --- | ---: |
| `v1/index.json` | `{format:1,revision,date,pages,total}` | 1024 |
| `v1/<revision>/pages/<page>.json` | `{format:1,revision,page,games:[summary,…]}` | 8192 |
| `v1/<revision>/games/<id>.json` | `{format:1,revision,game:<full game record>}` | 16384 |
| `v1/<revision>/system.json` | `{format:1,revision,games:[full system records]}` | 16384 |

Read the index first and only request scoped documents under its 64 lowercase
hexadecimal SHA-256 revision. The digest covers the sorted-key UTF-8 encoding
of `{format:1,date,system,games}` with the full records and localized text, after
the Store-root URLs are normalized. The curated public order is retained and
the system records are sorted by ID. IDs must be unique across both groups.
Pages are numbered from 1, use up to 8 games per page (possibly fewer to stay
within the byte limit), and exclude the system entries. An empty public catalog
has `pages=0,total=0`. Total public records are bounded at 4096 and system
records at 8. Every scoped document repeats the revision; the page repeats its
page number and the detail repeats the requested ID.

Summaries include `id`, localized `name` and `description`, and the display,
device-requirement and version fields. Optional fields include `cover`,
`icon_base64`, `author`, `publisher`, `server` and `sessions:true` (hint only,
not the session policy). Each summary description is at most 128 UTF-8 bytes
per language; the full descriptions, screenshots, package hashes, per-board
downloads and sessions are in the detail. Package URLs, cover images and
screenshots use absolute URLs under `https://ostapyrih.github.io/Arclet-Store/`
(or the HTTPS Store root explicitly selected with `--base-url`). External
source-code links remain independent of the Store root.

### Transition and listing-only publishes

1. Deploy the publisher first with `"catalog_mode": "dual"` in `store.json`.
   It emits v1 beside the legacy catalog only for migration. Current consumers
   continue to work while the new consumers are released against v1.
2. Once every supported Store consumer uses v1, change the setting to
   `"catalog_mode": "v1-only"` and deploy again. This removes both old catalog
   files; new consumers must not fall back to them. No offline catalog is added.
3. On a listing-only run, the publisher can ingest a legacy-only signed Pages
   artifact in dual mode. Once an artifact contains v1 it must verify the
   index, all pages, system bundle, details, signatures and canonical revision;
   a damaged v1 artifact cannot fall back to its legacy copy. In v1-only mode a
   v1 artifact is required. Listing reviews preserve the original game files,
   hashes, versions and board downloads; only signed metadata is updated.

Each Pages artifact retains only the current v1 revision. If publishing changes
the revision while a client is loading it, refetch the index before issuing
requests under the new revision. Never mix revisions in one view.
