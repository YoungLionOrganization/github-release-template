"""Validate an allowlisted GitHub Actions Linux candidate and print a dry-run receipt."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import zipfile

from stage_apt import run


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def load_sources():
    return json.loads(Path(__file__).with_name("package-sources.json").read_text(encoding="utf-8"))


def verify_run(profile, workflow_run, run_id, source_sha, branch_head):
    require(workflow_run.get("head_repository", {}).get("id") == profile["repository_id"],
            "Run head is from a different source repository")
    require(branch_head == source_sha, "Source SHA no longer matches the approved branch head")
    expected = {
        "id": run_id,
        "head_sha": source_sha,
        "head_branch": profile["branch"],
        "path": profile["workflow"],
        "event": "workflow_dispatch",
        "status": "completed",
        "conclusion": "success",
    }
    require(all(workflow_run.get(key) == value for key, value in expected.items()),
            "Run workflow, branch, SHA or result is invalid")


def verify_archive(path, profile, source_sha):
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        require(len(entries) == len(profile["members"])
                and len({entry.filename for entry in entries}) == len(entries)
                and all(stat.S_IFMT(entry.external_attr >> 16) in {0, stat.S_IFREG}
                        and not entry.is_dir() for entry in entries)
                and all(sum(bool(re.fullmatch(pattern, entry.filename)) for entry in entries) == 1
                        for pattern in profile["members"]),
                "Artifact members differ from the safe allowlist")
        require(sum(entry.file_size for entry in entries) <= profile["max_bytes"], "Artifact expands past the size limit")
        require(all(archive.getinfo(name).file_size <= 65536 for name in ("SHA256SUMS", "BUILD-INFO.txt")),
                "Artifact metadata exceeds the size limit")
        build_info = archive.read("BUILD-INFO.txt").decode("utf-8").splitlines()
        require([line for line in build_info if line.startswith("commit=")] == [f"commit={source_sha}"],
                "Artifact build commit differs from the approved source SHA")
        expected = {entry.filename for entry in entries} - {"SHA256SUMS"}
        actual = {}
        for line in archive.read("SHA256SUMS").decode("utf-8").splitlines():
            digest, separator, member = line.partition("  ")
            require(separator and member in expected and member not in actual
                    and re.fullmatch(r"[0-9a-f]{64}", digest), "Invalid SHA256SUMS entry")
            with archive.open(member) as stream:
                require(hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                        f"Artifact checksum mismatch for {member}")
            actual[member] = digest
        require(actual.keys() == expected, "Artifact checksum manifest is incomplete")
        return actual


def api(endpoint, *extra):
    return json.loads(run("gh", "api", endpoint, *extra))


def validate_candidate(repository, profile, run_id, source_sha):
    base = f"repos/{repository}"
    ref = f"{base}/git/ref/heads/{profile['branch']}"
    metadata = api(f"{base}/actions/runs/{run_id}")
    verify_run(profile, metadata, run_id, source_sha, api(ref)["object"]["sha"])
    pages = api(f"{base}/actions/runs/{run_id}/artifacts?per_page=100", "--paginate", "--slurp")
    artifacts = [item for page in pages for item in page["artifacts"] if item.get("name") == profile["artifact"]]
    require(len(artifacts) == 1, "Expected one artifact with the approved name")
    artifact = artifacts[0]
    parent = artifact.get("workflow_run", {})
    require(not artifact.get("expired")
            and parent.get("id") == run_id
            and parent.get("head_sha") == source_sha
            and parent.get("head_repository_id") == profile["repository_id"]
            and parent.get("repository_id") == profile["repository_id"],
            "Artifact is expired or belongs to a different run or source")
    size = artifact["size_in_bytes"]
    require(isinstance(size, int) and 0 < size <= profile["max_bytes"], "Artifact ZIP exceeds the allowed size")
    digest = artifact.get("digest") or ""
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", digest), "Expected GitHub's SHA-256 artifact digest")
    with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / "artifact.zip"
        with archive.open("wb") as stream:
            run("gh", "api", "--allow-escape-sequences", f"{base}/actions/artifacts/{artifact['id']}/zip", stdout=stream)
        with archive.open("rb") as stream:
            require(archive.stat().st_size == size and "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                    "Downloaded ZIP size or digest differs from GitHub's artifact record")
        members = verify_archive(archive, profile, source_sha)
    require(api(ref)["object"]["sha"] == source_sha, "Source branch advanced during validation")
    return {
        "candidate": {"repository": repository, "source_sha": source_sha, "run_id": run_id},
        "artifact_id": artifact["id"],
        "artifact_sha256": digest,
        "member_sha256": members,
        "mode": "validate",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--source-sha", required=True)
    args = parser.parse_args()
    try:
        configuration = load_sources()
        actors = {actor.casefold() for actor in configuration["operators"]}
        require(all(os.environ.get(name, "").casefold() in actors
                    for name in ("GITHUB_ACTOR", "GITHUB_TRIGGERING_ACTOR")), "Operator is outside the allowlist")
        require(args.repository in configuration["sources"], "Source repository is outside the allowlist")
        require(args.run_id > 0 and re.fullmatch(r"[0-9a-f]{40}", args.source_sha), "Use a run ID and full source SHA")
        print(json.dumps(validate_candidate(args.repository, configuration["sources"][args.repository],
                                            args.run_id, args.source_sha), indent=2))
    except subprocess.CalledProcessError as error:
        sys.exit(f"Linux intake failed: {error.cmd[0]} exited with status {error.returncode}")
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        sys.exit(f"Linux intake failed: {error}")


if __name__ == "__main__":
    main()
