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

1. Build an `.arc` package with the [Arclet SDK and CLI](https://ostapyrih.github.io/Arclet-Docs/start/).
2. Create a project in the [Developer Console](https://arclet.ostapyrih.com/developer/).
   Save the English listing, select a category and add a cover and 2–6 distinct
   screenshots. A Ukrainian translation and square game icon are optional.
3. Upload the package and submit it for review. A reviewer can publish the
   approved package and listing together. Increase the package version for
   each new build release.

**Only changing the listing?** Save your changes under **Store listing** and
submit the listing for review. Published games do not need a new build or
version for a category, text or artwork change. Existing credits and licenses
stay intact. Icons are embedded as base64-encoded 16×16 RGB332 images for the
launcher and web Store.

## How publishing works

[Publish](.github/workflows/publish.yml) runs on pushes to `main` and accepts
approved releases through a workflow dispatch. It reads the SDK reference,
system apps and pinned game versions from [store.json](store.json).

| Input | What the publisher does |
| --- | --- |
| System apps and pinned sources | Builds the Store and Java ME apps and rebuilds ArduBreakout and Arduventure from Arclet sources for the native ABI transition. |
| [Reviewed builds](reviewed-releases.json) | Packages approved Developer Console uploads without rebuilding them. |
| [Reviewed listings](reviewed-listings.json) | Applies approved metadata to the matching game without replacing its binaries. |

[tools/publish.py](tools/publish.py) writes the signed site. The current
`dual` setting publishes both the [paginated index](https://ostapyrih.github.io/Arclet-Store/v1/index.json)
and the [legacy catalog](https://ostapyrih.github.io/Arclet-Store/catalog.json).
[motd.txt](motd.txt) supplies the SDK Online Clock example.

### Listing-only publishing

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

## Test locally

For a quick check, use Python 3.12 with Pillow and a sibling
[Arclet](https://github.com/ostapyrih/Arclet) checkout, which supplies the SDK tools. These tests use synthetic signed packages and need no production
keys, private builds or deployment access:

```sh
git clone https://github.com/ostapyrih/Arclet-Store.git
git clone https://github.com/ostapyrih/Arclet.git
cd Arclet-Store
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install Pillow
(cd ../Arclet && if test -f toolchain.lock.json || test -f vendor/arclet-toolchain.lock.json; then ./arclet bootstrap-toolchain; fi)
ARCLET_SDK=../Arclet python3 -m unittest discover -s tools -p 'test_listing_reviews.py'
```

For the packaged whole-publisher tests, including the previously over-limit filesystem
fixture and the reviewed archive job, run:

```sh
ARCLET_SDK=../Arclet ARCLET_STORE_TEST_ARCLET=../Arclet ARCLET_STORE_TEST_LARGE=1 \
  python3 -m unittest discover -s tools
```

The public publishing CLI requires a Store certificate as well as a signing
key. The tests generate fixture roots and Store certificates locally; they
do not need production keys or a deployment.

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

### Reusing deployed packages

A normal refresh restores one signed canonical v1 snapshot. An offline Pages
tar can be provided to the publisher; it must meet the same checks. Missing,
mixed-revision, obsolete-schema or corrupt input stops publishing. It is not
repaired by switching to another endpoint or schema. The site budget remains
950,000,000 bytes.

For the first coordinated activation only, prepare a signed canonical seed
offline using the reviewed pre-cutover publisher to verify the **complete**
last published snapshot and exact revision. Preserve all records, review IDs,
per-architecture artifacts and package/media bytes. A native game that declares
sessions must have its approved source build digest; do not substitute the
digest of the served signed package. Re-sign the new canonical
catalog with the normal Store key. Verify its revision and the package digests
before publishing that seed. Do not initialize from a smaller projection.
This does not require opening the installed library or touching saves.

### Restore Store-owned icons without rebuilding games

Run **Publish** on `main` with `restore_legacy_icons` selected and no release
record. The job restores the latest successful Pages artifact, verifies its
signed catalog and package hashes, and signs a new catalog that adds only
eligible Store-owned defaults. It does not use PlatformIO, check out private
builds, or change any approval, package, cover, or listing text. A publisher
icon or an explicit removal always wins.


## Native package limits and archived sources

There is no Store per-game product quota. Signed package byte counts use the
current unsigned 32-bit wire size; a device must also support the seek range
and have enough free storage. System apps and drivers retain the separate
15,999,999-byte limit. The site has its Pages aggregate provider budget.
The signed index's schema is the string `arclet-store-v1`; it is not a byte
limit. Store builders use OpenSSL 3 for standard file-backed Ed25519
signing, keeping the published certificate/detached signature format unchanged.

Normal reviewed uploads use the existing private build checkout.
That Git provider's default per-blob intake is 100 MiB; the Store can lower
or configure it for the selected provider via `ARCLET_STORE_GIT_BLOB_LIMIT_BYTES`.
This Store-side ingestion setting does not reconfigure Network upload admission.
Keep both provider policies aligned before changing it. It is not used to
filter, list, install or verify already signed catalog artifacts. Approved
uploads above the Git source limit (100 MiB) use the immutable archive job
instead. Its exact source byte count travels separately from the immutable
release record; the Network registers the assigned run and serves only that
approved source to the pinned workload. The publisher separately records the
final signed package's digest and size. An archive request never falls back
to Git. The archive job preserves the rest of the verified catalog. Retrying
a failure requires a new Network-authorized dispatch, not GitHub's rerun.

### Pinning the immutable archive publisher

Use the immutable `publish-archived.yml` reusable workflow rather than
pinning the moving caller's `workflow_sha`. GitHub Cloud exposes the *called job's*
`job.workflow_ref` and `job.workflow_sha` to the immutable job and signed
`job_workflow_ref` / `job_workflow_sha` to Arclet Network. Ordinary
registry-only commits can then advance protected main without rotating the
workload pin. The Network verifier must use these exact simultaneously:

- Keep the registered immutable Store repository ID/name, caller
  `ostapyrih/Arclet-Store/.github/workflows/publish.yml@refs/heads/main`,
  protected branch, first dispatch attempt and exact approved review/run.
- Require `job_workflow_ref` to equal
  `ostapyrih/Arclet-Store/.github/workflows/publish-archived.yml@<full SHA>`
  and `job_workflow_sha` to equal that configured immutable commit. Do
  not accept an alias ref, a direct job, or missing/mismatched job claims in
  reusable mode. Do not silently also authorize direct mode.

Before activating a new catalog contract, make the reviewed immutable Store
commit available without dispatching publication. Prepare the canonical seed
and render a caller diff with
`python3 tools/pin_archive_workflow.py <commit> --out /tmp/publish.yml`.
The allowlist in Network must match the new callee SHA before authorized
archived dispatches resume; do not broaden the rule. While publishing is
paused, coordinate the canonical readers, signed seed, caller pin and
allowlist. Resume normal publishing and archive dispatch only after the
signed seed is available at the sole v1 path. Do not repin on normal registry
commits. Verify the release actor can still fast-forward its review-record
commit without relaxing protected-main rules.

The original GitHub dispatch carries release data; the callee accepts no
`workflow_call` inputs. It executes only the exact pinned publisher, signer
tool and action commits. The protected caller checkout supplies two JSON
registry files only. The existing private Git checkout supplies reviewed
media only. The job updates the one approved native game using the signed
catalog baseline, retaining already signed system/driver and unrelated
packages, without invoking PlatformIO. It uploads only final certified Pages
output, and the original workflow deploys exactly one successful builder.
The ordinary build loses archive OIDC permission after activation and keeps
normal, listing and icon paths.
