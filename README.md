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

For a full local publish, maintainers also need the firmware toolchain
(see [Publish](.github/workflows/publish.yml)), the private builds checkout
and a development key. Use a disposable output directory: the publisher
**replaces** its contents. A console built with `ARCLET_DEV_MODE=1` trusts
the matching local development key.

```sh
(cd ../Arclet && if test -f toolchain.lock.json || test -f vendor/arclet-toolchain.lock.json; then ./arclet bootstrap-toolchain; fi)
python3 ../Arclet/os/tools/arckeys.py dev
python3 tools/publish.py --arclet ../Arclet --out site --key ../Arclet/keys/dev.key --builds ../Arclet-Builds
cd site && python3 -m http.server 8000
```

For a development client that supports the legacy URL override, enter
`#http://<computer-IP>:8000/catalog.json` on its serial console. Serving the
files locally does not redirect v1 package URLs: use `--base-url` with an
HTTPS Store root for an independent v1 deployment.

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

### Transition and preserving published builds

Keep `catalog_mode: dual` until the Network registry, website and supported
firmware can all read v1. Older firmware that only knows `catalog.json` loses
Store access at the cutover; installed games and saves remain unchanged.

1. Verify and record the current public v1 revision. On main, set
   `catalog_mode: v1-only` and set `catalog_replay_revision` to that exact
   verified revision in the same commit, **without** `[skip ci]`. The
   unchanged Pages workflow runs on this push. Wait for it before any further
   push or reviewed-release dispatch; the workflow checks out the latest main.
2. With the pin set, the publisher restores the current signed Pages revision
   and checks every listed package hash. It refuses to deploy if the verified
   revision differs from the pin. It writes only the signed v1 site: no build
   or signing key is read by this mode, and no catalog byte, review ID, or
   archive is modified. After checking Pages and the legacy endpoint 404s,
   remove only `catalog_replay_revision` in a `[skip ci]` commit. Keep
   `catalog_mode: v1-only` so future publishes are normal v1-only releases.
   The unchanged CI may still prepare its ordinary toolchain and secrets.
3. Full and listing-only publishes restore the durable, signed Pages snapshot.
   A full publish reuses the already published package and metadata for each
   matching review ID and build digest. Only a new approved build is read
   from private storage and must target game SDK 0.1.6. Database-enabled
   builds require OS floor 0.1.43 or newer. No retired SDK is needed to publish
   or edit an existing listing. Roll out this gate only after the immutable
   SDK 0.1.6 release and matching developer tools are available; no existing
   package, signature, review ID or catalog replay is rewritten.
4. An unavailable or inconsistent signed baseline fails closed; the current
   site remains live. Recover with a verified signed Pages tar using
   `--published-base` (full or catalog-only) or `--listing-base` (listing-only).
   Restore the last verified deployment to roll back, rather than introducing
   a client fallback. Never replace a missing prior package with a rebuild.

Archives are verified the same way as live Pages: index, pages, details, system
bundle, revision, signed metadata and package digests. The existing listing
workflow still downloads its last successful Pages artifact before calling this
tool, so an expired artifact requires a fresh successful Store deployment
before retrying a listing-only dispatch.

### Restore Store-owned icons without rebuilding games

Run **Publish** on `main` with `restore_legacy_icons` selected and no release
record. The job restores the latest successful Pages artifact, verifies its
signed catalog and package hashes, and signs a new catalog that adds only
eligible Store-owned defaults. It does not use PlatformIO, check out private
builds, or change any approval, package, cover, or listing text. A publisher
icon or an explicit removal always wins.


## Optional v2 signed catalog

The existing v1 site remains the default. In a coordinated rollout,
`"catalog_v2": true` in `store.json` adds `/v2/index.json` with
`format: 2` and independently signed, versioned pages/details/system bundle.
The v1 index remains a genuine v1 catalog; it excludes a whole game if its main
package or any architecture package exceeds 15,999,999 bytes. This keeps older
consoles from rejecting the entire page without misstating any asset size.
System apps and drivers keep the old size ceiling. A v2 game's final signed
package, including the Store envelope, may be at most 134,217,728 bytes.

