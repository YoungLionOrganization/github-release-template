"""Publish a small immutable index of verified public GitHub Release assets.

No binary is downloaded or uploaded. Native package repositories are separate.
"""
import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote


def command(*args):
    return subprocess.check_output(args, text=True)


def api(path, *args):
    return json.loads(command("gh", "api", path, *args))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def manifest(repository, tag, release, assets, commit):
    require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository), "Invalid repository")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", tag), "Invalid tag")
    require(release["tag_name"] == tag and not release["draft"] and not release["prerelease"]
            and release["published_at"], "Expected published stable release")
    require(re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit), "Invalid release commit")
    require(0 < len(assets) <= 1000, "Unexpected release asset count")
    seen = set()
    files = []
    for item in sorted(assets, key=lambda a: a["name"]):
        name = item["name"]
        require(re.fullmatch(r"[A-Za-z0-9._+-]{1,200}", name) and name not in {".", ".."}
                and name not in seen, "Unsafe or duplicate asset name")
        seen.add(name)
        digest = item.get("digest") or ""
        require(item["state"] == "uploaded" and type(item["size"]) is int and item["size"] > 0
                and re.fullmatch(r"sha256:[0-9a-f]{64}", digest), f"Unverified asset: {name}")
        url = f"https://github.com/{repository}/releases/download/{quote(tag, safe='')}/{quote(name, safe='')}"
        require(item["browser_download_url"] == url, f"Unexpected download URL: {name}")
        files.append({"name": name, "size": item["size"], "sha256": digest[7:],
                      "url": url, "provider": "github"})
    return {"schema": 1, "repository": repository, "tag": tag, "release_commit": commit,
            "published_at": release["published_at"], "files": files}


def publish(data, path):
    endpoint = os.environ["R2_ENDPOINT"]
    bucket = os.environ["R2_BUCKET_NAME"]
    require(re.fullmatch(r"https://[0-9a-f]{32}(?:\.[a-z]+)?\.r2\.cloudflarestorage\.com", endpoint),
            "Invalid R2 endpoint")
    require(bucket == "younglion-packages", "Unexpected bucket")
    key = f"store/catalog/{data['repository'].lower()}/releases/{data['tag']}.json"
    base = ["aws", "s3api"]
    opts = ["--endpoint-url", endpoint, "--bucket", bucket, "--key", key]
    result = subprocess.run(base + ["put-object"] + opts + ["--body", str(path),
                            "--if-none-match", "*", "--content-type", "application/json",
                            "--cache-control", "public,max-age=31536000,immutable"],
                            capture_output=True, text=True)
    if result.returncode:
        require(re.search(r"\((?:412|PreconditionFailed)\)", result.stderr), "R2 manifest upload failed")
        with tempfile.TemporaryDirectory() as directory:
            previous = Path(directory) / "previous.json"
            command(*(base + ["get-object"] + opts + [str(previous)]))
            require(previous.read_bytes() == path.read_bytes(), "Existing release index differs")
    print(f"Published {key}")
    # Non-semver component tags keep immutable per-tag indexes only.
    if re.fullmatch(r"v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", data["tag"]):
        publish_latest(base, opts[:-2], data, path)


def version(tag):
    require(re.fullmatch(r"v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", tag), "Invalid version")
    return tuple(int(part) for part in tag[1:].split("."))


def publish_latest(base, common, data, path):
    key = f"store/catalog/{data['repository'].lower()}/latest.json"
    opts = common + ["--key", key]
    with tempfile.TemporaryDirectory() as directory:
        previous = Path(directory) / "previous.json"
        result = subprocess.run(base + ["get-object"] + opts + [str(previous)],
                                capture_output=True, text=True)
        if result.returncode:
            require(re.search(r"\((?:404|NotFound|NoSuchKey)\)", result.stderr), "Cannot read latest index")
            condition = ["--if-none-match", "*"]
        else:
            current = json.loads(result.stdout)
            old = json.loads(previous.read_text(encoding="utf-8"))
            require(old.get("schema") == 1 and old.get("repository") == data["repository"],
                    "Unexpected latest index")
            if version(old["tag"]) > version(data["tag"]):
                print("Latest index already points to a newer release")
                return
            if version(old["tag"]) == version(data["tag"]):
                require(previous.read_bytes() == path.read_bytes(), "Latest release identity differs")
                return
            condition = ["--if-match", current["ETag"]]
        result = subprocess.run(base + ["put-object"] + opts + ["--body", str(path)] +
                                condition + ["--content-type", "application/json",
                                             "--cache-control", "no-cache"],
                                capture_output=True, text=True)
        require(result.returncode == 0, "Latest index changed concurrently or upload failed; retry")
        print(f"Published {key}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--output", type=Path, default=Path("package-index.json"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo), "Invalid repository")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", args.tag), "Invalid tag")
    endpoint = f"repos/{repo}"
    require(not api(endpoint)["private"], "Private release assets cannot be publicly indexed")
    release = api(f"{endpoint}/releases/tags/{quote(args.tag, safe='')}")
    pages = api(f"{endpoint}/releases/{release['id']}/assets?per_page=100", "--paginate", "--slurp")
    commit = api(f"{endpoint}/commits/{quote(args.tag, safe='')}")["sha"]
    data = manifest(repo, args.tag, release, [a for page in pages for a in page], commit)
    args.output.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    require(args.output.stat().st_size <= 524288, "Index is too large")
    if args.publish:
        publish(data, args.output)


if __name__ == "__main__":
    main()
