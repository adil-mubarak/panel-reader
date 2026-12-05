#!/usr/bin/env python3
"""Fetch the pinned forkger browser panel model and its attribution files."""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "frontend" / "public" / "models"

# Pin the repository revision that introduced this exact ONNX file. Do not use
# a branch name here: it can move independently of the expected digest.
MODEL_REPOSITORY = "forkger/manga-panel-rfdetr"
MODEL_REVISION = "0f3e11d3e14dc1cea57a19add50bc020247b5c7d"
MODEL_FILENAME = "manga-panel-rfdetr-med-576.onnx"
EXPECTED_MODEL_SHA256 = "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29"
ATTRIBUTION_FILENAMES = ("LICENSE", "NOTICE")
MAX_MODEL_BYTES = 128 * 1024 * 1024
MAX_ATTRIBUTION_BYTES = 1024 * 1024
CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class ArtifactSpec:
    max_bytes: int
    sha256: str


# Every installed file is size-capped and pinned. The LICENSE/NOTICE digests
# match the tracked frontend/public/models copies, which were verified as
# byte-identical to upstream at MODEL_REVISION.
ARTIFACTS: dict[str, ArtifactSpec] = {
    MODEL_FILENAME: ArtifactSpec(MAX_MODEL_BYTES, EXPECTED_MODEL_SHA256),
    "LICENSE": ArtifactSpec(
        MAX_ATTRIBUTION_BYTES,
        "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    ),
    "NOTICE": ArtifactSpec(
        MAX_ATTRIBUTION_BYTES,
        "07356fec65c96c22b2762cc6c7d965e38ce96c6adc9767dd297c2e82170f5aad",
    ),
}


def artifact_url(filename: str) -> str:
    return (
        f"https://huggingface.co/{MODEL_REPOSITORY}/resolve/"
        f"{MODEL_REVISION}/{filename}"
    )


def copy_verified(filename: str, source: BinaryIO, destination: Path) -> None:
    """Stream source to destination, enforcing the pinned size cap and SHA-256.

    Fails closed: raises ValueError for unknown, empty, oversized, or
    mismatched artifacts. The caller discards the staging directory on error.
    """
    spec = ARTIFACTS.get(filename)
    if spec is None:
        raise ValueError(f"No pinned size/digest for {filename}; refusing to install it.")

    digest = hashlib.sha256()
    byte_count = 0
    with destination.open("wb") as output:
        while True:
            chunk = source.read(CHUNK_BYTES)
            if not chunk:
                break
            byte_count += len(chunk)
            if byte_count > spec.max_bytes:
                raise ValueError(f"{filename} download exceeded the {spec.max_bytes}-byte limit.")
            digest.update(chunk)
            output.write(chunk)
        output.flush()
        os.fsync(output.fileno())

    if byte_count == 0:
        raise ValueError(f"Downloaded {filename} is empty.")
    actual_sha256 = digest.hexdigest()
    if actual_sha256 != spec.sha256:
        raise ValueError(
            f"{filename} SHA-256 mismatch; refusing to install the downloaded artifact. "
            f"Expected {spec.sha256}, got {actual_sha256}."
        )


def fetch_file(filename: str, staging_dir: Path) -> Path:
    destination = staging_dir / filename
    request = Request(artifact_url(filename), headers={"User-Agent": "PanelReaderModelFetcher/1.0"})
    with urlopen(request, timeout=60) as response:
        copy_verified(filename, response, destination)
    return destination


def install_artifacts() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(tempfile.mkdtemp(prefix=".browser-panel-model-", dir=OUTPUT_DIR))
    filenames = (MODEL_FILENAME, *ATTRIBUTION_FILENAMES)

    try:
        for filename in filenames:
            fetch_file(filename, staging_dir)

        # Stage and verify every download before replacing any installed file.
        # os.replace is atomic because staging and destination share a filesystem.
        for filename in filenames:
            staged_file = staging_dir / filename
            os.chmod(staged_file, 0o644)
            os.replace(staged_file, OUTPUT_DIR / filename)
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)


def main() -> int:
    try:
        install_artifacts()
    except (HTTPError, URLError, OSError, ValueError) as error:
        print(f"browser model fetch failed: {error}", file=sys.stderr)
        return 1

    print(f"Installed verified model and attribution files in {OUTPUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