Both catalogs refer to the same finalized assets. Once v2 exists, subsequent
full, listing-only and icon-only builds start from its verified deployed
revision and verify the corresponding v1 projection. A genuinely absent
v2 index permits importing the old v1 baseline once; an invalid v2 signature,
missing v2 child or disagreeing v1 projection stops the republish. Output
continues to use the Pages Actions artifact (not checked-in .arc files) and is
rejected over a 950,000,000-byte aggregate site budget.

This does not unlock large Developer Console submissions. Ordinary dispatches
still read private Git packages. The optional archived source path is only for
approved packages above 100 MiB stored privately in Arclet Network:

1. Enable the Network workload-only route first, for the immutable Store repo
   ID and the exact trusted `publish.yml` workflow commit on protected
   `main`. Keep the endpoint disabled until those pins are configured.
2. Set the Store repository variable `ARCLET_STORE_SOURCE_ORIGIN` to
   `https://arclet.ostapyrih.com` and explicitly enable `catalog_v2` in
   `store.json`. The client accepts only that HTTPS origin. It never uses a
   source URL supplied by a developer or entered in the reviewed release.
3. After Network has durable approved dispatch metadata, it may dispatch
   `publish.yml` with the usual immutable review JSON and separate
   `archived_source_bytes` equal to the exact verified original byte count.
   Network must register the GitHub-assigned run ID. Missing byte count keeps
   the existing Git path. An archive request never falls back to Git.
4. The build obtains a short-lived GitHub Actions OIDC token for audience
   `arclet-store-builds`, and uses it only for
   `GET /api/v1/internal/store-builds/{review}/{game}/{source_sha512}`.
   Network authorizes the signed workload and checks the exact active
   approved review and run. The publisher rejects redirects, length or digest
   mismatches, bad signature envelopes or large inputs not backed by valid
   streamed resources. Private bytes stage in temporary
   storage, not in Git, a workflow source artifact or the public Pages output.
   Store signing and catalog signatures remain unchanged. The catalog records
   the finalized package's own digest and exact size, separately from the
   original approved source hash. The existing private checkout still
   supplies the reviewed game images.

The website and Network publication reconciliation need signed v2 discovery
before opening submissions/dispatch for large games absent from v1. A manual
dispatch is not a substitute for Network approval and run registration.
The direct workflow's `workflow_sha` is the run's source Git commit, not
the hash of its YAML file: update the Network pin before the next archive
dispatch when main advances, including a registry-only commit from the
publisher itself. A future stable reusable-workflow pin may remove this
operational requirement. If an archive build fails, retry from Network as a
new authorized dispatch; GitHub's "Re-run jobs" keeps the run ID and is not
authorized.

### Unattended archive publishing with an immutable reusable job (not enabled)

Prefer the optional `publish-archived.yml` reusable workflow over pinning the
moving caller's `workflow_sha`. GitHub Cloud exposes the *called job's*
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

Use a separately reviewed immutable Store commit containing the reusable
workflow, publisher code and `"catalog_v2": true`. After that commit is
available on GitHub (it need not be the latest main), render a caller patch
using `python3 tools/pin_archive_workflow.py <commit> --out /tmp/publish.yml`.
Review it before replacing the caller and configure Network with the same
callee SHA. There is deliberately **no active caller or placeholder SHA** in
the initial change. The tool requires a real local commit with the expected
files and the explicit v2 opt-in. Repeat this two-commit rollout to upgrade the
trusted reusable code itself; do not repin on normal registry commits.
Before enabling, verify the existing release actor can fast-forward its
review-record commit under the protected branch's rules; do not relax branch
protection to make this work.

The original GitHub dispatch carries release data; the callee accepts no
`workflow_call` inputs. It executes only the exact pinned publisher, signer
tool and action commits. The protected caller checkout supplies two JSON
registry files only. The existing private Git checkout supplies reviewed
media only. The job updates the one approved native game using the signed
catalog baseline, retaining already signed system/driver and unrelated
packages, without invoking PlatformIO. It uploads only final certified Pages
output, and the original workflow deploys exactly one successful builder.
The ordinary build loses archive OIDC permission after activation and keeps
legacy, listing and icon paths.
