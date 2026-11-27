"""New-project wizard: browse folders, inspect a folder, and write a ready runboard project from a few answers.

Three kinds of project:
- "yolo": no code needed. runboard writes runboard_train.py (+ rb.py) and a runs file from the chosen dataset,
  models, epochs and seeds.
- "research": a YOLO project planned as a pre-registered study: questions, experiment designs, an evaluation
  protocol and hypotheses (research.py), with plan.yaml and the evaluation scripts.
- "script": the user's own training script; each run is a set of command-line arguments.
"""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import shutil
import string
import subprocess
from datetime import datetime
from pathlib import Path

import yaml

from .errors import Invalid
from .project import MANIFEST, slugify

HERE = Path(__file__).resolve().parent
RUNS_FILE = "runboard_runs.yaml"
YOLO_MODELS = [f"{f}{s}.pt" for f in ("yolo11", "yolo26", "yolov8") for s in "nsmlx"]
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "env", ".idea", ".vscode", "runs", "wandb"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
TEMP_DIRS = {"work", "tmp", "temp", "scratch", ".runboard-tmp", ".runboard-backup"}
MAX_IDS = 200000
GITIGNORE_LINES = ("runs/", ".runboard-tmp/", ".runboard-backup/", "*.pt", "__pycache__/")
LAST_NOTES: dict[str, list[str]] = {}


# ------------------------------------------------------------ folder browser

def roots() -> list[dict]:
    out = [{"name": "~", "path": str(Path.home())}]
    for name in ("Desktop", "Documents", "Downloads"):
        p = Path.home() / name
        if p.exists():
            out.append({"name": name, "path": str(p)})
    if os.name == "nt":
        out += [{"name": f"{d}:", "path": f"{d}:\\"} for d in string.ascii_uppercase if Path(f"{d}:\\").exists()]
    else:
        out.append({"name": "/", "path": "/"})
    return out


def commands(root: Path) -> list[str]:
    """Everything an existing runboard.yaml would run on this computer, shown before the project is added: a project
    brings commands with it, like a Makefile does."""
    try:
        m = yaml.safe_load((root / MANIFEST).read_text(encoding="utf-8")) or {}
    except Exception as e:
        return [f"(runboard.yaml could not be read: {e})"]
    out = [f"{name}: {(cfg or {}).get('command')}" for name, cfg in (m.get("backends") or {}).items()
           if name == "local" and (cfg or {}).get("command")]
    out += [f"job {k}: {v.get('cmd')}" for k, v in (m.get("jobs") or {}).items() if isinstance(v, dict)]
    if (m.get("results") or {}).get("after"):
        out.append(f"after a run: {m['results']['after']}")
    return out


def listdir(path: str) -> dict:
    p = Path(path).expanduser().resolve()
    if not p.is_dir():
        raise Invalid("not_folder", path=p)
    dirs = []
    try:
        for c in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if c.is_dir() and not c.name.startswith((".", "$")):
                dirs.append({"name": c.name, "path": str(c), "project": (c / MANIFEST).exists()})
    except PermissionError:
        pass
    return {"path": str(p), "parent": str(p.parent) if p.parent != p else None, "dirs": dirs[:500],
            "project": (p / MANIFEST).exists()}


# ------------------------------------------------------------ inspection

def _walk(root: Path, max_depth: int = 4, limit: int = 4000):
    n = 0
    for dp, dns, fns in os.walk(root):
        rel = Path(dp).relative_to(root)
        dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith(".")]
        if len(rel.parts) >= max_depth:
            dns[:] = []
        for f in fns:
            n += 1
            if n > limit:
                return
            yield Path(dp) / f


def _rel(p: Path, root: Path) -> str:
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        return p.as_posix()


def _ids_hash(stems: list[str]) -> str | None:
    """A fingerprint of a split's frames: the same frames prepared in another format share it."""
    if not stems or len(stems) > MAX_IDS:  # no frames (a missing split) is not "the same frames" as another
        return None
    return hashlib.sha256("\n".join(sorted(stems)).encode("utf-8")).hexdigest()


