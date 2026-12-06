"""Candidate C1: YOLO11-seg panel segmentation on DCM772 v2 train/valid (Kaggle GPU script kernel).

Staged by ``stage_kernel.py``, which inlines ``kaggle_runtime`` and writes the owner-approved run
settings into RUN_CONFIG_OVERRIDES. Never run on the Panel Reader host: it installs packages and
downloads the Ultralytics base weights (AGPL-3.0; private use only, owner decision 2).

Session flow (parent process):
  GPU guard -> pinned installs -> locate + verify the private package (SHA-256 per file, train/valid
  only) -> config/env dump -> training in a child process bounded by the deadline (resumable from
  the previous kernel version's last.pt) -> metrics JSONL -> checkpoint SHA-256 -> ONNX export from
  best.pt (+ onnxruntime load check) -> provenance.json. Outputs go to /kaggle/working/c1/.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
from pathlib import Path

from kaggle_runtime import *  # noqa: F401,F403  (inlined by stage_kernel.py)

CANDIDATE = "C1-yolo11-seg"
DEFAULTS = {
    "model": "yolo11s-seg.pt",        # recommended size: s (n is the cheaper fallback)
    "imgsz": 1024,
    "epochs": 150,
    "patience": 40,
    "batch": 8,
    "seed": 20261206,
    "workers": 2,
    "budget_hours": 4.0,              # whole session; training stops early enough to export
    "reserve_minutes": 25,
    "mode": "full",                   # "smoke": 16 train / 8 valid images, 1 epoch
    "resume_from": "",                # "auto": previous kernel version attached as a kernel source
    "allow_cpu": False,
    "input_root": "/kaggle/input",
    "work_root": "/kaggle/working/c1",
    "data_root": "/tmp/panel-reader-data",
    "weights_dir": "/tmp/panel-reader-weights",   # base-weight download location (not saved as output)
}
RUN_CONFIG_OVERRIDES: dict = {}
PINNED = ["ultralytics==8.3.230", "onnx==1.20.1", "onnxruntime==1.22.1"]
BASE_WEIGHTS_SOURCE = "https://github.com/ultralytics/assets/releases (downloaded by ultralytics 8.3.176)"
LICENCES = {"code+weights": "AGPL-3.0 (Ultralytics); private use only, owner decision 2",
            "data": "DCM772: personal use only, owner decision 16"}


def config() -> dict:
    return {**DEFAULTS, **RUN_CONFIG_OVERRIDES}


def child_train(cfg: dict, data_yaml: str) -> None:
    """Runs in the child process: Ultralytics training (fresh or resumed)."""
    import numpy as np
    import torch
    from ultralytics import YOLO

    random.seed(cfg["seed"])
    np.random.seed(cfg["seed"])
    torch.manual_seed(cfg["seed"])
    last = Path(cfg["work_root"]) / "train" / "weights" / "last.pt"
    if cfg["resume"] and last.is_file():
        YOLO(str(last)).train(resume=True)
        return
    YOLO(cfg["model"]).train(
        data=data_yaml, epochs=cfg["epochs"], patience=cfg["patience"], imgsz=cfg["imgsz"], batch=cfg["batch"],
        seed=cfg["seed"], deterministic=True, workers=cfg["workers"], device=0 if not cfg["allow_cpu"] else "cpu",
        project=cfg["work_root"], name="train", exist_ok=True, plots=True, save_period=-1, single_cls=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", help="internal: path of the child config JSON")
    arguments = parser.parse_args(argv)
    if arguments.child:
        payload = json.loads(Path(arguments.child).read_text(encoding="utf-8"))
        child_train(payload["config"], payload["data_yaml"])
        return 0

    cfg = config()
    deadline = Deadline(cfg["budget_hours"], cfg["reserve_minutes"])
    work = Path(cfg["work_root"])
    work.mkdir(parents=True, exist_ok=True)
    started = utc_now()
    gpu = require_gpu(cfg["allow_cpu"])
    pip_install(PINNED, work / "pip-install.log")
    pip_freeze(work / "pip-freeze.txt")

    manifest_path = find_package_manifest(Path(cfg["input_root"]))
    root = materialize_package(manifest_path, Path(cfg["data_root"]))
    shutil.copyfile(manifest_path, work / "input-package-manifest.json")
    package_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if cfg["mode"] == "smoke":
        root = make_subset(root, Path(cfg["data_root"]) / "smoke", train=16, valid=8)
        cfg.update(epochs=1, patience=1)
    data_yaml = runtime_data_yaml(root)

    cfg["resume"] = False
    if cfg["resume_from"]:
        if cfg["resume_from"] == "auto":
            cfg["resume_from"] = str(find_resume_dir(Path(cfg["input_root"]), "c1", "train/weights/last.pt"))
        previous = Path(cfg["resume_from"]) / "train"
        if not (previous / "weights" / "last.pt").is_file():
            raise SystemExit(f"resume_from has no train/weights/last.pt: {previous}")
        shutil.copytree(previous, work / "train", dirs_exist_ok=True)
        cfg["resume"] = True

    import importlib.metadata as metadata

    versions = {name: metadata.version(name) for name in ("ultralytics", "torch", "torchvision", "onnx", "onnxruntime")}
    run_config = {"candidate": CANDIDATE, "config": cfg, "pinned": PINNED, "versions": versions,
                  "environment": environment_report(), "scriptSha256": script_sha256(), "startedUtc": started,
                  "dataRoot": str(root), "package": package_manifest["source"],
                  "packageArchiveSha256": package_manifest["archiveSha256"]}
    write_json(work / "run-config.json", run_config)

    weights_cwd = Path(cfg["weights_dir"])
    weights_cwd.mkdir(parents=True, exist_ok=True)
    child_config = work / "child-config.json"
    write_json(child_config, {"config": cfg, "data_yaml": str(data_yaml)})
    outcome = run_with_deadline([sys.executable, str(Path(sys.argv[0]).resolve()), "--child", str(child_config)],
                                deadline.training_seconds_left(), work / "train.log", cwd=weights_cwd)
    print(f"training: {outcome}", flush=True)

    run_dir = work / "train"
    metrics = csv_to_jsonl(run_dir / "results.csv", work / "metrics.jsonl")
    best = run_dir / "weights" / "best.pt"
    onnx_record, export_error = None, None
    if best.is_file():
        try:
            from ultralytics import YOLO

            exported = YOLO(str(best)).export(format="onnx", imgsz=cfg["imgsz"], opset=17, simplify=False,
                                              dynamic=False)
            onnx_path = Path(exported)
            import onnxruntime as ort

            session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
            onnx_record = {"path": onnx_path.relative_to(work).as_posix(), "sha256": sha256_file(onnx_path),
                           "bytes": onnx_path.stat().st_size, "opset": 17, "imgsz": cfg["imgsz"],
                           "inputs": [[i.name, i.shape] for i in session.get_inputs()],
                           "outputs": [[o.name, o.shape] for o in session.get_outputs()]}
        except Exception as error:  # record and keep the checkpoints; export can be redone locally
            export_error = f"{type(error).__name__}: {error}"
    base = weights_cwd / cfg["model"]
    provenance = {
        "candidate": CANDIDATE, "status": outcome["status"], "training": outcome, "startedUtc": started,
        "finishedUtc": utc_now(), "sessionHours": round(deadline.elapsed_hours(), 3), "gpu": gpu,
        "seed": cfg["seed"], "mode": cfg["mode"], "resumedFrom": cfg["resume_from"] or None,
        "baseWeights": {"file": cfg["model"], "source": BASE_WEIGHTS_SOURCE,
                        "sha256": sha256_file(base) if base.is_file() else None},
        "dataset": {"packageArchiveSha256": package_manifest["archiveSha256"], "splits": ["train", "valid"],
            "leakCheck": package_manifest["leakCheck"]["result"], "source": package_manifest["source"],
            "testSplit": "not present in the package; evaluated only on the Panel Reader host"},
        "checkpoints": hash_files(list((run_dir / "weights").glob("*.pt")), work),
        "onnx": onnx_record, "exportError": export_error, "epochsLogged": len(metrics), "finalMetrics": metrics[-1] if metrics else None,
        "scriptSha256": run_config["scriptSha256"], "versions": versions, "licences": LICENCES,
    }
    write_json(work / "provenance.json", provenance)
    print(json.dumps({"status": outcome["status"], "onnx": bool(onnx_record), "epochs": len(metrics)}), flush=True)
    return 0 if outcome["status"] in {"completed", "time_limited"} and best.is_file() else 1


if __name__ == "__main__":
    os.environ.setdefault("PYTHONHASHSEED", str(DEFAULTS["seed"]))
    raise SystemExit(main())
