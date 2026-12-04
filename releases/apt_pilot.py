"""Exercise signed APT publication, interruption, retry and rollback."""

import argparse
from contextlib import ExitStack, contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Thread
from urllib.parse import urlsplit
from uuid import uuid4

from apply_apt_publish import apply_plan, connect_r2, digest, read_object, rollback, verify_object
from plan_apt_publish import build_plan
from stage_apt import copy_pool, indexes, sign

SUITE = "stable"
PACKAGE = "younglion-apt-pilot"


class LocalStore:
    """Serve a local rehearsal over HTTP without Cloudflare credentials."""

    def __init__(self, directory):
        self.directory = directory
        self.directory.mkdir()

    def get(self, key):
        path = self.directory / key
        if not path.is_file():
            return None
        with path.open("rb") as stream:
            etag = hashlib.file_digest(stream, "sha256").hexdigest()
        return path.open("rb"), path.stat().st_size, etag

    def put(self, key, stream, cache, *, create=False, etag=None):
        active = self.get(key)
        if active:
            active[0].close()
        if (create and active) or (etag is not None and (not active or active[2] != etag)):
            return False
        target = self.directory / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(stream.read())
        return True


class InterruptedBeforeActivation(Exception):
    pass


class PauseAtHead:
    def __init__(self, store, active_key):
        self.store = store
        self.active_key = active_key

    def get(self, key):
        return self.store.get(key)

    def put(self, key, stream, cache, **precondition):
        if key == self.active_key:
            raise InterruptedBeforeActivation
        return self.store.put(key, stream, cache, **precondition)


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def stage(root, keyring, fingerprint, version):
    pool = root / "inputs"
    pool.mkdir(exist_ok=True)
    package = root / "build"
    control = package / "DEBIAN/control"
    control.parent.mkdir(parents=True, exist_ok=True)
    control.write_text(
        f"Package: {PACKAGE}\nVersion: {version}\nArchitecture: all\n"
        "Maintainer: YoungLion <test@example.org>\nDescription: APT test fixture\n"
    )
    payload = package / f"usr/share/{PACKAGE}/version"
    payload.parent.mkdir(parents=True, exist_ok=True)
    payload.write_text(version + "\n")
    run("dpkg-deb", "--root-owner-group", "--build", package, pool / f"{PACKAGE}_{version}_all.deb")
    snapshot = root / version
    copy_pool(pool, snapshot / "pool")
    distribution = snapshot / "dists" / SUITE
    indexes(snapshot, distribution, SUITE)
    sign(distribution, keyring, fingerprint)
    return snapshot