def _labels_count(folder: Path) -> int:
    """Labels sit beside images: the sibling folder with the last "images" part swapped for "labels"."""
    parts = list(folder.parts)
    for i in range(len(parts) - 1, -1, -1):
        if parts[i] == "images":
            parts[i] = "labels"
            break
    else:
        return 0
    lab = Path(*parts)
    if not lab.is_dir():
        return 0
    try:
        with os.scandir(lab) as it:
            return sum(1 for e in it if e.is_file() and e.name.endswith(".txt"))
    except OSError:
        return 0


def _folder_split(folder: Path) -> dict:
    images, exts, stems = 0, set(), []
    if folder.is_dir():
        try:
            with os.scandir(folder) as it:
                for e in it:
                    if e.is_file():
                        ext = Path(e.name).suffix.lower()
                        if ext in IMAGE_EXTS:
                            images += 1
                            exts.add(ext)
                            stems.append(Path(e.name).stem)
        except OSError:
            pass
    return {"images": images, "labels": _labels_count(folder), "ext": sorted(exts), "ids": _ids_hash(stems)}


def _list_split(path: Path) -> dict:
    stems = []
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line:
                stems.append(Path(line).stem)
    except OSError:
        pass
    return {"images": len(stems), "labels": 0, "ext": [], "ids": _ids_hash(stems)}


def _split_info(value, root: Path) -> dict:
    if not isinstance(value, str):
        return {"images": 0, "labels": 0, "ext": [], "ids": None, "path": None}
    p = Path(value)
    if not p.is_absolute():
        p = root / p
    info = _list_split(p) if p.suffix.lower() == ".txt" and p.is_file() else _folder_split(p)
    info["path"] = _rel(p, root)
    return info


def _dataset_root(yaml_path: Path, cfg: dict) -> Path:
    """Same rule as runboard_train.py: an absolute existing path, else relative to the YAML, else the YAML folder."""
    p = cfg.get("path")
    if p:
        pp = Path(str(p))
        if pp.is_absolute() and pp.exists():
            return pp
        return yaml_path.parent / pp
    return yaml_path.parent


def _package(yaml_path: Path, root: Path, cfg: dict, rel: str) -> dict:
    droot = _dataset_root(yaml_path, cfg)
    splits = {}
    for name in ("train", "val", "test"):
        if name in cfg:
            splits[name] = _split_info(cfg[name], droot)
    if "test" not in splits:
        test_dir = droot / "images" / "test"
        if test_dir.is_dir():
            info = _folder_split(test_dir)
            info["detected"] = True
            info["path"] = _rel(test_dir, droot)
            splits["test"] = info
    n = cfg["names"]
    classes = list(n.values()) if isinstance(n, dict) else list(n)
    valid = any(s["images"] for s in splits.values())
    reason = None if valid else "no images"
    if any(part in TEMP_DIRS for part in yaml_path.relative_to(root).parts[:-1]):
        valid, reason = False, "temporary folder"
    return {"file": rel, "dir": _rel(yaml_path.parent, root), "classes": classes,
            "root": _rel(droot, root), "splits": splits, "valid": valid, "reason": reason}


def _variant_groups(packages: list[dict]) -> list[dict]:
    """Valid packages whose train and val frames are the same: one dataset prepared several ways."""
    groups: dict[tuple, list[dict]] = {}
    for p in packages:
        if not p["valid"]:
            continue
        tr = p["splits"].get("train", {}).get("ids")
        va = p["splits"].get("val", {}).get("ids")
        if tr is None or va is None:
            continue
        groups.setdefault((tr, va), []).append(p)
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        splits = [name for name in ("train", "val", "test")
                  if all(m["splits"].get(name, {}).get("ids") is not None
                         and m["splits"].get(name, {}).get("ids") == members[0]["splits"].get(name, {}).get("ids")
                         for m in members)]
        out.append({"packages": [m["file"] for m in members], "splits": splits})
    return out


