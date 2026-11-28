"""Validate, collect and publish the GitHub release candidate."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

RELEASES = Path(__file__).resolve().parent
MANIFEST = "manifest.json"
CI_WORKFLOW = "ci.yml"
BUILD_WORKFLOW = "build-artifacts.yml"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load_metadata():
    meta = json.loads((RELEASES / "release.json").read_text(encoding="utf-8"))
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,49}", meta["name"]), "Invalid package name")
    require(re.fullmatch(r"(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}", meta["version"]), "Expected MAJOR.MINOR.PATCH")
    tag_pattern = r"v" + re.escape(meta["version"]) + r"(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?"
    require(re.fullmatch(tag_pattern, meta["tag"]), "Tag must match the release version")
    require(isinstance(meta["prerelease"], bool), "prerelease must be a boolean")
    require(meta["prerelease"] == ("-" in meta["tag"]), "Tag and prerelease flag disagree")
    require(isinstance(meta["title"], str) and meta["title"].strip(), "Release title is required")
    command("git", "check-ref-format", "--branch", meta["branch"])

    require(meta["notes"] == f"notes/{meta['tag']}.md", "Use the versioned notes path")
    notes = RELEASES / meta["notes"]
    require(notes.is_file() and notes.read_text(encoding="utf-8").strip(), "Release notes are empty or missing")
    publishers = meta["publishers"]
    require(isinstance(publishers, list), "publishers must be a list")
    for login in publishers:
        require(isinstance(login, str) and re.fullmatch(r"[a-zA-Z0-9-]{1,39}", login), "Invalid GitHub publisher")

    filenames = json.loads((RELEASES / "assets.json").read_text(encoding="utf-8"))
    require(isinstance(filenames, list) and filenames, "Asset allowlist must be a nonempty list")
    assets = set()
    for template in filenames:
        name = template.format(name=meta["name"], tag=meta["tag"])
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", name), f"Unsafe asset filename: {name}")
        require(name not in assets and name != MANIFEST, f"Duplicate or reserved asset name: {name}")
        assets.add(name)
    return meta, notes, assets


def command(*args, allow_missing=False):
    result = subprocess.run(args, check=False, text=True, capture_output=True)
    if allow_missing and result.returncode and re.search(r"\bHTTP 404\b", result.stderr):
        return None
    if result.returncode:
        raise ValueError(f"{args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def api(endpoint, *args, allow_missing=False):
    result = command("gh", "api", endpoint, *args, allow_missing=allow_missing)
    return json.loads(result) if result is not None else None


def candidate_sha():
    sha = os.environ["GITHUB_SHA"]
    require(re.fullmatch(r"[0-9a-f]{40}", sha), "Full candidate SHA is required")
    require(command("git", "rev-parse", "HEAD").strip() == sha, "Checkout SHA differs from candidate")
    return sha


def check_branch(meta):
    require(os.environ.get("GITHUB_REF") == f"refs/heads/{meta['branch']}", "Dispatch from the configured release branch")


def inspect_asset(path):
    require(path.is_file() and not path.is_symlink(), f"Expected a regular asset: {path}")
    size = path.stat().st_size
    require(size > 0, f"Empty release asset: {path.name}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return {"name": path.name, "size": size, "sha256": digest.hexdigest()}


def collect(incoming, output, expected):
    sha = candidate_sha()
    items = {}
    for path in sorted(incoming.rglob("*")):
        if path.is_dir() and not path.is_symlink():
            continue
        require(path.name in expected and path.name not in items, f"Unexpected or duplicate asset: {path.name}")
        items[path.name] = (path, inspect_asset(path))
    require(set(items) == expected, f"Missing release assets: {sorted(expected - items.keys())}")
    output.mkdir()
    for path, _ in items.values():
        shutil.copyfile(path, output / path.name)
    manifest = {"source_sha": sha, "assets": [items[name][1] for name in sorted(expected)]}
    (output / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def verify_candidate(directory, sha, expected):
    require({path.name for path in directory.iterdir()} == expected | {MANIFEST}, "Downloaded asset set differs from the allowlist")
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    require(manifest["source_sha"] == sha, "Artifact came from a different commit")
    actual = [inspect_asset(directory / name) for name in sorted(expected)]
    require(manifest["assets"] == actual, "Downloaded asset size or SHA-256 mismatch")
    return actual


def verify_runs(repo, branch, sha, run_id):
    require(re.fullmatch(r"[1-9][0-9]*", run_id), "Build run ID must be numeric")
    build = api(f"{repo}/actions/runs/{run_id}")
    expected = {
        "path": f".github/workflows/{BUILD_WORKFLOW}",
        "head_sha": sha,
        "head_branch": branch,
        "event": "workflow_dispatch",
        "conclusion": "success",
        "status": "completed",
    }
    require(all(build.get(key) == value for key, value in expected.items()), "Build run has the wrong workflow, branch, SHA or result")
    runs = api(
        f"{repo}/actions/workflows/{CI_WORKFLOW}/runs",
        "-X", "GET", "-f", f"head_sha={sha}", "-f", f"branch={branch}", "-f", "status=success", "-f", "event=push",
    )["workflow_runs"]
    require(
        any(
            run["head_sha"] == sha
            and run["head_branch"] == branch
            and run["event"] == "push"
            and run["conclusion"] == "success"
            for run in runs
        ),
        "A successful push CI run for this exact commit is required",
    )


def verify_head_and_duplicates(repo, branch, tag, sha):
    branch_ref = api(f"{repo}/git/ref/heads/{branch}")
    require(branch_ref["object"]["sha"] == sha, "Release branch advanced. Rebuild the new candidate.")
    require(api(f"{repo}/git/ref/tags/{tag}", allow_missing=True) is None, f"Tag already exists: {tag}")
    require(api(f"{repo}/releases/tags/{tag}", allow_missing=True) is None, f"Release already exists: {tag}")
    pages = api(f"{repo}/releases?per_page=100", "--paginate", "--slurp")
    require(not any(item["tag_name"] == tag for page in pages for item in page), f"Release or draft already exists: {tag}")


def verify_actor(meta):
    allowed = {login.casefold() for login in meta["publishers"]}
    for variable in ("GITHUB_ACTOR", "GITHUB_TRIGGERING_ACTOR"):
        actor = os.environ.get(variable, "")
        require(actor.casefold() in allowed, f"Publisher is not authorized: {actor}")


def preflight(meta, assets, directory):
    check_branch(meta)
    sha = candidate_sha()
    run_id = os.environ["BUILD_RUN_ID"]
    repository = os.environ["GITHUB_REPOSITORY"]
    repo_api = f"repos/{repository}"
    if os.environ["RELEASE_MODE"] == "publish":
        verify_actor(meta)
    verify_head_and_duplicates(repo_api, meta["branch"], meta["tag"], sha)
    verify_runs(repo_api, meta["branch"], sha, run_id)
    directory.mkdir()
    command("gh", "run", "download", run_id, "--repo", repository, "--name", "release-assets", "--dir", str(directory))
    return sha, verify_candidate(directory, sha, assets)


def publish(meta, notes, assets, directory):
    require(os.environ["RELEASE_MODE"] == "publish", "Explicit publish mode is required")
    sha, manifest = preflight(meta, assets, directory)
    repository = os.environ["GITHUB_REPOSITORY"]
    repo_api = f"repos/{repository}"
    tag = meta["tag"]
    verify_head_and_duplicates(repo_api, meta["branch"], tag, sha)
    draft = api(
        f"{repo_api}/releases", "-X", "POST",
        "-f", f"tag_name={tag}", "-f", f"target_commitish={sha}",
        "-f", f"name={meta['title']}", "-f", f"body={notes.read_text(encoding='utf-8')}",
        "-F", "draft=true", "-F", f"prerelease={str(meta['prerelease']).lower()}",
    )
    release_path = f"{repo_api}/releases/{draft['id']}"
    print(f"Created reviewable draft: {draft['html_url']}", flush=True)
    command("gh", "release", "upload", tag, "--repo", repository, *(str(directory / name) for name in sorted(assets)))
    pages = api(f"{release_path}/assets?per_page=100", "--paginate", "--slurp")
    expected = [(item["name"], item["size"], "sha256:" + item["sha256"], "uploaded") for item in manifest]
    actual = [(item["name"], item["size"], item.get("digest"), item["state"]) for page in pages for item in page]
    require(sorted(actual, key=lambda item: item[0]) == expected, "Draft asset details differ from the validated candidate")
    branch_ref = api(f"{repo_api}/git/ref/heads/{meta['branch']}")
    require(branch_ref["object"]["sha"] == sha, "Release branch advanced during upload")
    tag_ref = api(f"{repo_api}/git/ref/tags/{tag}", allow_missing=True)
    require(tag_ref is None or tag_ref["object"]["sha"] == sha, "Release tag points at a different commit")
    published = api(release_path, "-X", "PATCH", "-F", "draft=false")
    require(not published["draft"], "GitHub still reports a draft")
    print(published["html_url"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    sub.add_parser("metadata").add_argument("--check-branch", action="store_true")
    collect_parser = sub.add_parser("collect")
    collect_parser.add_argument("incoming", type=Path)
    collect_parser.add_argument("directory", type=Path)
    for operation in ("preflight", "publish"):
        sub.add_parser(operation).add_argument("directory", type=Path)
    args = parser.parse_args()
    meta, notes, assets = load_metadata()
    match args.operation:
        case "metadata":
            if args.check_branch:
                check_branch(meta)
                candidate_sha()
            print(f"prefix={meta['name']}-{meta['tag']}")
        case "collect":
            collect(args.incoming, args.directory, assets)
        case "preflight":
            sha, manifest = preflight(meta, assets, args.directory)
            print(f"Validated {len(manifest)} assets for {sha}")
        case "publish":
            publish(meta, notes, assets, args.directory)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"Release blocked: {error}")
