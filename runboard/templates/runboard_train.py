"""YOLO training script written by the runboard project wizard. Trains one run of runboard_runs.yaml.

    python runboard_train.py --run yolo11n-s0

Works locally and on Kaggle (finds the dataset under /kaggle/input and copies it to fast local disk first).
Locally it runs inside .runboard-tmp/work, so Ultralytics' model downloads stay out of the project folder.
Progress goes to runboard through rb.py; results land in <out>/<run-name>/ with summary.json for the dashboard.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rb  # noqa: E402

ON_KAGGLE = Path("/kaggle/input").exists()


def dataset_root(yaml_path: Path) -> Path:
    cfg = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    p = cfg.get("path")
    if p and Path(p).is_absolute() and Path(p).exists():
        return Path(p)
    return (yaml_path.parent / p).resolve() if p else yaml_path.parent


def find_on_kaggle(rel: str, root: Path = Path("/kaggle/input")) -> Path:
    """The run's own data.yaml under /kaggle/input (Kaggle unzips uploads). One dataset can hold several packages
    (packages/minmax/data.yaml, packages/clahe/data.yaml, ...): the file whose path ends with the longest part of the
    run's path wins, and a tie is an error rather than a guess."""
    want = Path(rel).parts
    hits = sorted(root.rglob(want[-1]))
    if not hits:
        raise SystemExit(f"{want[-1]} not found under {root} — is the dataset attached?")
    for k in range(len(want), 1, -1):
        same = [h for h in hits if h.parts[-k:] == want[-k:]]
        if len(same) == 1:
            return same[0]
        if len(same) > 1:
            raise SystemExit(f"{rel}: {len(same)} files under {root} match it equally well: "
                             + ", ".join(str(h) for h in same[:4]))
    if len(hits) == 1:  # a dataset that is one package, unzipped at its root
        return hits[0]
    raise SystemExit(f"{rel} not found under {root}: {len(hits)} files called {want[-1]} there, none in its folder")


def copy_fast(src: Path, dst: Path) -> None:
    files = [p for p in src.rglob("*") if p.is_file()]
    for d in {dst / p.parent.relative_to(src) for p in files}:
        d.mkdir(parents=True, exist_ok=True)
    rb.stage(f"Copying dataset to local disk ({len(files)} files)")
    with ThreadPoolExecutor(32) as ex:
        list(ex.map(lambda p: shutil.copyfile(p, dst / p.relative_to(src)), files))


def prepare_data(rel: str) -> Path:
    """Returns a data.yaml whose 'path' points at a real local folder."""
    if ON_KAGGLE:
        src_yaml = find_on_kaggle(rel)
        root = src_yaml.parent
        work = Path("/tmp/rb-data")
        if not work.exists():
            copy_fast(root, work)
        root, src_yaml = work, work / src_yaml.name
    else:
        src_yaml = (HERE / rel).resolve()
        root = dataset_root(src_yaml)
    cfg = yaml.safe_load(src_yaml.read_text(encoding="utf-8"))
    cfg["path"] = str(root)
    out = Path(os.environ.get("TMPDIR", "/tmp" if ON_KAGGLE else HERE / ".runboard-tmp")) / "data.yaml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return out


def resolve_out(out: str, cwd: Path) -> Path:
    """The --out path as an absolute path: the script changes into a scratch folder, so a relative path (the SSH
    backend passes "--out runs/remote") must be pinned to the folder the user ran it from first."""
    p = Path(out)
    return p if p.is_absolute() else (cwd / p).resolve()