def _resample(root: Path, packages: list[dict]) -> list[dict]:
    """Existing resampling plans in eval/: which packages' split they were drawn from."""
    out = []
    ev = root / "eval"
    if not ev.is_dir():
        return out
    for f in sorted(ev.glob("resample-*.json")):
        try:
            plan = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(plan, dict):
            continue
        ids = plan.get("ids") or []
        h = _ids_hash([Path(str(i)).stem for i in ids])
        name = f.stem[len("resample-"):]
        matches = [p["file"] for p in packages
                   if p["valid"] and h is not None and p["splits"].get(name, {}).get("ids") == h]
        out.append({"set": name, "n": len(ids), "replicates": int(plan.get("replicates") or 0),
                    "seed": int(plan.get("seed") or 0), "matches": matches})
    return out


def _git(root: Path) -> dict:
    """Whether the folder is a repo, whether it is clean, and which runboard ignores are missing."""
    repo = (root / ".git").exists()
    clean = changes = None
    if repo:
        try:
            res = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True,
                                 timeout=5)
            if res.returncode == 0:
                changes = len([line for line in res.stdout.splitlines() if line.strip()])
                clean = changes == 0
        except Exception:
            pass
    lines = set()
    gi = root / ".gitignore"
    if gi.is_file():
        try:
            lines = {line.strip() for line in gi.read_text(encoding="utf-8", errors="ignore").splitlines()}
        except OSError:
            pass
    missing = []
    for want in ("runs/", ".runboard-tmp/", "*.pt", "__pycache__/"):
        ok = want in lines or (want == "runs/" and bool({"runs", "/runs/"} & lines))
        if not ok:
            missing.append(want)
    return {"repo": repo, "clean": clean, "changes": changes, "missing_ignores": missing}


def _gitignore_missing(root: Path) -> list[str]:
    """The ignore lines create() would add: only in a git repo, and only the ones .gitignore lacks."""
    if not (root / ".git").exists():
        return []
    lines = set()
    gi = root / ".gitignore"
    if gi.is_file():
        try:
            lines = {line.strip() for line in gi.read_text(encoding="utf-8", errors="ignore").splitlines()}
        except OSError:
            pass
    missing = []
    for want in GITIGNORE_LINES:
        ok = want in lines
        if want == "runs/":
            ok = ok or bool({"runs", "/runs", "/runs/"} & lines)
        if not ok:
            missing.append(want)
    return missing


def _resample_ids(root: Path, path: str, first_data: str) -> list[str] | None:
    """The image stems of an evaluation set, or None when its folder/list does not exist yet."""
    p = Path(path.replace("{dir}", Path(first_data).parent.as_posix()))
    if not p.is_absolute():
        p = root / p
    if p.suffix.lower() == ".txt":
        if not p.is_file():
            return None
        try:
            lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return None
        return sorted(Path(line.strip()).stem for line in lines if line.strip())
    if not p.is_dir():
        return None
    stems = []
    try:
        with os.scandir(p) as it:
            for e in it:
                if e.is_file() and Path(e.name).suffix.lower() in IMAGE_EXTS:
                    stems.append(Path(e.name).stem)
    except OSError:
        return None
    return sorted(stems)


def _write_resample_plans(root: Path, spec: dict, notes: list[str]) -> None:
    """Write the research protocol's resampling plans now, so the first evaluation finds them."""
    from . import rb, research
    r = spec.get("research") or {}
    pr = r.get("protocol") or {}
    try:
        sets = research.sets_of(pr)
    except Invalid:
        return
    pk = r.get("packages") or []
    if not pk or not pk[0].get("data"):
        return
    first = pk[0]["data"]
    reps = int(pr.get("replicates") or 200)
    for name, path in sets.items():
        ids = _resample_ids(root, path, first)
        if ids is None:
            notes.append(f"{name}: {path} does not exist yet; written by the first evaluation")
            continue
        try:
            rb.resample_plan(name, ids, seed=0, replicates=reps, root=str(root / "eval"))
        except ValueError as e:
            notes.append(f"{name}: {e}")


