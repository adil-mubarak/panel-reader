"""Shared runtime for the Kaggle training scripts (inlined into each staged kernel by stage_kernel.py).

Kaggle script kernels are a single file, so ``stage_kernel.py`` replaces the candidate script's
``from kaggle_runtime import *`` line with this module's source. Everything here is standard
library only, so it can be unit-tested on the host without GPU packages, and none of it touches
the network: package installs and weight downloads happen only in the candidate scripts, on Kaggle.

Responsibilities:
* locate the private dataset package under /kaggle/input (a directory, or the uploaded zip) and
  verify every file against PACKAGE_MANIFEST.json (fail closed), refusing any test split;
* a wall-clock deadline that bounds training by running it in a child process that is killed
  before the Kaggle session (or the owner's GPU-hour budget) runs out, leaving the per-epoch
  resume checkpoint behind;
* environment/config dumps, metrics conversion, checkpoint hashing and provenance records.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

PACKAGE_MANIFEST = "PACKAGE_MANIFEST.json"
PACKAGE_KIND = "panel-reader/dcm772-trainval-package"
PACKAGE_SCHEMA_VERSION = 1
ALLOWED_SPLITS = ("train", "valid")
MAX_ARCHIVE_MEMBERS = 10_000
MAX_ARCHIVE_BYTES = 8 << 30


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, value: object) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    os.replace(temporary, path)


class PackageError(RuntimeError):
    """The dataset package is missing, altered, or contains data it must not contain."""


def find_package_manifest(input_root: Path) -> Path:
    """The single PACKAGE_MANIFEST.json under the Kaggle input root (searched four levels deep).

    Kernel outputs attached for resume keep their copy as ``input-package-manifest.json``, so they
    never match here.
    """
    found = sorted(p for depth in ("", "*/", "*/*/", "*/*/*/", "*/*/*/*/")
                   for p in Path(input_root).glob(f"{depth}{PACKAGE_MANIFEST}"))
    if len(found) != 1:
        raise PackageError(f"expected exactly one {PACKAGE_MANIFEST} under {input_root}, found {len(found)}")
    return found[0]


def _check_member_name(name: str) -> None:
    parts = Path(name).parts
    if name.startswith(("/", "\\")) or ".." in parts or "\\" in name or not parts:
        raise PackageError(f"unsafe path in dataset package: {name!r}")
    if parts[0] not in ALLOWED_SPLITS and name != "data.yaml":
        raise PackageError(f"dataset package entry outside train/valid: {name!r}")


def materialize_package(manifest_path: Path, destination: Path) -> Path:
    """Return the dataset root, verified file by file against the manifest.

    The package is either already a directory next to the manifest (Kaggle may unpack uploaded
    zips) or the zip named in the manifest, which is extracted with path, count and size limits.
    Either way the data is copied to ``destination`` (writable; /kaggle/input is read-only) and the
    copy is what gets verified and returned. Every listed file must exist with the listed SHA-256, no unlisted file
    may be present, and no path may lie outside train/valid.
    """
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    if manifest.get("kind") != PACKAGE_KIND or manifest.get("schemaVersion") != PACKAGE_SCHEMA_VERSION:
        raise PackageError("not a panel-reader DCM772 train/valid package manifest")
    if sorted(manifest.get("splits", [])) != sorted(ALLOWED_SPLITS):
        raise PackageError(f"package splits must be exactly {ALLOWED_SPLITS}, got {manifest.get('splits')}")
    files: dict[str, str] = manifest["files"]
    for name in files:
        _check_member_name(name)
    base = Path(manifest_path).parent
    candidates = [base / manifest["root"], base / Path(manifest["archive"]).stem / manifest["root"]]
    unpacked = next((c for c in candidates if (c / "data.yaml").is_file()), None)
    root = Path(destination) / manifest["root"]
    if root.exists():
        shutil.rmtree(root)
    if unpacked is not None:
        shutil.copytree(unpacked, root)
    else:
        archive = base / manifest["archive"]
        if not archive.is_file():
            raise PackageError(f"neither the unpacked package nor {archive.name} is present next to the manifest")
        if sha256_file(archive) != manifest["archiveSha256"]:
            raise PackageError(f"{archive.name} does not match archiveSha256 in the manifest")
        with zipfile.ZipFile(archive) as bundle:
            members = bundle.infolist()
            if len(members) > MAX_ARCHIVE_MEMBERS or sum(m.file_size for m in members) > MAX_ARCHIVE_BYTES:
                raise PackageError("dataset archive exceeds the member-count or size limit")
            for member in members:
                if member.is_dir():
                    continue
                if not member.filename.startswith(manifest["root"] + "/"):
                    raise PackageError(f"archive member outside the package root: {member.filename!r}")
                relative = member.filename[len(manifest["root"]) + 1:]
                _check_member_name(relative)
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(member) as source, target.open("wb") as sink:
                    shutil.copyfileobj(source, sink, 1 << 20)
    present = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if present != set(files):
        extra, missing = sorted(present - set(files)), sorted(set(files) - present)
        raise PackageError(f"package contents differ from the manifest: extra {extra[:5]}, missing {missing[:5]}")
    for name, digest in files.items():
        if sha256_file(root / name) != digest:
            raise PackageError(f"{name} does not match its SHA-256 in the manifest")
    return root


def find_resume_dir(input_root: Path, work_name: str, marker: str) -> Path:
    """The previous kernel output's ``<work_name>`` directory holding ``marker`` (e.g. train/weights/last.pt).

    The previous version of the kernel must be attached as a kernel source. Exactly one match is
    required so a resume never silently picks the wrong run.
    """
    found = sorted({p.parents[len(Path(marker).parts) - 1] for depth in ("*/", "*/*/", "*/*/*/", "*/*/*/*/")
                    for p in Path(input_root).glob(f"{depth}{work_name}/{marker}")})
    if len(found) != 1:
        raise PackageError(f"expected exactly one {work_name}/{marker} under {input_root} to resume from, found "
                           f"{len(found)}")
    return found[0]


def make_subset(root: Path, destination: Path, train: int, valid: int) -> Path:
    """A small copy of the package (first N images per split, sorted) for smoke runs."""
    destination = Path(destination)
    if destination.exists():
        shutil.rmtree(destination)
    keep = {"train": train, "valid": valid}
    for split, count in keep.items():
        images = sorted((root / split / "images").iterdir())[:count]
        (destination / split / "images").mkdir(parents=True)
        (destination / split / "labels").mkdir(parents=True)
        names = set()
        for image in images:
            shutil.copyfile(image, destination / split / "images" / image.name)
            label = root / split / "labels" / f"{image.stem}.txt"
            shutil.copyfile(label, destination / split / "labels" / label.name)
            names.add(f"images/{image.name}")
        coco = json.loads((root / split / "_annotations.coco.json").read_text(encoding="utf-8"))
        ids = {image["id"] for image in coco["images"] if image["file_name"] in names}
        coco["images"] = [image for image in coco["images"] if image["id"] in ids]
        coco["annotations"] = [a for a in coco["annotations"] if a["image_id"] in ids]
        (destination / split / "_annotations.coco.json").write_text(json.dumps(coco), encoding="utf-8")
    shutil.copyfile(root / "data.yaml", destination / "data.yaml")
    return destination


def runtime_data_yaml(root: Path) -> Path:
    """data.yaml with an absolute path (Ultralytics resolves relative paths against its own datasets dir)."""
    path = Path(root) / "data.runtime.yaml"
    path.write_text(f"path: {json.dumps(str(Path(root).resolve()))}\ntrain: train/images\nval: valid/images\n"
                    "names:\n  0: panel\n", encoding="utf-8")
    return path


class Deadline:
    """Wall-clock budget for the whole session, measured from construction."""

    def __init__(self, budget_hours: float, reserve_minutes: float, clock=time.monotonic) -> None:
        if budget_hours <= 0 or reserve_minutes < 0:
            raise ValueError("budget must be positive and reserve non-negative")
        self.clock = clock
        self.start = clock()
        self.budget_seconds = budget_hours * 3600
        self.reserve_seconds = reserve_minutes * 60

    def training_seconds_left(self) -> float:
        """Seconds training may still use, keeping the reserve for export and provenance."""
        return self.budget_seconds - self.reserve_seconds - (self.clock() - self.start)

    def elapsed_hours(self) -> float:
        return (self.clock() - self.start) / 3600


def run_with_deadline(command: list[str], seconds: float, log_path: Path, grace_seconds: float = 60,
                      cwd: Path | None = None) -> dict:
    """Run ``command`` (training), teeing output to ``log_path``; stop it when ``seconds`` run out.

    On timeout the process group gets SIGINT (Ultralytics and Lightning save state on interrupt),
    then SIGKILL after ``grace_seconds``. Per-epoch resume checkpoints written before the stop
    remain usable. Returns {status: completed|failed|time_limited, returncode, seconds}.
    """
    if seconds <= 0:
        return {"status": "time_limited", "returncode": None, "seconds": 0.0, "note": "no training time left"}
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with log_path.open("ab") as log:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                                   cwd=str(cwd) if cwd else None)
        status = None
        try:
            assert process.stdout is not None
            os.set_blocking(process.stdout.fileno(), False)
            while True:
                chunk = process.stdout.read(65536)
                if chunk:
                    log.write(chunk)
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.flush()
                if process.poll() is not None and not chunk:
                    break
                if time.monotonic() - started > seconds:
                    status = "time_limited"
                    os.killpg(process.pid, signal.SIGINT)
                    try:
                        process.wait(timeout=grace_seconds)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
                    remainder = process.stdout.read() or b""
                    log.write(remainder)
                    break
                if not chunk:
                    time.sleep(0.2)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            if process.stdout is not None:
                process.stdout.close()
    if status is None:
        status = "completed" if process.returncode == 0 else "failed"
    return {"status": status, "returncode": process.returncode, "seconds": round(time.monotonic() - started, 1)}


def gpu_report() -> dict:
    """GPU facts from nvidia-smi (no torch import needed in the parent process)."""
    try:
        output = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
                                capture_output=True, text=True, timeout=30, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return {"available": False}
    return {"available": bool(output), "devices": [line.strip() for line in output.splitlines() if line.strip()]}


def require_gpu(allow_cpu: bool) -> dict:
    report = gpu_report()
    if not report["available"] and not allow_cpu:
        raise SystemExit("No GPU visible (nvidia-smi). Enable the GPU accelerator; refusing to train on CPU.")
    return report


def environment_report() -> dict:
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "kaggle": {key: os.environ[key] for key in sorted(os.environ) if key.startswith("KAGGLE_") and "TOKEN" not in key
                   and "KEY" not in key and "SECRET" not in key},
        "gpu": gpu_report(),
    }


def pip_install(requirements: list[str], log_path: Path) -> None:
    """Install pinned requirements (Kaggle only; needs the kernel's internet setting)."""
    for requirement in requirements:
        if "==" not in requirement:
            raise ValueError(f"requirement is not pinned: {requirement}")
    command = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *requirements]
    with Path(log_path).open("ab") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)


def pip_freeze(path: Path) -> None:
    result = subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True, text=True, check=False)
    Path(path).write_text(result.stdout, encoding="utf-8")


def csv_to_jsonl(source: Path, destination: Path) -> list[dict]:
    """Copy a per-epoch metrics CSV (Ultralytics results.csv, Lightning metrics.csv) to JSON lines."""
    rows: list[dict] = []
    if not Path(source).is_file():
        return rows
    with Path(source).open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            clean = {}
            for key, value in row.items():
                key = (key or "").strip()
                if not key or value is None or value.strip() == "":
                    continue
                try:
                    clean[key] = float(value)
                except ValueError:
                    clean[key] = value.strip()
            rows.append(clean)
    with Path(destination).open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, sort_keys=True) + "\n")
    return rows


def hash_files(paths: list[Path], relative_to: Path) -> list[dict]:
    return [{"path": Path(p).relative_to(relative_to).as_posix(), "sha256": sha256_file(p), "bytes": Path(p).stat().st_size}
            for p in sorted(paths) if Path(p).is_file()]


def script_sha256() -> str:
    return sha256_file(Path(sys.argv[0]).resolve()) if Path(sys.argv[0]).is_file() else ""
