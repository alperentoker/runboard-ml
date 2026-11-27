"""What still has to be true before a pre-registered plan is locked.

Every item is computed from the project's files and state; one broken item never hides the others.
"""
from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

from .errors import Invalid
from .hypotheses import Evidence

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
CHECK_KEYS = ("leaks", "duplicates", "label_errors", "missing_images")


def _item(key: str, state: str, detail: str, action: str | None = None) -> dict:
    return {"key": key, "state": state, "detail": str(detail), "action": action}


def _rel(project, path: Path | None) -> str:
    if path is None:
        return "?"
    try:
        return path.relative_to(project.root).as_posix()
    except ValueError:
        return str(path)


def _params(project) -> dict | None:
    """The evaluate template's PARAMS, written by templating.render with pprint.pformat."""
    f = project.root / "scripts" / "evaluate.py"
    if not f.is_file():
        return None
    try:
        tree = ast.parse(f.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PARAMS" for t in node.targets):
            try:
                value = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                return None
            return value if isinstance(value, dict) else None
    return None


def _data_folder(data) -> str:
    if not data:
        return "."
    p = Path(str(data))
    return (p.parent if p.suffix else p).as_posix()


def _set_path(project, run_id: str, set_name: str, params: dict | None) -> Path | None:
    tpl = ((params or {}).get("sets") or {}).get(set_name)
    if not isinstance(tpl, str):
        return None
    folder = _data_folder(project.spec(run_id).get("data"))
    return project.root / tpl.replace("{dir}", folder)


def _stems(path: Path | None) -> list[str]:
    if path is None:
        return []
    if path.suffix.lower() == ".txt":
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        return sorted(Path(line.strip()).stem for line in lines if line.strip())
    if path.is_dir():
        return sorted(p.stem for p in path.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXT)
    return []


def _exists_nonempty(path: Path | None) -> bool:
    if path is None:
        return False
    if path.suffix.lower() == ".txt":
        try:
            return path.is_file() and bool(path.read_text(encoding="utf-8").strip())
        except OSError:
            return False
    if path.is_file():
        return path.stat().st_size > 0
    return path.is_dir() and any(path.iterdir())


def _changed_count(root: Path) -> int:
    try:
        r = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return sum(1 for line in r.stdout.splitlines() if line.strip())
    except (OSError, subprocess.TimeoutExpired):
        return 0


def _git(project) -> dict:
    from . import prereg
    info = prereg.git_info(project.root)
    if not info:
        return _item("git", "warn", "no git repository")
    if not info.get("dirty"):
        return _item("git", "ok", f"commit {str(info.get('commit') or '')[:10]}")
    n = _changed_count(project.root)
    return _item("git", "missing", f"{n} changed files" if n else "uncommitted changes")


def _runs(project) -> list[str]:
    return [r for r in project.run_ids() if not project.is_extra(r)]


def _sets(project) -> dict:
    params = _params(project)
    if params is None:
        return _item("sets", "warn", "no evaluation script")
    ev = Evidence(project.root, project.pl.get("protocol") or {})
    runs = _runs(project)
    if not runs:
        return _item("sets", "ok", "no runs")
    if not ev.sets:
        return _item("sets", "ok", "no sets")
    missing = []
    for run_id in runs:
        for s in ev.sets:
            path = _set_path(project, run_id, s, params)
            if not _exists_nonempty(path):
                missing.append(f"{run_id} {s}: {_rel(project, path)}")
    if missing:
        return _item("sets", "missing", "; ".join(missing[:3]))
    return _item("sets", "ok", f"{len(runs)} runs × {len(ev.sets)} sets")


def _same_frames(project) -> dict:
    params = _params(project)
    if params is None:
        return _item("same_frames", "warn", "no evaluation script")
    ev = Evidence(project.root, project.pl.get("protocol") or {})
    runs = _runs(project)
    if len(runs) < 2:
        return _item("same_frames", "ok", "one run")
    if not ev.sets:
        return _item("same_frames", "ok", "no sets")
    for s in ev.sets:
        stems = [(r, _stems(_set_path(project, r, s, params))) for r in runs]
        for i in range(len(stems)):
            for j in range(i + 1, len(stems)):
                if stems[i][1] != stems[j][1]:
                    return _item("same_frames", "missing", f"{s}: {stems[i][0]} and {stems[j][0]} differ")
    return _item("same_frames", "ok", f"{len(runs)} runs")


def _resample(project) -> dict:
    params = _params(project)
    if params is None:
        return _item("resample", "missing", "no evaluation script", "write_resample")
    ev = Evidence(project.root, project.pl.get("protocol") or {})
    runs = _runs(project)
    if not runs:
        return _item("resample", "ok", "no runs")
    if not ev.sets:
        return _item("resample", "ok", "no sets")
    first = runs[0]
    pdir = project.root / str((project.pl.get("protocol") or {}).get("dir") or "eval")
    for s in ev.sets:
        f = pdir / f"resample-{s}.json"
        if not f.is_file():
            return _item("resample", "missing", f"{s}: resample-{s}.json missing", "write_resample")
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001 — one broken plan is a missing plan
            return _item("resample", "missing", f"{s}: {e}", "write_resample")
        got = sorted(Path(str(i)).stem for i in (data.get("ids") or []))
        want = sorted(_stems(_set_path(project, first, s, params)))
        if got != want:
            return _item("resample", "missing", f"{s}: ids differ", "write_resample")
    return _item("resample", "ok", f"{len(ev.sets)} sets")


def _check(project) -> dict:
    f = project.root / "reports" / "check.json"
    jobs = project.m.get("jobs") or {}
    if not f.is_file():
        if "check" in jobs:
            return _item("check", "missing", "not run", "job:check")
        return _item("check", "warn", "no check job")
    data = json.loads(f.read_text(encoding="utf-8"))
    summary = data.get("summary") or {}
    bad = {k: summary.get(k, "?") for k in CHECK_KEYS if summary.get(k) != 0}
    if bad:
        return _item("check", "missing", ", ".join(f"{k} {v}" for k, v in bad.items()))
    return _item("check", "ok", "no problems")


def _smoke(project) -> dict:
    d = project.state.dir / "jobs"
    rec, code = d / "smoke.json", d / "smoke.code"
    if not rec.is_file():
        return _item("smoke", "missing", "not run", "smoke")
    try:
        ok = code.is_file() and code.read_text(encoding="utf-8").strip() == "0"
    except OSError:
        ok = False
    if not ok:
        return _item("smoke", "missing", "last smoke test failed")
    try:
        data = json.loads(rec.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — the code file already says it passed
        data = {}
    tokens = str(data.get("cmd") or "").split()
    run_id = next((tokens[i + 1] for i, t in enumerate(tokens[:-1]) if t == "--run"), None)
    return _item("smoke", "ok", f"passed for {run_id}" if run_id else "passed")


def _data(project) -> dict:
    m = project.m
    backends = m.get("backends") or {}
    kaggle = m.get("default_backend") == "kaggle" or "kaggle" in backends
    data = m.get("data") or {}
    packages = data.get("packages") or []
    if not kaggle or not packages:
        return _item("data", "ok", "not needed")
    datasets = project.state.datasets(data.get("datasets") or {})
    missing = [str(pk.get("key")) for pk in packages if pk.get("key") not in datasets]
    if missing:
        return _item("data", "missing", f"not on Kaggle: {', '.join(missing[:3])}", "page:data")
    return _item("data", "ok", "all packages on Kaggle")


def _lock(project) -> dict:
    return _item("lock", "ok", "locked") if project.locked else _item("lock", "missing", "not locked", "lock")


def check(project) -> list[dict]:
    """The readiness list, in the order the page shows it. A v1 project has no pre-registration to check."""
    if not getattr(project, "v2", False):
        return []
    out = []
    for key, fn in (("git", _git), ("sets", _sets), ("same_frames", _same_frames), ("resample", _resample),
                    ("check", _check), ("smoke", _smoke), ("data", _data), ("lock", _lock)):
        try:
            out.append(fn(project))
        except Exception as e:  # noqa: BLE001 — one broken item must not hide the rest
            out.append(_item(key, "warn", str(e)))
    return out


def write_resample(project) -> list[dict]:
    """Writes the missing resampling plans from the first planned run's set paths."""
    if project.locked:
        raise Invalid("already_locked")
    params = _params(project)
    if params is None:
        raise Invalid("no_evaluation_script")
    ev = Evidence(project.root, project.pl.get("protocol") or {})
    runs = _runs(project)
    if not runs:
        raise Invalid("no_runs")
    first = runs[0]
    try:
        replicates = int(params.get("replicates") or 200)
    except (TypeError, ValueError):
        replicates = 200
    root = project.root / str((project.pl.get("protocol") or {}).get("dir") or "eval")
    root.mkdir(parents=True, exist_ok=True)
    from . import rb
    for s in ev.sets:
        ids = sorted(_stems(_set_path(project, first, s, params)))
        f = root / f"resample-{s}.json"
        if f.is_file():
            try:
                old = json.loads(f.read_text(encoding="utf-8"))
                if sorted(Path(str(i)).stem for i in (old.get("ids") or [])) == ids:
                    continue
            except Exception:  # noqa: BLE001 — a broken plan is rewritten
                pass
        rb.resample_plan(s, ids, seed=0, replicates=replicates, root=str(root))
    return check(project)