def _will_write(root: Path, spec: dict) -> list[str]:
    """The resampling plans create() would write, without writing them."""
    from . import research
    r = spec.get("research") or {}
    pr = r.get("protocol") or {}
    try:
        sets = research.sets_of(pr)
    except Invalid:
        return []
    pk = r.get("packages") or []
    if not pk or not pk[0].get("data"):
        return []
    first = pk[0]["data"]
    return [f"eval/resample-{name}.json" for name, path in sets.items()
            if _resample_ids(root, path, first) is not None]


def _backup_existing(root: Path) -> None:
    """Move the files create(overwrite=True) replaces into .runboard-backup/<stamp>/, keeping their paths."""
    rels = [MANIFEST, "plan.yaml", RUNS_FILE]
    old = root / MANIFEST
    if old.is_file():
        try:
            m = yaml.safe_load(old.read_text(encoding="utf-8")) or {}
            rf = (m.get("runs") or {}).get("file")
            if isinstance(rf, str) and rf.strip():
                rels.append(rf.strip())
        except Exception:
            pass
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = root / ".runboard-backup" / stamp
    for rel in dict.fromkeys(rels):
        p = Path(rel)
        if p.is_absolute():
            continue
        src = root / p
        if src.is_file():
            dst = backup / p
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))


def _package_key(file: str) -> str:
    """The YAML's folder name, as a short key: the same rule the wizard page uses."""
    name = Path(file).parent.name or "data"
    return re.sub(r"[^a-z0-9_]+", "_", name.lower())


def _join_rel(root: str, path: str) -> str:
    return "/".join(p for p in (root, path) if p and p != ".")


def research_defaults(scan: dict) -> dict:
    """The research spec the wizard starts from, built only from what scan() found."""
    packages = [p for p in scan.get("packages") or [] if p.get("valid")]
    by_file = {p["file"]: p for p in packages}
    groups = scan.get("variant_groups") or []
    group = groups[0] if groups else None
    ordered = [f for f in (group or {}).get("packages") or [] if f in by_file]
    ordered += [p["file"] for p in packages if p["file"] not in ordered]
    keys, seen = {}, set()
    for i, f in enumerate(ordered):
        k = _package_key(f)
        if k in seen:
            k += str(i)
        seen.add(k)
        keys[f] = k
    pk = [{"key": keys[f], "data": f} for f in ordered]

    if group:
        gfiles = [f for f in group.get("packages") or [] if f in keys]
        gkeys = [keys[f] for f in gfiles]
        # the baseline: the one package whose images are another kind (the camera's own JPEGs among converted PNGs,
        # say) is most likely the original; otherwise the last one
        ext = {f: tuple(((by_file[f].get("splits") or {}).get("train") or {}).get("ext") or ()) for f in gfiles}
        odd = [f for f in gfiles if sum(e == ext[f] for e in ext.values()) == 1]
        base = keys[odd[0]] if len(odd) == 1 and len(gfiles) > 2 else (gkeys[-1] if gkeys else "")
        designs = [{"type": "variants", "question": "S1", "packages": ", ".join(gkeys), "base": base, "seeds": "0"}]
    else:
        designs = [{"type": "transfer", "question": "S1", "packages": ", ".join(p["key"] for p in pk),
                    "seeds": "0"}]

    set_names, parts = [], []
    if group:
        first = by_file.get((group.get("packages") or [""])[0]) or {}
        for name in ("val", "test"):
            if name not in (group.get("splits") or []):
                continue
            path = ((first.get("splits") or {}).get(name) or {}).get("path")
            if path:
                parts.append(f"{name}={{dir}}/{path}")
                set_names.append(name)
    else:
        for p in pk:
            info = (by_file[p["data"]].get("splits") or {}).get("val") or {}
            if info.get("path"):
                parts.append(f"{p['key']}={_join_rel(by_file[p['data']].get('root') or '', info['path'])}")
                set_names.append(p["key"])
    sets = ", ".join(parts)

    reps = [int(r.get("replicates") or 0) for r in scan.get("resample") or [] if r.get("set") in set_names]
    replicates = max(reps) if reps else 1000

    ignored = scan.get("ignored") or []
    if group:
        n = len(group.get("packages") or [])
        dirs = [str(Path(f).parent) for f in group.get("packages") or []]
        common = posixpath.commonpath(dirs) if dirs else ""
        pnote = f"{n} packages with the same frames" + (f" ({common})" if common else "")
    else:
        pnote = f"{len(pk)} package{'s' if len(pk) != 1 else ''}"
    if ignored:
        shown = ", ".join(f"{i.get('file')} ({i.get('reason')})" for i in ignored[:3])
        pnote += f"; {len(ignored)} ignored: {shown}" + ("…" if len(ignored) > 3 else "")

    if group:
        shared = [s for s in ("val", "test") if s in (group.get("splits") or [])]
        snote = (f"from the shared {' and '.join(shared)} splits of the {len(group.get('packages') or [])} packages; "
                 "each run reads its own package ({dir})") if shared else "no shared val or test split"
    else:
        snote = "from the val split of each package" if set_names else "no package has a val split"
    matched = [r for r in scan.get("resample") or [] if r.get("set") in set_names]
    if matched:
        best = max(matched, key=lambda r: int(r.get("replicates") or 0))
        rnote = f"from eval/resample-{best.get('set')}.json"
    else:
        rnote = "default (no resampling plan found)"

    return {"packages": pk, "model": "yolo11s.pt", "epochs": 100, "imgsz": 640, "batch": 16,
            "questions": [{"id": "S1", "text": ""}], "designs": designs,
            "protocol": {"sets": sets, "sealed": "test" if "test" in set_names else "",
                         "metric": "map50_95", "replicates": replicates},
            "hypotheses": [{"id": "H1", "question": "S1", "text": "", "criterion": ""}],
            "check": True, "lock": False,
            "notes": {"packages": pnote, "sets": snote, "replicates": rnote}}


