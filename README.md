# Arclet Store

[Browse games](https://arclet.ostapyrih.com/store/) · [Submit a game](https://arclet.ostapyrih.com/developer/) · [Catalog index](https://ostapyrih.github.io/Arclet-Store/v1/index.json) · [Arclet OS](https://github.com/ostapyrih/Arclet) · [Developer docs](https://ostapyrih.github.io/Arclet-Docs/) · [Arclet Network](https://github.com/ostapyrih/Arclet-Network)

Arclet Store publishes the **signed game catalog and installable packages**
for Arclet ESP32 handhelds. The Python publisher runs in GitHub Actions and
writes static files to GitHub Pages. Consoles can download games over Wi-Fi
without running a catalog server.

The web storefront, sign-in, device queues and Developer Console live in
[Arclet Network](https://github.com/ostapyrih/Arclet-Network). This repository
takes over after review: it turns approved builds and listings into a release
that clients can verify.

## Publish a game

1. Create a project in the [Developer Console](https://arclet.ostapyrih.com/developer/).
   Save the English listing, select a category and add a cover and 2–6 distinct
   screenshots. A Ukrainian translation and square game icon are optional.
2. Send the sources: `arclet upload .` or drop an `.arcb` made by `arclet bundle`
   or Studio on the **Builds** page. Arclet builds the game for every console.
3. Test the build, then submit it for review. A reviewer publishes the approved
   packages and listing together. Raise the version for each new release.

**Only changing the listing?** Save your changes under **Store listing** and
submit the listing for review. No new build or version is needed.

## How publishing works

The Store never compiles a game and never sees its sources. The
[Arclet-Builds](https://github.com/ostapyrih/Arclet-Builds) worker builds each target
in isolation, a reviewer approves the exact results, and
[Publish](.github/workflows/publish.yml) signs those bytes.

| Input | What the publisher does |
| --- | --- |
| [store.json](store.json) | Pins the Arclet OS commit and builds its system apps and drivers. |
| [reviewed-releases.json](reviewed-releases.json) | One approved release per game: a source digest and one exact build per target. |
| [reviewed-listings.json](reviewed-listings.json) | Text and images approved after that release. |

[tools/publish.py](tools/publish.py) makes the complete site from these files on every
run, so the same approvals give the same catalog and a failed run changes nothing.
Each package is checked against the review: SHA-512, game ID, version, target and
manifest. Before deployment the firmware's own catalog reader must accept the site.

## Test locally

Use Python 3.12 with Pillow, a C++ compiler and a sibling
[Arclet](https://github.com/ostapyrih/Arclet) checkout. The tests make their own keys:

```sh
(cd ../Arclet && ./arclet bootstrap-toolchain)
ARCLET=../Arclet python3 -m unittest discover -s tools
```

## Signing and CI access

Set the repository variable `ARCLET_BUILD_REPO` to the private builds repository
and the secret `ARCLET_BUILD_READ_KEY` to its read-only SSH key. Enable GitHub
Pages deployment via Actions. Never commit private keys.

Consoles trust a game and the catalog only when they are signed by the Arclet project key or by
a key the project key vouched for. The project key stays offline; CI signs with the store's own
key and a certificate for it:

```bash
# In the Arclet checkout, offline. Only create a project key for a NEW trust root.
python3 os/tools/arckeys.py new project            # keys/project.key (secret) + keys/project.pub (commit)
python3 os/tools/arckeys.py publisher store        # keys/publishers/store.key
python3 os/tools/arckeys.py cert keys/project.key keys/publishers/store.pub store keys/publishers/store.cert
# In the Store checkout with GitHub CLI authenticated, transfer only the Store key and certificate.
gh secret set ARCLET_STORE_KEY < ../Arclet/keys/publishers/store.key
base64 < ../Arclet/keys/publishers/store.cert | gh secret set ARCLET_STORE_CERT
```

Until both secrets are set, the publish workflow stops with an error.

## Paginated catalog v1

The online catalog starts at
[`v1/index.json`](https://ostapyrih.github.io/Arclet-Store/v1/index.json).
Every document is compact UTF-8 JSON with a detached `.sig` beside it,
written with the same certified Store signing key as the packages. Verify the
exact downloaded bytes and certificate before parsing or trusting any URLs.

| Path from the Store root | Shape | Byte limit |
| --- | --- | ---: |
| `v1/index.json` | `{format:1,schema:"arclet-store-v1",revision,date,pages,total}` | 1024 |
| `v1/<revision>/pages/<page>.json` | `{format:1,revision,page,games:[summary,…]}` | 8192 |
| `v1/<revision>/games/<id>.json` | `{format:1,revision,game:<full game record>}` | 16384 |
| `v1/<revision>/system.json` | `{format:1,revision,games:[full system records]}` | 16384 |

Read the index first and only request scoped documents under its 64 lowercase
hexadecimal SHA-256 revision. The digest covers the sorted-key UTF-8 encoding
of `{format:1,schema:"arclet-store-v1",date,system,games}` with the full records and localized text, after
the Store-root URLs are normalized. The curated public order is retained and
the system records are sorted by ID. IDs must be unique across both groups.
Caches may serve `index.json` for ten minutes after a publication, so the site also keeps
the previous six revisions and the files they name (`tools/previous.py`).

Pages are numbered from 1, use up to 8 games per page (possibly fewer to stay
within the byte limit), and exclude the system entries. An empty public catalog
has `pages=0,total=0`. Total public records are bounded at 4096 and system
records at 8. Every scoped document repeats the revision; the page repeats its
page number and the detail repeats the requested ID.

`targets` lists the consoles a release was built for. In a detail record each entry
has `url`, `size`, `sha512` of the signed package and `build_sha512` of the reviewed
build; a summary keeps only `size`. A console installs the entry with its own name and
shows a game without one as made for another console.

```json
"source_digest": "…", "targets": {"esp32": {"url": "…/demo-1.0.0.esp32.arc", "size": 5800, "sha512": "…", "build_sha512": "…"}}
```

Every target shares one signed `manifest`. Summaries also carry the localized `name` and
`description` (at most 128 UTF-8 bytes per language), `version`, `min_system`, `display`
and `requires`, with optional `cover`, `icon_base64`, `author`, `publisher`, `server` and
`sessions: true`. Full descriptions, screenshots and the session policy are in the
detail. Package and image URLs are absolute and stay under the Store root.

## Limits

A package can be as large as the private build repository accepts for one file (100 MiB);
the whole site must stay under 950 MB. A console also checks its own free storage.
System apps and drivers are limited by the OS. The publisher stops with an error instead
of leaving a game out.