def exercise(store, root, namespace, client):
    keyring = root / "keyring"
    keyring.mkdir(mode=0o700)
    public_key = root / "pilot.gpg"
    gpg = ("gpg", "--no-options", "--batch", "--homedir", keyring)
    run(*gpg, "--passphrase", "", "--quick-gen-key", "YoungLion APT pilot", "rsa2048", "sign", "1d")
    listing = subprocess.check_output((*gpg, "--with-colons", "--list-secret-keys"), text=True)
    fingerprint = next(line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr:"))
    run(*gpg, "--output", public_key, "--export", fingerprint)
    public_key.chmod(0o644)
    first = stage(root, keyring, fingerprint, "1.0")
    second = stage(root, keyring, fingerprint, "2.0")
    first_plan = build_plan(first, public_key, namespace, SUITE)
    second_plan = build_plan(second, public_key, namespace, SUITE)
    initial, final = (plan["operations"][-1]["sha256"] for plan in (first_plan, second_plan))
    active_key = first_plan["operations"][-1]["key"]

    existing = store.get(active_key)
    if existing is not None:
        existing[0].close()
        raise ValueError("The pilot namespace is already active")
    apply_plan(first_plan, first, store, "absent", public_key)
    client("initial", "1.0", initial)
    try:
        apply_plan(second_plan, second, PauseAtHead(store, active_key), initial, public_key)
    except InterruptedBeforeActivation:
        pass
    else:
        raise ValueError("The interruption did not reach the activation boundary")
    if digest(read_object(store.get(active_key), 1048576)[0]) != initial:
        raise ValueError("Interrupted publish changed InRelease")
    client("interrupted", "1.0", initial)

    packages = {}
    for entry in second_plan["operations"]:
        if entry["path"].startswith("pool/"):
            verify_object(store, entry["key"], entry["sha256"])
            packages[Path(entry["path"]).name.split("_")[1]] = entry["sha256"]
    apply_plan(second_plan, second, store, initial, public_key)
    client("upgrade", "2.0", final)
    rollback(store, namespace, SUITE, final, initial, public_key)
    client("rollback", "1.0", initial)
    for version, checksum in packages.items():
        verify_object(store, f"apt/{namespace}/pool/{PACKAGE}_{version}_all.deb", checksum)
    return {"namespace": namespace, "inrelease": {"initial": initial, "interrupted": initial,
            "upgrade": final, "rollback": initial}, "packages": packages,
            "client_versions": {"initial": "1.0", "interrupted": "1.0", "upgrade": "2.0", "rollback": "1.0"}}


CLIENT = r"""
set -eu
printf 'Types: deb\nURIs: %s\nSuites: stable\nComponents: main\nSigned-By: /test-key.gpg\n' "$PILOT_URL" > /tmp/pilot.sources
apt_pilot() {
  apt-get -o Dir::Etc::sourcelist=/tmp/pilot.sources -o Dir::Etc::sourceparts=- "$@"
}
if [ "$PILOT_PHASE" = upgrade ]; then
  test "$(dpkg-query -W -f='${Version}' younglion-apt-pilot)" = 1.0
fi
if ! apt_pilot -o Debug::Acquire::http=true -o Debug::Acquire::https=true --error-on=any update > /tmp/apt-update.log 2>&1; then
  cat /tmp/apt-update.log
  exit 1
fi
grep -m 1 '/by-hash/' /tmp/apt-update.log
printf '%s  %s\n' "$PILOT_HEAD" /var/lib/apt/lists/*_InRelease | sha256sum --check
apt_pilot -y --no-install-recommends install younglion-apt-pilot
test "$(dpkg-query -W -f='${Version}' younglion-apt-pilot)" = "$PILOT_VERSION"
test "$(cat /usr/share/younglion-apt-pilot/version)" = "$PILOT_VERSION"
"""


@contextmanager
def debian_client(url, key):
    name = f"younglion-apt-{uuid4().hex}"
    docker = ("docker", "run", "--network", "host", "-v", f"{key}:/test-key.gpg:ro", "-v",
              "/etc/ssl/certs/ca-certificates.crt:/etc/ssl/certs/ca-certificates.crt:ro", "-e", f"PILOT_URL={url}")
    run(*docker, "--detach", "--name", name, "debian:13", "sleep", "infinity")
    try:
        def check(phase, version, head):
            env = ("-e", f"PILOT_PHASE={phase}", "-e", f"PILOT_VERSION={version}", "-e", f"PILOT_HEAD={head}")
            if phase in {"initial", "upgrade"}:
                run("docker", "exec", *env, name, "sh", "-ec", CLIENT)
            else:
                run(*docker, "--rm", *env, "debian:13", "sh", "-ec", CLIENT)
        yield check
    finally:
        run("docker", "rm", "-f", name)


@contextmanager
def storage(local, root):
    if local:
        store = LocalStore(root / "http")
        with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(store.directory))) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield store, f"http://127.0.0.1:{server.server_port}"
            finally:
                server.shutdown()
                thread.join()
        return

    bucket = os.environ.get("PILOT_R2_BUCKET", "")
    endpoint = os.environ.get("PILOT_R2_ENDPOINT", "")
    read_url = os.environ.get("PILOT_R2_READ_URL", "").rstrip("/")
    production_bucket = os.environ.get("PRODUCTION_R2_BUCKET", "")
    production_url = os.environ.get("PRODUCTION_R2_READ_URL", "")
    if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", bucket)
            or bucket in {"younglion-packages", production_bucket}):
        raise ValueError("Configure a separate R2 test bucket")
    if not re.fullmatch(r"https://[a-f0-9]{32}(?:\.eu|\.fedramp)?\.r2\.cloudflarestorage\.com", endpoint):
        raise ValueError("Configure the R2 test S3 endpoint")
    parsed = urlsplit(read_url)
    if (not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?:/[a-zA-Z0-9._/-]+)?", read_url)
            or parsed.hostname in {"packages.younglion.xyz", urlsplit(production_url).hostname, urlsplit(endpoint).hostname}):
        raise ValueError("Configure the Debian read URL for the R2 test bucket")
    yield connect_r2(endpoint, bucket), read_url


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rehearse", action="store_true", help="serve the pilot over local HTTP")
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            root.chmod(0o755)
            namespace = f"pilot-{uuid4().hex}"
            try:
                with storage(args.rehearse, root) as (store, url), ExitStack() as stack:
                    check = None

                    def client(phase, version, head):
                        nonlocal check
                        if check is None:
                            check = stack.enter_context(debian_client(f"{url}/apt/{namespace}", root / "pilot.gpg"))
                        check(phase, version, head)

                    evidence = exercise(store, root, namespace, client)
            finally:
                subprocess.run(("gpgconf", "--homedir", root / "keyring", "--kill", "gpg-agent"), check=False)
        evidence["target"] = "local rehearsal" if args.rehearse else "R2 test bucket"
        report = json.dumps(evidence, indent=2) + "\n"
        args.evidence.write_text(report)
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with Path(summary).open("a") as file:
                file.write(f"## APT pilot\n\n```json\n{report}```\n")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"APT pilot failed: {error}")


if __name__ == "__main__":
    main()
