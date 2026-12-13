"""Offline contract tests for metadata-only package publication."""
import unittest
from package_index import manifest, version

REPO = "YoungLionOrganization/Example"
TAG = "v1.2.3"
RELEASE = {"tag_name": TAG, "draft": False, "prerelease": False, "published_at": "2026-12-08T12:00:00Z"}
ASSET = {"name": "example.zip", "size": 123, "digest": "sha256:" + "a" * 64,
         "state": "uploaded", "browser_download_url": f"https://github.com/{REPO}/releases/download/{TAG}/example.zip"}


class IndexTests(unittest.TestCase):
    def test_asset_keeps_original_identity(self):
        result = manifest(REPO, TAG, RELEASE, [ASSET], "b" * 40)
        self.assertEqual(result["files"][0], {"name": "example.zip", "size": 123, "sha256": "a" * 64,
                         "url": ASSET["browser_download_url"], "provider": "github"})

    def test_accepts_only_full_git_object_ids(self):
        for size in (40, 64):
            commit = "a" * size
            self.assertEqual(manifest(REPO, TAG, RELEASE, [ASSET], commit)["release_commit"], commit)
        for commit in ("a" * 39, "a" * 41, "a" * 63, "a" * 65, "z" * 64):
            with self.assertRaisesRegex(ValueError, "Invalid release commit"):
                manifest(REPO, TAG, RELEASE, [ASSET], commit)

    def test_rejects_unverified_or_misrouted_assets(self):
        for patch in ({"digest": None}, {"size": 0}, {"state": "new"}, {"name": "../file"},
                      {"browser_download_url": "https://other.example/example.zip"}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                manifest(REPO, TAG, RELEASE, [{**ASSET, **patch}], "b" * 40)

    def test_duplicate_and_prerelease_rejected(self):
        with self.assertRaises(ValueError):
            manifest(REPO, TAG, RELEASE, [ASSET, ASSET], "b" * 40)
        with self.assertRaises(ValueError):
            manifest(REPO, TAG, {**RELEASE, "prerelease": True}, [ASSET], "b" * 40)

    def test_numeric_versions(self):
        self.assertGreater(version("v1.10.0"), version("v1.9.9"))
        with self.assertRaises(ValueError):
            version("v1.0.0-rc1")


if __name__ == "__main__":
    unittest.main()
