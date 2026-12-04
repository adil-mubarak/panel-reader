#!/usr/bin/env python3
"""Fetch the pinned forkger browser panel model and its attribution files."""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path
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
CHUNK_BYTES = 1024 * 1024


def artifact_url(filename: str) -> str:
    return (
        f"https://huggingface.co/{MODEL_REPOSITORY}/resolve/"
        f"{MODEL_REVISION}/{filename}"
    )


def fetch_file(filename: str, staging_dir: Path) -> Path:
    url = artifact_url(filename)
    destination = staging_dir / filename
    digest = hashlib.sha256()
    byte_count = 0
    request = Request(url, headers={"User-Agent": "PanelReaderModelFetcher/1.0"})

    with urlopen(request, timeout=60) as response, destination.open("wb") as output:
        while True:
            chunk = response.read(CHUNK_BYTES)
            if not chunk:
                break
            byte_count += len(chunk)
            if filename == MODEL_FILENAME and byte_count > MAX_MODEL_BYTES:
                raise ValueError(f"Model download exceeded the {MAX_MODEL_BYTES}-byte limit.")
            digest.update(chunk)
            output.write(chunk)
        output.flush()
        os.fsync(output.fileno())

    if byte_count == 0:
        raise ValueError(f"Downloaded {filename} is empty.")
    if filename == MODEL_FILENAME:
        actual_sha256 = digest.hexdigest()
        if actual_sha256 != EXPECTED_MODEL_SHA256:
            raise ValueError(
                "Model SHA-256 mismatch; refusing to install the downloaded artifact. "
                f"Expected {EXPECTED_MODEL_SHA256}, got {actual_sha256}."
            )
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
