# YoungLion GitHub Release Template

A GitHub Actions starter for cross-platform CI, versioned release metadata, and verified GitHub Releases. It includes a small CMake/C++ CLI that builds and tests on Linux, Windows, and macOS, each with x64 and ARM64 targets.

| Workflow | Trigger | Result |
| --- | --- | --- |
| CI | Push, pull request, or manual run | Validates release metadata and runs tests on each target |
| Build Release Artifacts | Manual run on the configured release branch | Builds a source ZIP and per-target ZIPs, then records their sizes and SHA-256 digests |
| Publish Release | Manual run with a build run ID | Validates the candidate or publishes it through a verified GitHub Release draft |
| Platform build | Called by CI and Build Release Artifacts | Shares the platform matrix, build commands, tests, and packaging steps |

## Use this template

1. Select **Use this template** on GitHub and create your repository.
2. Replace the sample `src/` and CMake configuration with your project. Adapt the install, build, test, and package steps in `.github/workflows/platform-build.yml`. Update `releases/assets.json` whenever the published filenames or target matrix change.
3. Set the release branch, package name, version, tag, title, and GitHub publisher usernames in `releases/release.json`. Write notes in `releases/notes/<tag>.md`.
4. Create the `release` environment under **Settings → Environments**. Configure its deployment branch restrictions and required reviewers where supported by your repository and plan. Packaging types, signing, and distribution credentials depend on your project.

## Publish a release

1. Push the release commit to the configured release branch and wait for its push-triggered **CI** run to pass.
2. Manually run **Build Release Artifacts** on that branch. Copy the numeric ID from the successful run's URL.
3. Run **Publish Release** with that build run ID and the default `validate` mode.
4. When ready to publish, run **Publish Release** with the same ID and `publish` mode. An authorized publisher must start the run. Complete the environment approval if required.

Publication checks that the branch head still matches the validated commit. It uploads the allowlisted packages to a draft and checks their names, sizes, and SHA-256 digests before making the release public.

If the branch advances, rerun CI and build artifacts for the new head. If an interrupted publication left a draft, inspect the draft and its tag before retrying. Remove only the failed attempt's draft and resolve any conflicting tag. Use a new version for changes to a published release.

## Repository layout

| Path | Purpose |
| --- | --- |
| `.github/workflows/` | CI, reusable platform builds, artifact aggregation, and publication |
| `releases/release.json` | Version, tag, title, branch, notes path, prerelease flag, and publishers |
| `releases/assets.json` | Exact allowlist for public asset filenames |
| `releases/notes/` | Versioned Markdown release notes |
| `releases/release.py` | Metadata, candidate, and publication checks |

To offer a copy of this repository as a GitHub template, enable **Settings → General → Template repository**. Organizations can also publish individual starter workflows in a `.github` repository under `workflow-templates/`. Those starters require the release metadata and scripts to be added to the target repository separately.

