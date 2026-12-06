#!/usr/bin/env python3
"""Install a locally trained browser model into frontend/public/models/.

Offline counterpart of fetch_browser_panel_model.py for models that have no
public download URL (for example comic-c1). The expected file name, size and
SHA-256 come from models/registry.json; anything that does not match is
refused. No network access is performed.

Usage: install_local_browser_model.py --source /path/to/best.onnx [--key comic-c1]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = ROOT / "models" / "registry.json"
DEFAULT_OUTPUT_DIR = ROOT / "frontend" / "public" / "models"
DEFAULT_KEY = "comic-c1"
MAX_MODEL_BYTES = 64 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024
_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.onnx$")
_LICENCE_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class InstallError(Exception):
    pass


def load_entry(registry_path: Path, key: str) -> tuple[str, int, str]:
    """Return (file, sizeBytes, sha256) for an installable registry entry."""
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise InstallError(f"cannot read registry {registry_path}: {error}") from error
    entries = registry.get("entries") if isinstance(registry, dict) else None
    if not isinstance(entries, list):
        raise InstallError("registry has no entries list")
    matches = [e for e in entries if isinstance(e, dict) and e.get("key") == key]
    if len(matches) != 1:
        raise InstallError(f"registry must contain exactly one entry with key {key!r}; found {len(matches)}")
    entry = matches[0]
    if entry.get("status") == "revoked":
        raise InstallError(f"registry entry {key!r} is revoked")
    filename, size, sha = entry.get("file"), entry.get("sizeBytes"), entry.get("sha256")
    if not isinstance(filename, str) or not _FILENAME_RE.match(filename):
        raise InstallError(f"registry entry {key!r} has an unsafe or missing file name")
    if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_MODEL_BYTES:
        raise InstallError(f"registry entry {key!r} sizeBytes must be an integer in 1..{MAX_MODEL_BYTES}")
    if not isinstance(sha, str) or not _SHA256_RE.match(sha):
        raise InstallError(f"registry entry {key!r} has an invalid sha256")
    return filename, size, sha


def load_licence_files(registry_path: Path, key: str) -> list[str]:
    """Return the licence/notice file names the entry lists (empty when it lists none)."""
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    entry = next(e for e in registry["entries"] if e.get("key") == key)  # load_entry validated this
    licence = entry.get("licence")
    files = licence.get("files", []) if isinstance(licence, dict) else []
    if not isinstance(files, list):
        raise InstallError(f"registry entry {key!r} licence.files must be a list")
    for name in files:
        if not isinstance(name, str) or not _LICENCE_FILE_RE.match(name):
            raise InstallError(f"registry entry {key!r} has an unsafe licence file name {name!r}")
    return files


def install(source: Path, registry_path: Path, output_dir: Path, key: str) -> Path:
    filename, size, sha = load_entry(registry_path, key)
    destination = output_dir / filename

    # Licence/attribution files named by the registry must sit next to the model (decisions 30-31).
    missing = [n for n in load_licence_files(registry_path, key) if not (output_dir / n).is_file()]
    if missing:
        raise InstallError(f"licence files missing from {output_dir}: {', '.join(missing)}")

    if destination.is_symlink():
        raise InstallError(f"refusing to replace symlink {destination}")
    if destination.exists() and not destination.is_file():
        raise InstallError(f"{destination} exists and is not a regular file")
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        # O_NOFOLLOW closes the check/open race: a symlink as final component fails.
        # O_NONBLOCK keeps a FIFO from blocking the open; the fstat check below then refuses it.
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise InstallError(f"cannot open source {source} (symlinks are refused): {error}") from error

    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise InstallError(f"source {source} is not a regular file")

    tmp_name = None
    try:
        with os.fdopen(fd, "rb") as src:
            actual_size = os.fstat(src.fileno()).st_size
            if actual_size != size:
                raise InstallError(f"size mismatch: expected {size} bytes, source has {actual_size}")
            tmp_fd, tmp_name = tempfile.mkstemp(prefix=".install-", suffix=".tmp", dir=output_dir)
            digest = hashlib.sha256()
            copied = 0
            with os.fdopen(tmp_fd, "wb") as out:
                while True:
                    chunk = src.read(CHUNK_BYTES)
                    if not chunk:
                        break
                    copied += len(chunk)
                    if copied > size:
                        raise InstallError("source grew while reading; refusing")
                    digest.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
        if copied != size:
            raise InstallError(f"size mismatch: expected {size} bytes, read {copied}")
        if digest.hexdigest() != sha:
            raise InstallError(f"SHA-256 mismatch: expected {sha}, got {digest.hexdigest()}")
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, destination)  # atomic: same directory/filesystem
        tmp_name = None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    return destination


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", required=True, type=Path, help="local ONNX file to install")
    parser.add_argument("--key", default=DEFAULT_KEY, help=f"registry key (default {DEFAULT_KEY})")
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args(argv)
    try:
        dest = install(args.source, args.registry, args.output_dir, args.key)
    except InstallError as error:
        print(f"browser model install failed: {error}", file=sys.stderr)
        return 1
    print(f"Installed verified model {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
