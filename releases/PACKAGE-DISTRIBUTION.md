# Hybrid package distribution

GitHub Releases is the canonical binary origin for public releases. R2 is reserved for metadata, signed native package repositories, and private objects that require R2. Do not mirror complete release archives to both providers.

The reusable workflow `.github/workflows/package-index.yml` verifies the published stable release, resolved commit, asset URLs, asset sizes, SHA-256 digests and upload state using GitHub's API. It never downloads binary assets. Its default mode is read-only. In publish mode it writes immutable indexes under `store/catalog/<owner>/<repo>/releases/<tag>.json` and a compare-and-swap, non-downgrading `latest.json` for simple stable semantic-version tags.

Configure R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY as secrets; R2_ENDPOINT and R2_BUCKET_NAME as variables. Limit the credentials to the package bucket. Use `PACKAGE_INDEX_ENABLED=true` only after validating the catalog consumer and release workflow. Publication with GITHUB_TOKEN does not necessarily trigger a separate release event: invoke the index workflow explicitly after successful publication or run its manual dispatch.

Native APT/RPM/Pacman/APK/Flatpak repositories must retain signed indexes and all referenced objects. No lifecycle rules or cleanup should delete objects referenced by repository snapshots. Existing R2 release URLs remain untouched until a redirect or replacement has been verified. Deletion is a separate migration with dry-run inventory, matching remote digest and size, reference verification, and rollback.

Release indexes are not a replacement for package signatures or supply-chain attestations. No tags or GitHub releases are created by this workflow.
