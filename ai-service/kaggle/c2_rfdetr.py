"""Candidate C2: RF-DETR (Apache-2.0 size) panel boxes on DCM772 v2 train/valid (Kaggle GPU script kernel).

Staged by ``stage_kernel.py`` (inlines ``kaggle_runtime`` and the owner-approved RUN_CONFIG_OVERRIDES).
Never run on the Panel Reader host: it installs packages and downloads RF-DETR COCO base weights.

Recommended size: Medium (576 px, the resolution of the Phase 2 browser RF-DETR preprocessing);
Small (512) is the cheaper fallback, Nano (384) the smallest. All three are Apache-2.0 in rfdetr
1.13.0. RF-DETR reads the COCO boxes in train/ and valid/_annotations.coco.json (it prefers COCO
when that file exists, so the YOLO polygon labels in the same package are ignored).

Session flow: GPU guard -> pinned installs -> verify package -> config/env dump -> training in a
child process bounded by the deadline (``last.ckpt`` written every epoch; resumable from a previous
kernel version) -> metrics JSONL -> checkpoint SHA-256 -> ONNX export from
checkpoint_best_total.pth (or best EMA/regular after a deadline stop; + onnxruntime load check) -> provenance.json, under /kaggle/working/c2/.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from kaggle_runtime import *  # noqa: F401,F403  (inlined by stage_kernel.py)

CANDIDATE = "C2-rfdetr"
SIZES = {"nano": ("RFDETRNano", 384, "rf-detr-nano.pth"), "small": ("RFDETRSmall", 512, "rf-detr-small.pth"),
         "medium": ("RFDETRMedium", 576, "rf-detr-medium.pth")}
DEFAULTS = {
    "size": "medium",
    "epochs": 100,
    "batch_size": 4,
    "grad_accum_steps": 4,            # effective batch 16
    "lr": 1e-4,
    "early_stopping_patience": 15,
    "seed": 20261206,
    "num_workers": 2,
    "budget_hours": 5.0,
    "reserve_minutes": 25,
    "mode": "full",                   # "smoke": 16 train / 8 valid images, 1 epoch
    "resume_from": "",                # "auto": previous kernel version attached as a kernel source
    "allow_cpu": False,
    "input_root": "/kaggle/input",
    "work_root": "/kaggle/working/c2",
    "data_root": "/tmp/panel-reader-data",
    "weights_dir": "/tmp/panel-reader-weights",
}
RUN_CONFIG_OVERRIDES: dict = {}
BEST_CHECKPOINTS = ("checkpoint_best_total.pth", "checkpoint_best_ema.pth", "checkpoint_best_regular.pth")
PINNED = ["rfdetr[train,onnx]==1.13.0", "onnx==1.20.1", "onnxruntime==1.22.1"]
BASE_WEIGHTS_SOURCE = "https://repo.roboflow.com/rfdetr/<size>_coco/checkpoint_best_regular.pth (downloaded by rfdetr 1.13.0)"
LICENCES = {"code+weights": "Apache-2.0 (rfdetr 1.13.0; Nano/Small/Medium COCO weights)",
            "data": "DCM772: personal use only, owner decision 16"}


def config() -> dict:
    cfg = {**DEFAULTS, **RUN_CONFIG_OVERRIDES}
    if cfg["size"] not in SIZES:
        raise SystemExit(f"size must be one of {sorted(SIZES)} (Apache-2.0 sizes only)")
    return cfg


def model_class(cfg: dict):
    import rfdetr

    return getattr(rfdetr, SIZES[cfg["size"]][0])


def child_train(cfg: dict, dataset_dir: str) -> None:
    output_dir = Path(cfg["work_root"]) / "train"
    model = model_class(cfg)(resolution=SIZES[cfg["size"]][1])
    kwargs = dict(dataset_dir=dataset_dir, output_dir=str(output_dir), epochs=cfg["epochs"],
                  batch_size=cfg["batch_size"], grad_accum_steps=cfg["grad_accum_steps"], lr=cfg["lr"],
                  seed=cfg["seed"], num_workers=cfg["num_workers"], early_stopping=True,
                  early_stopping_patience=cfg["early_stopping_patience"], tensorboard=False, run_test=False)
    last = output_dir / "last.ckpt"
    if cfg["resume"] and last.is_file():
        kwargs["resume"] = str(last)
    model.train(**kwargs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", help="internal: path of the child config JSON")
    arguments = parser.parse_args(argv)
    if arguments.child:
        payload = json.loads(Path(arguments.child).read_text(encoding="utf-8"))
        child_train(payload["config"], payload["dataset_dir"])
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
        cfg.update(epochs=1)

    cfg["resume"] = False
    if cfg["resume_from"]:
        if cfg["resume_from"] == "auto":
            cfg["resume_from"] = str(find_resume_dir(Path(cfg["input_root"]), "c2", "train/last.ckpt"))
        previous = Path(cfg["resume_from"]) / "train"
        if not (previous / "last.ckpt").is_file():
            raise SystemExit(f"resume_from has no train/last.ckpt: {previous}")
        shutil.copytree(previous, work / "train", dirs_exist_ok=True)
        cfg["resume"] = True

    import importlib.metadata as metadata

    versions = {name: metadata.version(name) for name in ("rfdetr", "torch", "torchvision", "onnx", "onnxruntime",
                                                          "pytorch_lightning")}
    run_config = {"candidate": CANDIDATE, "config": cfg, "pinned": PINNED, "versions": versions,
                  "environment": environment_report(), "scriptSha256": script_sha256(), "startedUtc": started,
                  "dataRoot": str(root), "package": package_manifest["source"],
                  "packageArchiveSha256": package_manifest["archiveSha256"]}
    write_json(work / "run-config.json", run_config)

    weights_cwd = Path(cfg["weights_dir"])
    weights_cwd.mkdir(parents=True, exist_ok=True)
    os.environ["RF_HOME"] = str(weights_cwd)  # rfdetr 1.13.0 weight cache; kept out of /kaggle/working outputs
    child_config = work / "child-config.json"
    write_json(child_config, {"config": cfg, "dataset_dir": str(root)})
    outcome = run_with_deadline([sys.executable, str(Path(sys.argv[0]).resolve()), "--child", str(child_config)],
                                deadline.training_seconds_left(), work / "train.log", cwd=weights_cwd)
    print(f"training: {outcome}", flush=True)

    run_dir = work / "train"
    metrics = csv_to_jsonl(run_dir / "metrics.csv", work / "metrics.jsonl")
    # checkpoint_best_total.pth is written only when fit ends normally; a deadline stop leaves the
    # per-track best checkpoints, which are the fallback for export.
    best = next((run_dir / name for name in BEST_CHECKPOINTS if (run_dir / name).is_file()), run_dir / BEST_CHECKPOINTS[0])
    onnx_record, export_error = None, None
    if best.is_file():
        try:
            model = model_class(cfg).from_checkpoint(str(best))
            onnx_path = Path(model.export(output_dir=str(work / "onnx"), format="onnx", opset_version=17))
            import onnxruntime as ort

            session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
            onnx_record = {"path": onnx_path.relative_to(work).as_posix(), "sha256": sha256_file(onnx_path),
                           "bytes": onnx_path.stat().st_size, "opset": 17, "resolution": SIZES[cfg["size"]][1],
                           "inputs": [[i.name, i.shape] for i in session.get_inputs()],
                           "outputs": [[o.name, o.shape] for o in session.get_outputs()]}
        except Exception as error:  # record and keep the checkpoints; export can be redone locally
            export_error = f"{type(error).__name__}: {error}"
    base = weights_cwd / SIZES[cfg["size"]][2]
    provenance = {
        "candidate": CANDIDATE, "size": cfg["size"], "status": outcome["status"], "training": outcome,
        "startedUtc": started, "finishedUtc": utc_now(), "sessionHours": round(deadline.elapsed_hours(), 3),
        "gpu": gpu, "seed": cfg["seed"], "mode": cfg["mode"], "resumedFrom": cfg["resume_from"] or None,
        "baseWeights": {"file": base.name, "source": BASE_WEIGHTS_SOURCE.replace("<size>", cfg["size"]),
                        "sha256": sha256_file(base) if base.is_file() else None},
        "dataset": {"packageArchiveSha256": package_manifest["archiveSha256"], "splits": ["train", "valid"],
                    "leakCheck": package_manifest["leakCheck"]["result"], "source": package_manifest["source"],
                    "testSplit": "not present in the package; evaluated only on the Panel Reader host"},
        "checkpoints": hash_files([p for p in run_dir.glob("*") if p.suffix in {".pth", ".ckpt"}], work),
        "exportedFrom": best.name if onnx_record else None, "onnx": onnx_record, "exportError": export_error, "epochsLogged": len(metrics),
        "finalMetrics": metrics[-1] if metrics else None, "scriptSha256": run_config["scriptSha256"],
        "versions": versions, "licences": LICENCES,
    }
    write_json(work / "provenance.json", provenance)
    print(json.dumps({"status": outcome["status"], "onnx": bool(onnx_record), "epochs": len(metrics)}), flush=True)
    return 0 if outcome["status"] in {"completed", "time_limited"} and best.is_file() else 1


if __name__ == "__main__":
    os.environ.setdefault("PYTHONHASHSEED", str(DEFAULTS["seed"]))
    raise SystemExit(main())
