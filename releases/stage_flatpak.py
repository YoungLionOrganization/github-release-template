"""Build an offline Flatpak snapshot with signed OSTree commit history and summary."""

import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from stage_apt import run


REF = re.compile(
    r"(?:app|runtime)/[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_][A-Za-z0-9_-]*){2,}"
    r"/(?:x86_64|aarch64)/[A-Za-z0-9][A-Za-z0-9._-]*"
)


def add_verifier(path, snapshot, public_key, verify_summary):
    client = ("ostree", f"--repo={path}")
    run(*client, "init", "--mode=archive")
    run(*client, "remote", "add", f"--gpg-import={public_key}", "--set=gpg-verify=true",
        f"--set=gpg-verify-summary={'true' if verify_summary else 'false'}", "staging", snapshot.as_uri())
    return client


def stage(output, source, refs, keyring, fingerprint):
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        scratch = Path(temporary)
        snapshot = scratch / "snapshot"
        public_key = scratch / "approved.gpg"
        run("gpg", "--no-options", "--batch", "--homedir", keyring, "--output", public_key,
            "--export", fingerprint)
        repository = ("ostree", f"--repo={snapshot}")
        run(*repository, "init", "--mode=archive")
        run(*repository, "pull-local", "--depth=-1", source, *refs)
        client = add_verifier(scratch / "verify-commits", snapshot, public_key, verify_summary=False)
        commits = set()
        for ref in refs:
            history = run(*repository, "log", ref).decode("utf-8", errors="replace")
            revisions = re.findall(r"(?m)^commit ([0-9a-f]{64})$", history)
            if not revisions:
                raise ValueError(f"No complete commit history found for {ref}")
            commits.update(revisions)

        for commit in sorted(commits):
            verify = (*client, "pull", "--commit-metadata-only", "staging", commit)
            existing = subprocess.run(verify, capture_output=True, check=False)
            if existing.returncode:
                run(*repository, "gpg-sign", f"--gpg-homedir={keyring}", commit, fingerprint)
                run(*verify)

        run("flatpak", "build-update-repo", "--no-summary-index", f"--gpg-sign={fingerprint}",
            f"--gpg-homedir={keyring}", snapshot)
        client = add_verifier(scratch / "verify-summary", snapshot, public_key, verify_summary=True)
        run(*client, "remote", "summary", "staging")
        run(*client, "pull", "--commit-metadata-only", "--depth=-1", "staging", *refs)
        snapshot.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="trusted local OSTree build repository")
    parser.add_argument("--output", type=Path, required=True, help="new snapshot directory")
    parser.add_argument("--ref", action="append", required=True, help="explicit app or runtime ref, repeat for each ref")
    parser.add_argument("--gnupg-home", type=Path, required=True, help="preconfigured isolated signing keyring")
    parser.add_argument("--fingerprint", required=True, type=str.upper)
    args = parser.parse_args()
    output = args.output.absolute()
    try:
        if not re.fullmatch(r"(?:[A-F0-9]{40}|[A-F0-9]{64})", args.fingerprint):
            raise ValueError("Provide the full fingerprint of the signing key")
        if len(set(args.ref)) != len(args.ref) or not all(REF.fullmatch(ref) for ref in args.ref):
            raise ValueError("Use unique Flatpak app or runtime refs in the approved architectures")
        if args.source.is_symlink() or not args.source.is_dir() or not args.gnupg_home.is_dir():
            raise ValueError("The OSTree source and signing keyring must already exist")
        if output.exists() or output.is_symlink() or output.resolve().is_relative_to(args.source.resolve()):
            raise ValueError("The output must be a new directory outside the input repository")
        stage(output, args.source.absolute(), args.ref, args.gnupg_home.absolute(), args.fingerprint)
    except subprocess.CalledProcessError as error:
        sys.exit(f"Flatpak staging failed: {error.cmd[0]} exited with status {error.returncode}")
    except (OSError, ValueError) as error:
        sys.exit(f"Flatpak staging failed: {error}")
    print(f"Signed Flatpak snapshot staged at {output}")


if __name__ == "__main__":
    main()
