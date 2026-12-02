"""Publish a verified APT snapshot to R2 with a single conditional head update."""

import argparse
from email.parser import Parser
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from plan_apt_publish import build_plan, field, regular_file
from stage_apt import ARCHITECTURES, PATH_COMPONENT, run


HEAD_MAX = 1024 * 1024
INDEX_MAX = 64 * 1024 * 1024


class R2:
    def __init__(self, client, bucket):
        self.client = client
        self.bucket = bucket

    def get(self, key):
        try:
            value = self.client.get_object(Bucket=self.bucket, Key=key)
        except self.client.exceptions.ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                return None
            raise
        return value["Body"], value["ContentLength"], value["ETag"]

    def put(self, key, stream, cache, *, create=False, etag=None):
        headers = {"IfNoneMatch": "*"} if create else {"IfMatch": etag}
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=stream, CacheControl=cache, **headers)
        except self.client.exceptions.ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"PreconditionFailed", "412"}:
                return False
            raise
        return True


def read_object(value, limit):
    if value is None:
        raise ValueError("Required R2 object is missing")
    body, size, etag = value
    with body:
        if size > limit:
            raise ValueError("R2 metadata exceeds the permitted size")
        data = body.read(limit + 1)
    if len(data) != size or len(data) > limit:
        raise ValueError("R2 metadata size changed or was truncated")
    return data, etag


def digest(data):
    return hashlib.sha256(data).hexdigest()


def previous_packages(store, active, base, keyring):
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "InRelease"
        path.write_bytes(active)
        verified = run("gpgv", "--keyring", keyring, "--output", "-", path)
    metadata = Parser().parsestr(verified.decode("utf-8"))
    prefix, suite = base.rsplit("/dists/", 1)
    if field(metadata, "Suite") != suite or field(metadata, "Acquire-By-Hash") != "yes":
        raise ValueError("Previous signed APT metadata does not match the suite or by-hash requirements")
    indexes = {f"main/binary-{arch}/{name}" for arch in ARCHITECTURES for name in ("Packages", "Packages.gz")}
    result = {}
    for algorithm, length in (("SHA256", 64), ("SHA512", 128)):
        remaining = indexes.copy()
        for line in field(metadata, algorithm).strip().splitlines():
            checksum, size, index = line.split()
            if index not in remaining or not re.fullmatch(f"[a-f0-9]{{{length}}}", checksum):
                raise ValueError("Previous signed APT metadata contains an unexpected index")
            remaining.remove(index)
            directory = index.rsplit("/", 1)[0]
            data, _ = read_object(store.get(f"{base}/{directory}/by-hash/{algorithm}/{checksum}"), INDEX_MAX)
            if len(data) != int(size) or hashlib.new(algorithm.lower(), data).hexdigest() != checksum:
                raise ValueError("Previous APT index digest or size mismatch")
            if algorithm == "SHA256" and index.endswith("/Packages"):
                add_package_records(result, prefix, data)
        if remaining:
            raise ValueError("Previous signed APT metadata lacks required indexes")
    return result


def add_package_records(result, prefix, data):
    for stanza in data.decode("utf-8").strip().split("\n\n"):
        if not stanza:
            continue
        record = Parser().parsestr(stanza)
        relative = field(record, "Filename").strip()
        checksum = field(record, "SHA256")
        if (not relative.startswith("pool/") or not relative.endswith(".deb")
                or not all(PATH_COMPONENT.fullmatch(part) for part in relative.split("/"))
                or not re.fullmatch(r"[a-f0-9]{64}", checksum)):
            raise ValueError("Previous signed APT metadata contains an invalid package record")
        key = f"{prefix}/{relative}"
        if result.setdefault(key, checksum) != checksum:
            raise ValueError("Previous APT indexes disagree about a package digest")


def verify_object(store, key, expected):
    existing = store.get(key)
    if existing is None:
        raise ValueError(f"Immutable object disappeared: {key}")
    body, _, _ = existing
    with body:
        if hashlib.file_digest(body, "sha256").hexdigest() != expected:
            raise ValueError(f"Immutable object has conflicting content: {key}")


def upload_immutable(store, key, stream, expected, cache):
    if not store.put(key, stream, cache, create=True):
        verify_object(store, key, expected)


def activate(store, key, data, expected, etag, cache):
    accepted = store.put(key, io.BytesIO(data), cache, create=etag is None, etag=etag)
    active, _ = read_object(store.get(key), HEAD_MAX)
    if digest(active) != expected:
        if not accepted:
            raise ValueError("A different InRelease was activated concurrently")
        raise ValueError("The activated InRelease failed its post-write digest check")