def scan(path: str) -> dict:
    """What is in the folder: scripts, YOLO packages and their splits, plans, git state, likely entry point."""
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        raise Invalid("not_folder", path=root)
    scripts, configs, uses_ultra = [], [], False
    packages = []
    for f in _walk(root):
        rel = f.relative_to(root).as_posix()
        if f.suffix == ".py":
            scripts.append(rel)
            try:
                head = f.read_text(encoding="utf-8", errors="ignore")[:20000]
                uses_ultra = uses_ultra or "ultralytics" in head
            except OSError:
                pass
        elif f.suffix in (".yaml", ".yml") and f.name != MANIFEST:
            try:
                cfg = yaml.safe_load(f.read_text(encoding="utf-8", errors="ignore")[:20000])
            except Exception:
                cfg = None
            if isinstance(cfg, dict) and "names" in cfg and ("train" in cfg or "val" in cfg):
                packages.append(_package(f, root, cfg, rel))
            else:
                configs.append(rel)
    packages.sort(key=lambda p: p["file"])
    valid = [p for p in packages if p["valid"]]
    train_like = sorted(scripts, key=lambda s: (not re.search(r"train", s, re.I), s.count("/"), s))
    req = next((r for r in ("requirements.txt", "environment.yml", "pyproject.toml") if (root / r).exists()), None)
    result = {"path": str(root), "name": root.name, "has_manifest": (root / MANIFEST).exists(),
              "commands": commands(root) if (root / MANIFEST).exists() else [],
              "scripts": train_like[:200],
              "datasets": [{"file": p["file"], "classes": p["classes"]} for p in valid][:50],
              "packages": packages[:50],
              "ignored": [{"file": p["file"], "reason": p["reason"]} for p in packages if not p["valid"]],
              "variant_groups": _variant_groups(packages),
              "resample": _resample(root, packages),
              "git": _git(root),
              "configs": configs[:100], "ultralytics": uses_ultra, "requirements": req,
              "suggest": "yolo" if valid else ("script" if scripts else "yolo")}
    result["research_defaults"] = research_defaults(result)
    return result


# ------------------------------------------------------------ generation

def _pip_ultralytics() -> str:
    """Train in the cloud with the Ultralytics this computer has: the evaluation runs here, and mAP moves between
    versions. Without a local copy, the newest."""
    from importlib import metadata
    try:
        return f"pip install -q ultralytics=={metadata.version('ultralytics')}"
    except metadata.PackageNotFoundError:
        return "pip install -q ultralytics"


