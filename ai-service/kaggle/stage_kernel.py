"""Stage a single-file Kaggle script kernel folder for candidate C1 or C2 (local only; no network).

Kaggle script kernels are one file, so this inlines ``kaggle_runtime.py`` into the candidate
script, writes the reviewed run overrides into RUN_CONFIG_OVERRIDES, and renders a private,
GPU-enabled kernel-metadata.json that attaches the private dataset (and, for a resume, the
previous kernel's output). Pushing the folder (``kaggle kernels push -p <folder>``) needs owner
approval and is never done by this script.

    python ai-service/kaggle/stage_kernel.py --candidate c1 --kaggle-user <user> --output <dir> \\
        [--mode smoke|full] [--set key=value ...] [--resume]
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CANDIDATES = {
    "c1": {"script": "c1_yolo11_seg.py", "slug": "panel-reader-c1-yolo11-seg", "title": "panel-reader c1 yolo11-seg"},
    "c2": {"script": "c2_rfdetr.py", "slug": "panel-reader-c2-rfdetr", "title": "panel-reader c2 rfdetr"},
}
DATASET_SLUG = "dcm772-v2-trainval"
IMPORT_LINE = "from kaggle_runtime import *  # noqa: F401,F403  (inlined by stage_kernel.py)"
OVERRIDES_LINE = "RUN_CONFIG_OVERRIDES: dict = {}"
KAGGLE_USER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,49}$")


def script_defaults(source: str) -> dict:
    """The candidate's DEFAULTS literal (the only keys an override may set)."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "DEFAULTS" for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError("candidate script has no DEFAULTS literal")


def parse_overrides(pairs: list[str], defaults: dict) -> dict:
    overrides = {}
    for pair in pairs:
        key, separator, raw = pair.partition("=")
        if not separator or key not in defaults:
            raise ValueError(f"unknown override {pair!r}; allowed keys: {sorted(defaults)}")
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        if type(value) is not type(defaults[key]) and not (isinstance(defaults[key], float) and isinstance(value, int)):
            raise ValueError(f"override {key} must be {type(defaults[key]).__name__}, got {value!r}")
        overrides[key] = value
    return overrides


def inline_runtime(candidate_source: str, runtime_source: str) -> str:
    if candidate_source.count(IMPORT_LINE) != 1:
        raise ValueError("candidate script must contain the kaggle_runtime import line exactly once")
    runtime_body = runtime_source.replace("from __future__ import annotations\n", "", 1)
    block = "# ---- begin inlined kaggle_runtime.py ----\n" + runtime_body.rstrip() + "\n# ---- end inlined kaggle_runtime.py ----"
    return candidate_source.replace(IMPORT_LINE, block)


def stage(candidate: str, kaggle_user: str, output: Path, mode: str, pairs: list[str], resume: bool) -> dict:
    if candidate not in CANDIDATES:
        raise ValueError(f"candidate must be one of {sorted(CANDIDATES)}")
    if not KAGGLE_USER_PATTERN.match(kaggle_user):
        raise ValueError(f"not a Kaggle username: {kaggle_user!r}")
    spec = CANDIDATES[candidate]
    source = (HERE / spec["script"]).read_text(encoding="utf-8")
    defaults = script_defaults(source)
    overrides = {"mode": mode, **parse_overrides(pairs, defaults)}
    if mode not in {"smoke", "full"}:
        raise ValueError("mode must be smoke or full")
    if resume:
        overrides["resume_from"] = "auto"
    if overrides.get("size", "medium") not in {"nano", "small", "medium"}:
        raise ValueError("RF-DETR size must be nano, small or medium (the Apache-2.0 sizes)")
    if overrides.get("allow_cpu"):
        raise ValueError("allow_cpu is for local debugging only; a staged kernel must train on GPU")
    if source.count(OVERRIDES_LINE) != 1:
        raise ValueError("candidate script must contain the RUN_CONFIG_OVERRIDES line exactly once")
    staged = inline_runtime(source, (HERE / "kaggle_runtime.py").read_text(encoding="utf-8"))
    staged = staged.replace(OVERRIDES_LINE, f"RUN_CONFIG_OVERRIDES: dict = {overrides!r}")
    compile(staged, spec["script"], "exec")
    output = Path(output)
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"refusing to write into non-empty {output}")
    output.mkdir(parents=True, exist_ok=True)
    (output / spec["script"]).write_text(staged, encoding="utf-8")
    metadata = json.loads((HERE / "kernel-metadata.template.json").read_text(encoding="utf-8"))
    metadata.update(id=f"{kaggle_user}/{spec['slug']}", title=spec["title"], code_file=spec["script"],
                    dataset_sources=[f"{kaggle_user}/{DATASET_SLUG}"],
                    kernel_sources=[f"{kaggle_user}/{spec['slug']}"] if resume else [])
    if metadata["is_private"] is not True or metadata["enable_gpu"] is not True:
        raise ValueError("kernel metadata must stay private and GPU-enabled")
    (output / "kernel-metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    record = {"candidate": candidate, "kernel": metadata["id"], "overrides": overrides,
              "scriptSha256": hashlib.sha256(staged.encode("utf-8")).hexdigest(), "folder": str(output)}
    (output.parent / f"{output.name}.stage.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage a Kaggle script kernel folder (does not push)")
    parser.add_argument("--candidate", required=True, choices=sorted(CANDIDATES))
    parser.add_argument("--kaggle-user", required=True)
    parser.add_argument("--output", required=True, type=Path, help="new, empty folder")
    parser.add_argument("--mode", default="smoke", choices=["smoke", "full"])
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override a DEFAULTS value")
    parser.add_argument("--resume", action="store_true",
                        help="attach the previous version of this kernel and resume from its last checkpoint")
    arguments = parser.parse_args(argv)
    try:
        record = stage(arguments.candidate, arguments.kaggle_user, arguments.output, arguments.mode, arguments.set,
                       arguments.resume)
    except (ValueError, OSError, SyntaxError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