def apply_plan(plan, snapshot, store, expected_current, keyring):
    immutable = "public, max-age=31536000, immutable"
    *objects, head = plan["operations"]
    base, _ = head["key"].rsplit("/", 1)
    data = regular_file(snapshot, head["path"]).read_bytes()
    if digest(data) != head["sha256"]:
        raise ValueError("The staged InRelease changed after validation")
    active = store.get(head["key"])
    etag = None
    if active is not None:
        previous, etag = read_object(active, HEAD_MAX)
        previous_digest = digest(previous)
        if previous_digest == head["sha256"]:
            return
        if previous_digest != expected_current:
            raise ValueError("Current InRelease differs from the approved SHA-256")
        retained = {entry["key"]: entry["sha256"] for entry in objects}
        for key, checksum in previous_packages(store, previous, base, keyring).items():
            if retained.get(key) != checksum:
                raise ValueError(f"Snapshot does not retain a previous package: {key}")
        upload_immutable(store, f"metadata/{base}/InRelease/{previous_digest}.asc",
                         io.BytesIO(previous), previous_digest, immutable)
    elif expected_current != "absent":
        raise ValueError("Expected an existing InRelease but the suite has no active head")

    for entry in objects:
        with regular_file(snapshot, entry["path"]).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != entry["sha256"]:
                raise ValueError(f"Staged file changed: {entry['path']}")
            stream.seek(0)
            upload_immutable(store, entry["key"], stream, entry["sha256"], entry["cache_control"])
    upload_immutable(store, f"metadata/{base}/InRelease/{head['sha256']}.asc",
                     io.BytesIO(data), head["sha256"], immutable)
    activate(store, head["key"], data, head["sha256"], etag, head["cache_control"])


def rollback(store, namespace, suite, expected_current, target_digest, keyring):
    base = f"apt/{namespace}/dists/{suite}"
    key = f"{base}/InRelease"
    current, etag = read_object(store.get(key), HEAD_MAX)
    if digest(current) == target_digest:
        return
    if digest(current) != expected_current:
        raise ValueError("Current InRelease differs from the approved SHA-256")
    data, _ = read_object(store.get(f"metadata/{base}/InRelease/{target_digest}.asc"), HEAD_MAX)
    if digest(data) != target_digest:
        raise ValueError("Archived InRelease does not match the requested SHA-256")
    for package_key, checksum in previous_packages(store, data, base, keyring).items():
        verify_object(store, package_key, checksum)
    activate(store, key, data, target_digest, etag, "no-cache, max-age=0")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--snapshot", type=Path)
    operation.add_argument("--rollback-to", help="SHA-256 of an archived signed InRelease")
    parser.add_argument("--trusted-keyring", type=Path, required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--expected-current", required=True, help="approved current InRelease SHA-256, or absent")
    parser.add_argument("--apply", action="store_true", required=True, help="explicitly allow R2 writes")
    args = parser.parse_args()
    try:
        if not all(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", text) for text in (args.namespace, args.suite, args.bucket)):
            raise ValueError("Invalid APT namespace, suite or R2 bucket")
        if not re.fullmatch(r"https://[a-f0-9]{32}(?:\.eu|\.fedramp)?\.r2\.cloudflarestorage\.com", args.endpoint):
            raise ValueError("Provide a Cloudflare R2 S3 HTTPS endpoint")
        if args.expected_current != "absent" and not re.fullmatch(r"[a-f0-9]{64}", args.expected_current):
            raise ValueError("Expected current InRelease must be a SHA-256 or absent")
        keyring = args.trusted_keyring.resolve()
        if args.snapshot:
            root = args.snapshot.resolve()
            plan = build_plan(root, keyring, args.namespace, args.suite)
            target = plan["operations"][-1]["sha256"]
        else:
            target = args.rollback_to
            if args.expected_current == "absent" or not re.fullmatch(r"[a-f0-9]{64}", target):
                raise ValueError("Rollback requires an existing head and the archived SHA-256")
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError
        access_key = os.environ.get("R2_ACCESS_KEY_ID")
        secret_key = os.environ.get("R2_SECRET_ACCESS_KEY")
        if not access_key or not secret_key:
            raise ValueError("The R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY credentials are required")
        try:
            client = boto3.client(
                "s3", endpoint_url=args.endpoint, region_name="auto",
                aws_access_key_id=access_key, aws_secret_access_key=secret_key,
                config=Config(signature_version="s3v4", request_checksum_calculation="when_required",
                              response_checksum_validation="when_required",
                              s3={"addressing_style": "path", "payload_signing_enabled": True}),
            )
            store = R2(client, args.bucket)
            if args.snapshot:
                apply_plan(plan, root, store, args.expected_current, keyring)
            else:
                rollback(store, args.namespace, args.suite, args.expected_current, target, keyring)
        except (BotoCoreError, ClientError):
            sys.exit("APT publication could not complete an authenticated R2 request")
    except subprocess.CalledProcessError:
        sys.exit("APT publication rejected signed metadata from the staged or active snapshot")
    except (OSError, ValueError, ImportError) as error:
        sys.exit(f"APT publication stopped: {error}")
    print(f"Verified active APT snapshot {target}")


if __name__ == "__main__":
    main()