def _run_id(model: str, seed: int, seeds: list[int]) -> str:
    stem = Path(model).stem
    return f"{stem}-s{seed}" if len(seeds) > 1 or seed else stem


def build(spec: dict) -> dict[str, str]:
    """Answers -> {relative file name: content}. Pure: nothing is written."""
    return build_all(spec)[0]


def build_all(spec: dict) -> tuple[dict[str, str], dict | None]:
    """The files, and for a research project what the wizard shows about its plan (runs, groups, suggestions)."""
    root = Path(spec["path"]).expanduser().resolve()
    research_meta = None
    if spec.get("kind") == "research":  # a YOLO project underneath; research.build adds the plan to it
        r = spec.get("research") or {}
        pk = r.get("packages") or []
        if not pk:
            raise Invalid("research", problem="add at least one data package (a YOLO data.yaml)")
        spec = {**spec, "yolo": {"data": pk[0]["data"] if pk else None, "models": [r.get("model") or "yolo11s.pt"],
                                 "seeds": [0], "epochs": r.get("epochs", 100), "imgsz": r.get("imgsz", 640),
                                 "batch": r.get("batch", 16), "exclude_test": True}}
    name = (spec.get("name") or root.name).strip()
    key = slugify(spec.get("id") or name)
    kind = spec.get("kind", "yolo")
    backends = [b for b in spec.get("backends", ["local"]) if b in ("local", "kaggle", "ssh", "slurm")] or ["local"]
    m: dict = {"name": name, "id": key}
    if spec.get("description"):
        m["description"] = spec["description"]
    if spec.get("color"):
        m["color"] = spec["color"]
    files: dict[str, str] = {}

    if kind in ("yolo", "research"):
        y = spec.get("yolo") or {}
        data = y.get("data")
        if not data or not (root / data).exists():
            raise Invalid("choose_dataset")
        models = [x for x in y.get("models", []) if x in YOLO_MODELS] or ["yolo11n.pt"]
        seeds = sorted({int(s) for s in (y.get("seeds") or [0])})
        runs = {_run_id(mo, s, seeds): {"model": mo, "seed": s} for mo in models for s in seeds}
        dkey = slugify(Path(data).parent.name if Path(data).parent.name else root.name)
        files[RUNS_FILE] = ("# Runs of this project (written by the runboard wizard; edit freely).\n" + yaml.safe_dump(
            {"defaults": {"data": data, "dataset": dkey, "epochs": int(y.get("epochs", 50)), "imgsz": int(y.get("imgsz", 640)),
                          "batch": int(y.get("batch", 16)), "seed": 0}, "runs": runs},
            sort_keys=False, allow_unicode=True, default_flow_style=None))
        files["runboard_train.py"] = (HERE / "templates" / "runboard_train.py").read_text(encoding="utf-8")
        files["rb.py"] = (HERE / "rb.py").read_text(encoding="utf-8")
        m["runs"] = {"file": RUNS_FILE, "section": "runs", "defaults": "defaults", "name": "{id}",
                     "fields": ["model", "seed", "epochs"],
                     "extras": {"prefix": "X", "fields": {"model": {"choices": YOLO_MODELS, "default": models[0]},
                                                          "seed": {"int": [0, 99], "default": 0},
                                                          "epochs": {"int": [1, 1000], "default": int(y.get("epochs", 50))}}}}
        m["backends"] = {}
        if "local" in backends:
            m["backends"]["local"] = {"command": '"{python}" -u runboard_train.py --run {id}', "output_dir": "runs/local"}
        if "kaggle" in backends:
            m["backends"]["kaggle"] = {
                "kernel": f"{key[:30]}-" + "{id|lower}",
                "files": {"runboard_train.py": "runboard_train.py", "rb.py": "rb.py", RUNS_FILE: RUNS_FILE},
                "setup": [_pip_ultralytics()], "command": "python -u runboard_train.py --run {id}",
                "resume": "python -u runboard_train.py --run {id} --resume {resume}",
                "accelerator": "NvidiaTeslaT4", "internet": True, "output_dir": "runs/kaggle"}
            ds_root = Path(data).parent.as_posix() or "."
            m["data"] = {"field": "dataset", "packages": [{"key": dkey, "dir": ds_root}],
                         "forbid": ['(^|/)test(/|$)'] if y.get("exclude_test", True) else [],
                         "dataset_prefix": f"{key[:30]}-"}
        m["results"] = {"report": "{out}/summary.json",
                        "metrics": {"primary": "map50_95", "secondary": "map50", "best_epoch": "best_epoch",
                                    "epochs": "epochs", "hours": "hours"},
                        "labels": {"primary": "mAP50-95", "secondary": "mAP50"}, "final": "{out}/summary.json",
                        "per_class": {"path": "per_class", "metric": "map50_95", "scale": 100},
                        "curves": {"file": "{out}/results.csv", "format": "ultralytics"}}
        m["tables"] = [{"title": {"en": "All runs", "tr": "Bütün koşular"}, "runs": list(runs)}]
        m["jobs"] = {"smoke": {"title": {"en": "Smoke test: one short epoch", "tr": "Duman testi: kısa bir epoch"},
                               "cmd": '"{python}" -u runboard_train.py --run {id} --smoke', "per_run": True}}
    else:
        s = spec.get("script") or {}
        script = s.get("file")
        if not script or not (root / script).is_file():
            raise Invalid("choose_script")
        runs = {}
        for r in s.get("runs") or []:
            rid = slugify(r["id"]) if (r.get("id") or "").strip() else f"run{len(runs) + 1}"
            runs[rid] = {"args": r.get("args", "")}
        if not runs:
            raise Invalid("add_run")
        files[RUNS_FILE] = ("# Runs of this project (written by the runboard wizard; edit freely).\n"
                            + yaml.safe_dump({"runs": runs}, sort_keys=False, allow_unicode=True))
        m["runs"] = {"file": RUNS_FILE, "section": "runs", "name": "{id}", "fields": ["args"]}
        m["backends"] = {}
        if not (root / "rb.py").exists():  # the helper the script reports progress and results with; yours is kept
            files["rb.py"] = (HERE / "rb.py").read_text(encoding="utf-8")
        if "local" in backends:
            m["backends"]["local"] = {"command": f'"{{python}}" -u {script} {{args}}', "output_dir": s.get("output_dir") or "runs/local"}
        if "kaggle" in backends:
            extra = [f for f in s.get("files", []) if (root / f).is_file()]
            m["backends"]["kaggle"] = {
                "kernel": f"{key[:30]}-" + "{id|lower}", "files": {f: f for f in [script, *extra, "rb.py"]},
                "setup": [f"pip install -q {p}" for p in s.get("pip", []) if re.fullmatch(r"[\w.\-\[\],=<>~ ]+", p)],
                "command": f"python -u {script} {{args}}", "accelerator": "NvidiaTeslaT4", "internet": True,
                "output_dir": "runs/kaggle"}
            if s.get("data_dir"):
                dk = slugify(Path(s["data_dir"]).name)
                m["data"] = {"field": "dataset", "packages": [{"key": dk, "dir": s["data_dir"]}], "dataset_prefix": f"{key[:30]}-"}
                files[RUNS_FILE] = files[RUNS_FILE].replace("runs:\n", f"defaults:\n  dataset: {dk}\nruns:\n", 1)
                m["runs"]["defaults"] = "defaults"
        res = {}
        if s.get("report"):  # rb.report() writes {out}/summary.json; any JSON the script writes works
            res |= {"report": s["report"], "metrics": {"primary": s.get("metric", "score")},
                    "labels": {"primary": s.get("metric", "score")}}
        if s.get("curves"):  # a CSV the script writes, one row an epoch: every column a curve under its name
            res["curves"] = {"file": s["curves"], "epoch": s.get("epoch_column") or "epoch"}
        if res:
            m["results"] = res
    r = spec.get("remote") or {}
    for name in ("ssh", "slurm"):  # a machine over SSH, a SLURM cluster's login node (backends/remote.py)
        if name not in backends:
            continue
        if not str(r.get("host") or "").strip():
            raise Invalid("remote_config", backend=name, problem="give the host: an alias from ~/.ssh/config or user@host")
        if kind in ("yolo", "research"):
            cmd, out, setup = '"{python}" -u runboard_train.py --run {id} --out runs/remote', "runs/remote/{name}", \
                [_pip_ultralytics()]
        else:
            s = spec.get("script") or {}
            cmd, out, setup = f'"{{python}}" -u {s.get("file")} {{args}}', f'{s.get("output_dir") or "runs/local"}/{{name}}', \
                [f"pip install -q {p}" for p in s.get("pip", []) if re.fullmatch(r"[\w.\-\[\],=<>~ ]+", p)]
        cfg = {"host": str(r["host"]).strip(), "workdir": r.get("workdir") or "~/runboard/{project}",
               "python": r.get("python") or "python3", **({"setup": setup} if setup else {}), "command": cmd,
               "output": out, "output_dir": f"runs/{name}"}
        if name == "slurm":
            cfg["sbatch"] = {k: r.get(k) or d for k, d in (("partition", None), ("gres", "gpu:1"), ("time", "12:00:00"))
                             if r.get(k) or d}
        m["backends"][name] = cfg
    if kind == "research":
        from . import research
        research_meta = research.build(spec, files, m, root, "runboard_train.py", RUNS_FILE)
        research_meta["will_write"] = _will_write(root, spec)
        research_meta["gitignore_add"] = _gitignore_missing(root)
        m = {"version": 2, **{k: v for k, v in m.items() if k != "version"}}
    elif kind == "script" and spec.get("research"):  # your own code, pre-registered: plan.yaml around your runs
        from . import research
        research_meta = research.plan_for_code(spec, files, m, yaml.safe_load(files[RUNS_FILE])["runs"])
        m = {"version": 2, **{k: v for k, v in m.items() if k != "version"}}
    m["default_backend"] = spec.get("default_backend") if spec.get("default_backend") in m["backends"] else next(iter(m["backends"]))
    files[MANIFEST] = ("# runboard project (written by the wizard). Reference: docs/manifest.md in the runboard repository.\n"
                       + yaml.safe_dump(m, sort_keys=False, allow_unicode=True, width=120))
    return files, research_meta