The [LeoMiniGames release operator guide](https://github.com/YoungLionOrganization/LeoMiniGames/blob/main/docs/GITHUB_RELEASES.md) describes the workflow this template is based on.

## License

The template and sample are available under the [MIT License](LICENSE). Keep the copyright and license notices when redistributing copies or substantial portions. The included CMake packaging step ships the license with the example executable.

## Linux package architecture checks

The composite action at `.github/actions/linux-package-validation` accepts a
single package path, its format, and the expected Linux architecture
(`x86_64` or `aarch64`). For ZIP, TAR.GZ, and TAR.ZST, pass the exact member
path of the 64-bit Linux executable as `archive-executable`. For AppImage,
the action checks the type 2 marker and embedded ELF architecture. For DEB,
RPM, Arch, and APK v2, it checks the architecture recorded inside the package.
DEB needs `dpkg-deb`, RPM needs `rpm`, Arch needs `bsdtar`, and TAR.ZST needs
`zstd`. The other formats need Python 3 only.

Call this action from a build job before uploading artifacts. Cross-repository
callers should pin the action to a verified commit SHA. Keep application smoke
tests and signing or repository verification in their respective jobs. No
publication credentials are needed for the architecture check.

## Stage a signed APT snapshot locally

Run `python3 releases/stage_apt.py --help` for the staging interface.
The tool requires Python 3.11+, `dpkg-dev`, `apt-utils`, GnuPG, and
`gpgv`. Supply a complete pool of standard-named `.deb` files, including
any versions you want to retain, and use a new output directory. Use a
separate suite per distribution release and channel. The snapshot contains
a `main` component with amd64 and arm64 indexes and includes architecture-independent
packages in each index. Package build and installation tests remain specific
to the target distribution.

Pass the full signing fingerprint and an isolated GnuPG home with the
corresponding key available to its agent. For a dry-run, create a temporary
test key. The tool exports the matching public key to a temporary keyring
and verifies both signed metadata forms before returning the snapshot.
It writes only package files and public repository metadata to the output.

For a future object-store publisher, upload immutable pool objects and
`by-hash` indexes before switching the signed `InRelease` clients use. Retain
previous hash paths and pool objects while older signed metadata can still
be cached. Use generation-specific backups to recover the previous signed
metadata. The staging command makes no network calls and does not update
the live package repository.

### Review the R2 upload order

Run `python3 releases/plan_apt_publish.py --help` to generate a JSON
dry-run from an APT snapshot. Provide the approved APT public keyring,
the distribution namespace (for example, `debian-13`), and the signed suite
name. The plan validates `InRelease`, the advertised SHA-256 and SHA-512
index hashes, their by-hash copies, and the DEB digests before producing
any upload instructions.

The upload plan targets APT clients that use signed `InRelease` and by-hash
indexes. It creates immutable objects first and lists a single conditional
`InRelease` update last. Unversioned package indexes and the detached
signature remain available in the local snapshot.

Run `python3 releases/apply_apt_publish.py --help` for the guarded R2
executor. It requires boto3 with conditional PutObject support and supplies
`R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY` from the process environment.
Use a sealed, prevalidated snapshot, the approved public keyring, and the
current `InRelease` digest. For a new repository use `--expected-current absent`.
Check the endpoint, bucket, distribution namespace and suite before passing
`--apply`. Use the same arguments after a network interruption. Identical
immutable objects are verified and reused.

The executor preserves previous package digests, verifies existing indexed
objects, backs up signed heads by SHA-256, and checks the active head after
a conditional write. To restore a previously archived head, pass its
digest through `--rollback-to` and the currently active digest through
`--expected-current`. The executor verifies the archived signature and
all referenced packages and by-hash indexes before switching the head.
Use an isolated bucket for the integration test before any live use.
[R2 conditional operations](https://developers.cloudflare.com/r2/api/s3/conditional-operations/)

## Stage a signed Pacman snapshot locally

Run `python3 releases/stage_pacman.py --help` with Python 3, `bsdtar`,
`repo-add`, GnuPG, and `gpgv`. Supply one architecture's complete unsigned
`.pkg.tar.zst` pool and a new output directory. The command checks the
embedded metadata, adds detached signatures to each package, and verifies
the signed package database and file index. Previous versions stay in the
snapshot. The Pacman database lists the latest version of each package.

The generated `.db`, `.files`, and their signatures are regular files.
Publish package objects first. A live publisher needs a strategy for
switching the database and its detached signature together or for keeping
clients on a previous generation during the switch. The staging command
uses a local keyring and keeps the key out of the snapshot.

## Stage a signed RPM snapshot locally

Run `python3 releases/stage_rpm.py --help` with RPM 6, `createrepo_c`,
GnuPG, and `gpgv`. Supply a complete pool of RPM v4 binary packages for
one target architecture. The tool accepts noarch packages alongside
the target's architecture. Sign with a GnuPG key supported by the target
distribution's RPM client.

Use the original signed files from the previous snapshot to preserve
their bytes. The tool signs unsigned packages, retains packages already
signed by the supplied key, and rejects invalid signatures. It verifies
each RPM in an isolated key database and checks the detached signature
for the new `repodata/repomd.xml`. The snapshot uses checksum-named gzip
metadata and contains both old and new versions supplied in the pool.

Verify package and metadata signatures through the intended distribution's
package manager before release. The staging command creates public files on
disk. [RPM signing reference](https://rpm.org/docs/6.0.x/man/rpmsign.1)

## Stage a signed APK v2 index locally

Run `python3 releases/stage_apk.py --help` on Alpine 3.23 with Python,
`apk`, `abuild-sign`, and OpenSSL. Supply one architecture's complete pool
of APK v2 files already signed by the approved RSA key. Pass the public
key with its original `.rsa.pub` filename and its SHA-256 DER SubjectPublicKeyInfo
fingerprint. Keep the index signing key in the protected publishing
environment. A separate package-signing step supplies the trusted APKs.

The stager verifies each package with the approved public key, rejects
unexpected architecture or filenames, and signs and verifies APKINDEX
with RSA256. It preserves the bytes of existing packages and places the
index beside them under the target architecture directory.

Use separate snapshots for Alpine and each NuraOS ABI. The local test
covers sync, installation, upgrade, and removal using the Alpine client.
The release operator must also verify the NuraOS device ABI and runtime.

## Verify a Linux distribution candidate centrally

Run **Verify Linux distribution candidate** in the central repository.
Dispatch this workflow in the central repository for every source. GitHub
serializes the central runs with a single concurrency group and keeps up
to 100 pending requests. Check the dispatch result and resubmit if that
queue is full. [GitHub Actions concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)

The first source profile in `releases/package-sources.json` allows the
Calendar ARM64 APK artifact built against Alpine 3.23. The workflow
validates the operator, repository ID, workflow path, exact main-branch
head, successful run, GitHub ZIP digest, allowlisted members, and internal
checksums. The receipt records the GitHub artifact and the validated
payload digests. Producer code and archived files are never executed.
Extend the allowlist only after checking the source's artifact contract.

The job requests read-only Actions and contents permissions. If GitHub's
default job token cannot read the source artifact, configure the optional
`LINUX_CANDIDATE_READ_TOKEN` with Actions and contents read access limited
to the approved source repositories. This workflow only creates a receipt.
It does not fetch production signing secrets or write to the package bucket.

## Stage a signed Flatpak snapshot locally

Use `python3 releases/stage_flatpak.py --help` with OSTree, Flatpak, and
GnuPG. Pass a trusted local build repository and repeat `--ref` for every
app and runtime ref to retain. Keep application IDs, branches, and
architectures the same as those already used by the producers.

The stager copies the selected refs and their parent commits into a new
archive repository. It preserves signatures made by the approved key,
signs the remaining commits, and generates and verifies the signed
summary. It checks the resulting remote using an isolated verifier.
The repository layout retains signed history for the selected refs.
Application bundles and Flathub submissions have separate build and
approval steps.

## Run the isolated APT pilot

The **Isolated APT R2 pilot** workflow rehearses the signed publish, retry and
rollback against a temporary HTTP server in pull requests. It uses clean
Debian 13 clients and verifies the InRelease digest and installed version.
It saves the resulting SHA-256 evidence as a workflow artifact.

The R2 run is manually dispatched from the central repository's default
branch with `write-test-bucket` enabled. Configure the protected
`apt-r2-pilot` environment with these test settings:

| Kind | Name | Value |
| --- | --- | --- |
| Variable | `APT_PILOT_R2_BUCKET` | Existing separate R2 test bucket |
| Variable | `APT_PILOT_R2_ENDPOINT` | S3 HTTPS endpoint for the test bucket |
| Variable | `APT_PILOT_R2_READ_URL` | HTTPS base URL serving objects from the test bucket to Debian |
| Secret | `APT_PILOT_R2_ACCESS_KEY_ID` | S3 access key restricted to the test bucket |
| Secret | `APT_PILOT_R2_SECRET_ACCESS_KEY` | Corresponding S3 secret |

The workflow uses a fresh namespace and an ephemeral signing key per run.
The interruption is injected after v2 objects upload and before the
conditional InRelease write. The retry uses the same signed v2 snapshot.
Rollback reinstates the signed v1 metadata. Both package versions remain
available in the pilot object pool for evidence. Use the test workflow's
result to review the separate Calendar DEB integration before preparing a
release.