def find_checkpoint(resume: str, name: str, root: Path = Path("/kaggle/input")) -> Path:
    """The stopped attempt's last.pt. runboard passes /kaggle/input/<stopped kernel>/<run name>; Kaggle may mount the
    kernel's output elsewhere under /kaggle/input, so the run's own weights/last.pt is looked for there too."""
    p = Path(resume)
    if (p / "weights" / "last.pt").is_file():
        return p / "weights" / "last.pt"
    if p.is_file() and p.name == "last.pt":
        return p
    base = p if p.is_dir() else root
    hits = sorted(base.rglob(f"{name}/weights/last.pt"), key=lambda f: f.stat().st_mtime) if base.is_dir() else []
    if not hits:
        raise SystemExit(f"no checkpoint to resume from: {resume} has no {name}/weights/last.pt (did Kaggle keep the "
                         "stopped version's output?) — start the run again instead")
    return hits[-1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--out", default="/kaggle/working" if ON_KAGGLE else str(HERE / "runs" / "local"))
    ap.add_argument("--resume", default="", help="carry on from a stopped attempt: its output folder (runboard passes "
                    "it when you press Resume on a stopped run)")
    ap.add_argument("--smoke", action="store_true", help="one short epoch on a few images, nothing kept: try the "
                    "data, the model and the settings before a real run (and before it costs cloud quota)")
    a = ap.parse_args()
    doc = yaml.safe_load((HERE / "runboard_runs.yaml").read_text(encoding="utf-8"))
    spec = {**(doc.get("defaults") or {}), **doc["runs"][a.run]}
    name = a.run

    rb.stage("Preparing data")
    data = prepare_data(spec["data"])
    out = resolve_out(a.out, Path.cwd())
    if not ON_KAGGLE:  # Ultralytics downloads the model and its AMP check into the cwd: keep them out of the project
        work = HERE / ".runboard-tmp" / "work"
        work.mkdir(parents=True, exist_ok=True)
        os.chdir(work)
    from ultralytics import YOLO

    if a.resume and not a.smoke:  # the stopped attempt's folder, copied where this one writes, then Ultralytics' resume
        ckpt = find_checkpoint(a.resume, name)
        run_dir = out / name
        if ckpt.parent.parent.resolve() != run_dir.resolve():
            rb.stage(f"Copying the stopped attempt from {ckpt.parent.parent}")
            shutil.copytree(ckpt.parent.parent, run_dir, dirs_exist_ok=True)
        rb.stage(f"Resuming from {ckpt.name} of {name}")
        model = YOLO(run_dir / "weights" / "last.pt")
        rb.ultralytics(model)
        t0 = time.time()
        model.train(resume=True)
        return finish(a, spec, data, out, name, t0, resumed=True)
    rb.stage(f"Loading {spec['model']}")
    model = YOLO(spec["model"])
    if a.smoke:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="rb-smoke-") as tmp:
            model.train(data=str(data), epochs=1, imgsz=min(int(spec.get("imgsz", 640)), 320), batch=2, fraction=0.02,
                        val=False, plots=False, workers=0, seed=0, project=tmp, name="smoke", verbose=False,
                        device=0 if _cuda() else "cpu", **(spec.get("train") or {}))
        print(f"smoke test passed: {a.run} trains ({spec['model']}, {spec['data']})")
        return 0
    rb.ultralytics(model)
    t0 = time.time()
    model.train(data=str(data), epochs=int(spec.get("epochs", 50)), imgsz=int(spec.get("imgsz", 640)),
                batch=spec.get("batch", 16), seed=int(spec.get("seed", 0)), deterministic=True,
                project=str(out), name=name, exist_ok=True, verbose=False, device=0 if _cuda() else "cpu",
                **(spec.get("train") or {}))  # any other Ultralytics setting the run sets (an ablation, say)
    return finish(a, spec, data, out, name, t0)


def finish(a, spec: dict, data: Path, out: Path, name: str, t0: float, resumed: bool = False) -> int:
    """The final validation of best.pt and summary.json, after a run or a resumed run."""
    from ultralytics import YOLO
    hours = (time.time() - t0) / 3600
    run_dir = out / name
    rb.stage("Final validation of best.pt")
    res = YOLO(run_dir / "weights" / "best.pt").val(data=str(data), verbose=False, plots=False,
                                                    project=str(run_dir), name="final", exist_ok=True)
    best_epoch = None
    try:
        import csv
        with open(run_dir / "results.csv", encoding="utf-8") as f:
            rows = [{k.strip(): v for k, v in r.items()} for r in csv.DictReader(f)]
        best_epoch = int(float(max(rows, key=lambda r: float(r["metrics/mAP50-95(B)"]))["epoch"]))
    except Exception:
        pass
    summary = {"map50_95": round(100 * float(res.box.map), 2), "map50": round(100 * float(res.box.map50), 2),
               "precision": round(float(res.box.mp), 4), "recall": round(float(res.box.mr), 4),
               "best_epoch": best_epoch, "epochs": int(spec.get("epochs", 50)), "hours": round(hours, 2),
               "resumed": resumed,  # then hours is only this attempt's
               "per_class": {res.names[int(c)]: {"map50_95": float(res.box.maps[int(c)])} for c in res.box.ap_class_index}}
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    rb.done(f"mAP50-95 {summary['map50_95']} · mAP50 {summary['map50']}")
    print(f"done: {run_dir}")
    return 0


def _cuda() -> bool:
    try:
        import torch
        return torch.cuda.is_available()
    except ImportError:
        return False


if __name__ == "__main__":
    raise SystemExit(main())