def create(spec: dict, overwrite: bool = False) -> Path:
    root = Path(spec["path"]).expanduser().resolve()
    if overwrite and (root / "plan.lock.json").exists():
        raise Invalid("already_locked")
    files, meta = build_all(spec)
    if meta and meta["problems"]:
        raise Invalid("criterion", problem="; ".join(f"{k}: {v}" for k, v in meta["problems"].items()))
    clash = [f for f in files if (root / f).exists() and f in (MANIFEST, RUNS_FILE, "plan.yaml")]
    if clash and not overwrite:
        raise FileExistsError(f"Already exists: {', '.join(clash)}")
    if overwrite:
        _backup_existing(root)
    for rel, content in files.items():
        dst = root / rel
        if dst.exists() and rel not in (MANIFEST, RUNS_FILE):
            shutil.copy2(dst, dst.with_suffix(dst.suffix + ".bak"))
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8", newline="\n")
    notes: list[str] = []
    if spec.get("kind") == "research":
        _write_resample_plans(root, spec, notes)
    LAST_NOTES[str(root)] = notes
    missing = _gitignore_missing(root)
    if missing:
        gi = root / ".gitignore"
        old = gi.read_text(encoding="utf-8", errors="ignore") if gi.is_file() else ""
        if old and not old.endswith("\n"):
            old += "\n"
        gi.write_text(old + "# runboard\n" + "".join(f"{line}\n" for line in missing), encoding="utf-8", newline="\n")
    if meta and (spec.get("research") or {}).get("lock"):  # pre-registered from the first minute
        from .prereg import lock
        from .project import Project
        lock(Project(root), "wizard")
    return root
