"""Generate a dry-run R2 upload plan from a trusted signed APT snapshot."""

import argparse
from email.parser import Parser
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from stage_apt import ARCHITECTURES, PATH_COMPONENT, run


def regular_file(root, relative):
    parts = relative.split("/")
    if not all(PATH_COMPONENT.fullmatch(part) for part in parts):
        raise ValueError(f"Unsafe snapshot path: {relative}")
    path = root
    for part in parts:
        path /= part
        if path.is_symlink():
            raise ValueError(f"Unexpected symbolic link: {relative}")
    if not path.is_file():
        raise ValueError(f"Missing regular snapshot file: {relative}")
    return path


def field(record, name):
    values = record.get_all(name, [])
    if len(values) != 1:
        raise ValueError(f"Expected exactly one signed {name} field")
    return values[0]


def describe(root, relative, prefix, phase, precondition):
    path = regular_file(root, relative)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "path": relative,
        "key": f"{prefix}/{relative}",
        "size": path.stat().st_size,
        "sha256": digest,
        "phase": phase,
        "precondition": precondition,
        "cache_control": "public, max-age=31536000, immutable" if phase == "immutable" else "no-cache, max-age=0",
    }


def immutable(root, relative, prefix):
    return describe(root, relative, prefix, "immutable", "if-none-match * and compare existing SHA-256 on conflict")


def build_plan(root, keyring, namespace, suite):
    prefix = f"apt/{namespace}"
    directory = f"dists/{suite}"
    inline = f"{directory}/InRelease"
    release_bytes = run("gpgv", "--keyring", keyring, "--output", "-", regular_file(root, inline))
    release = Parser().parsestr(release_bytes.decode("utf-8"))
    if field(release, "Suite") != suite or field(release, "Acquire-By-Hash") != "yes":
        raise ValueError("Signed APT suite or by-hash settings do not match the request")

    indexes = {f"main/binary-{arch}/{name}" for arch in ARCHITECTURES for name in ("Packages", "Packages.gz")}
    packages = {}
    by_hash = []
    aliases = {}
    for algorithm, digit_count in (("SHA256", 64), ("SHA512", 128)):
        remaining = indexes.copy()
        for line in field(release, algorithm).strip().splitlines():
            digest, size, index = line.split()
            if index not in remaining or not re.fullmatch(f"[0-9a-f]{{{digit_count}}}", digest):
                raise ValueError(f"Unexpected signed {algorithm} index: {index}")
            remaining.remove(index)
            relative = f"{directory}/{index}"
            path = regular_file(root, relative)
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, algorithm.lower()).hexdigest() != digest or path.stat().st_size != int(size):
                    raise ValueError(f"Signed index digest or size mismatch: {index}")
            versioned = f"{relative.rsplit('/', 1)[0]}/by-hash/{algorithm}/{digest}"
            alias = describe(root, relative, prefix, "index", "replace only while holding the publisher lock")
            object_entry = immutable(root, versioned, prefix)
            if (alias["sha256"], alias["size"]) != (object_entry["sha256"], object_entry["size"]):
                raise ValueError(f"By-hash copy differs from signed index: {index}")
            by_hash.append(object_entry)
            aliases[relative] = alias
        if remaining:
            raise ValueError(f"Signed {algorithm} indexes are incomplete")

    for relative in sorted(aliases):
        if not relative.endswith("/Packages"):
            continue
        for stanza in regular_file(root, relative).read_text(encoding="utf-8").strip().split("\n\n"):
            if not stanza:
                continue
            record = Parser().parsestr(stanza)
            path = field(record, "Filename").strip()
            if not path.startswith("pool/") or not path.endswith(".deb"):
                raise ValueError(f"Expected a signed DEB path in pool: {path}")
            if path not in packages:
                packages[path] = immutable(root, path, prefix)
            package = packages[path]
            if package["sha256"] != field(record, "SHA256") or package["size"] != int(field(record, "Size")):
                raise ValueError(f"Signed package SHA-256 or size mismatch: {path}")

    if not packages:
        raise ValueError("Signed indexes contain no packages")
    head = describe(root, inline, prefix, "release", "if-match previous ETag, or if-none-match * for a new suite")
    return {
        "schema_version": 1,
        "operations": [*(packages[path] for path in sorted(packages)),
                       *sorted(by_hash, key=lambda item: item["path"]),
                       *(aliases[path] for path in sorted(aliases)), head],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--trusted-keyring", type=Path, required=True, help="binary keyring with the approved APT key")
    parser.add_argument("--namespace", required=True, help="distribution or ABI, for example debian-13")
    parser.add_argument("--suite", required=True, help="suite declared in the signed InRelease")
    args = parser.parse_args()
    try:
        if not all(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", text) for text in (args.namespace, args.suite)):
            raise ValueError("Invalid APT namespace or suite")
        if not args.snapshot.is_dir() or args.snapshot.is_symlink() or not args.trusted_keyring.is_file():
            raise ValueError("Expected a snapshot directory and an approved binary keyring")
        plan = build_plan(args.snapshot.resolve(), args.trusted_keyring.resolve(), args.namespace, args.suite)
    except (OSError, ValueError) as error:
        sys.exit(f"APT publish plan rejected: {error}")
    except subprocess.CalledProcessError:
        sys.exit("APT publish plan rejected: failed to verify InRelease against the approved keyring")
    print(json.dumps(plan, indent=2))


if __name__ == "__main__":
    main()
