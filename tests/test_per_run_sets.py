"""A study that compares ways of preparing the same images (16-bit thermal frames as min-max, CLAHE, ... packages):
every run trains on its own package and is evaluated on the same frames prepared its own way, and the runs still
pair. Covers the training template on Kaggle (one dataset, several packages), the evaluation template ({dir} in a
set's path, images named without extension) and the per-run job that passes the run's data.yaml."""
import importlib.util
import json
import re
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

from runboard import home

PKG = Path(__file__).resolve().parents[1] / "runboard"


@pytest.fixture
def rbhome(tmp_path, monkeypatch):
    monkeypatch.setattr(home, "HOME", tmp_path / ".rb")
    monkeypatch.setattr(home, "CONFIG", tmp_path / ".rb" / "config.yaml")


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- training on Kaggle

def test_kaggle_finds_the_runs_own_package_among_several(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(PKG))  # the template imports rb.py from its own folder
    train = load(PKG / "templates" / "runboard_train.py", "train_t")
    inp = tmp_path / "input"
    for key in ("clahe", "minmax", "percentile"):  # one dataset: the zip of data/packages
        (inp / "study-data" / key).mkdir(parents=True)
        (inp / "study-data" / key / "data.yaml").write_text("names: [person]\n")
    for key in ("clahe", "minmax", "percentile"):
        assert train.find_on_kaggle(f"data/packages/{key}/data.yaml", inp) == inp / "study-data" / key / "data.yaml"
    (inp / "other" / "clahe").mkdir(parents=True)  # the same package twice: no guessing
    (inp / "other" / "clahe" / "data.yaml").write_text("names: [person]\n")
    with pytest.raises(SystemExit, match="equally well"):
        train.find_on_kaggle("data/packages/clahe/data.yaml", inp)
    with pytest.raises(SystemExit, match="not found"):
        train.find_on_kaggle("data/packages/flir/data.yaml", inp)


# ---------------------------------------------------------------- packaging

def test_is_junk_recognises_caches_and_system_files():
    from runboard.backends.kaggle import is_junk
    assert is_junk("labels/train.cache")
    assert is_junk("a/__pycache__/x.pyc")
    assert not is_junk("images/x.png")
    assert is_junk("Thumbs.db")
    assert not is_junk("cache/notes.txt")


def test_zip_folder_leaves_out_forbidden_and_junk_files(tmp_path):
    from runboard.backends.kaggle import KaggleBackend
    src = tmp_path / "data"
    for rel in ("images/a.png", "labels/train.cache", "labels/a.txt", "images/test/b.png"):
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    dst = tmp_path / "out.zip"
    KaggleBackend.zip_folder(src, dst, [re.compile(r"(^|/)test/")], say=lambda *_: None)
    with zipfile.ZipFile(dst) as z:
        assert sorted(z.namelist()) == ["images/a.png", "labels/a.txt"]


def test_the_template_pins_a_relative_out_path_before_changing_directory(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(PKG))
    train = load(PKG / "templates" / "runboard_train.py", "train_out")
    cwd = tmp_path / "project"
    assert train.resolve_out("runs/remote", cwd) == cwd / "runs/remote"
    absolute = tmp_path / "elsewhere"
    assert train.resolve_out(str(absolute), cwd) == absolute


# ---------------------------------------------------------------- evaluation

def study(root: Path) -> None:
    """Two packages of the same 20 frames: PNGs prepared one way, JPEGs another."""
    for key, ext in (("minmax", "png"), ("flir", "jpg")):
        d = root / "data" / "packages" / key
        (d / "images" / "val").mkdir(parents=True)
        for i in range(20):
            (d / "images" / "val" / f"frame{i:02d}.{ext}").write_bytes(b"x")
        (d / "data.yaml").write_text("train: images/train\nval: images/val\nnames: {0: person}\n")


def test_each_run_is_measured_on_its_own_package_and_the_runs_pair(tmp_path, monkeypatch, rbhome):
    np = pytest.importorskip("numpy")
    pytest.importorskip("ultralytics")
    from runboard import templating
    from runboard.hypotheses import Evidence, decide
    from runboard.project import Project
    root = tmp_path / "p"
    root.mkdir()
    (root / "runs.yaml").write_text("runs:\n  A: {seed: 0}\n  B: {seed: 0}\n")
    (root / "runboard.yaml").write_text("version: 2\nname: P\nruns: {file: runs.yaml, fields: [seed]}\n")
    (root / "plan.yaml").write_text("questions: []\n")
    study(root)
    templating.write(Project(root), "evaluate", {"data": "data/packages/minmax/data.yaml",
                                                 "sets": "val={dir}/images/val", "replicates": 50})
    mod = load(root / "scripts" / "evaluate.py", "evaluate_dir")
    monkeypatch.chdir(root)
    seen = {}

    def fake(weights, images, names, work):  # every frame has one person; run A finds 18, run B 6
        hit = 18 if "minmax" in images.as_posix() else 6
        files = sorted(images.iterdir())
        seen[weights.name] = images
        recs = [{"tp": np.full((1, 10), i < hit), "conf": np.array([0.9 if i < hit else 0.4]),
                 "pred_cls": np.array([0.0]), "target_cls": np.array([0.0]), "im_name": f.name}
                for i, f in enumerate(files)]
        return mod.table(recs, names), recs
    monkeypatch.setattr(mod, "per_image", fake)
    for run_id, key in (("A", "minmax"), ("B", "flir")):
        w = root / f"{run_id}.pt"
        w.write_bytes(run_id.encode())
        monkeypatch.setattr(sys, "argv", ["evaluate.py", "--run", run_id, "--weights", str(w),
                                          "--data", f"data/packages/{key}/data.yaml"])
        assert mod.main() == 0
    assert seen["A.pt"] == (root / "data/packages/minmax/images/val").resolve()
    assert seen["B.pt"] == (root / "data/packages/flir/images/val").resolve()
    plan = json.loads((root / "eval" / "resample-val.json").read_text())
    assert plan["ids"][:2] == ["frame00", "frame01"]  # no extension: frame00.png and frame00.jpg are one image
    a, b = (json.loads((root / "eval" / r / "val.json").read_text()) for r in "AB")
    assert a["resample"] == b["resample"] and a["images"].endswith("minmax/images/val")
    r = decide("A.val > B.val", Evidence(root, {"sets": ["val"]}), {})
    assert r["verdict"] == "supported"

    # {dir} without the run's data.yaml would measure every run on one package: refused
    monkeypatch.setattr(sys, "argv", ["evaluate.py", "--run", "A", "--weights", str(root / "A.pt")])
    with pytest.raises(SystemExit) as e:
        mod.main()
    assert "--data" in str(e.value)


def test_a_plan_written_with_extensions_keeps_its_names(tmp_path, monkeypatch, rbhome):
    from runboard import templating
    from runboard.project import Project
    root = tmp_path / "p"
    root.mkdir()
    (root / "runboard.yaml").write_text("version: 2\nname: P\nruns: {file: runs.yaml}\n")
    (root / "runs.yaml").write_text("runs: {}\n")
    (root / "plan.yaml").write_text("questions: []\n")
    templating.write(Project(root), "evaluate", {"sets": "val=data/val.txt"})
    mod = load(root / "scripts" / "evaluate.py", "evaluate_old")
    monkeypatch.chdir(root)
    assert mod.image_ids("val", ["a.jpg", "b.jpg"]) == ["a", "b"]
    (root / "eval").mkdir()
    (root / "eval" / "resample-val.json").write_text(json.dumps({"ids": ["a.jpg", "b.jpg"]}))
    assert mod.image_ids("val", ["b.jpg", "a.jpg"]) == ["b.jpg", "a.jpg"]


# ---------------------------------------------------------------- the dashboard's evaluate button

def test_the_evaluate_job_gets_the_runs_data_yaml(tmp_path, monkeypatch, rbhome):
    from runboard import wizard
    from runboard.project import Project
    from runboard.runtime import Runtime
    root = tmp_path / "study"
    study(root)
    wizard.create({"path": str(root), "kind": "research", "name": "Inputs", "backends": ["local", "kaggle"],
                   "research": {"packages": [{"key": "minmax", "data": "data/packages/minmax/data.yaml"},
                                             {"key": "flir", "data": "data/packages/flir/data.yaml"}],
                                "model": "yolov8s.pt",
                                "designs": [{"type": "transfer", "seeds": "0, 1"}],
                                "protocol": {"sets": "val={dir}/images/val"}}})
    m = yaml.safe_load((root / "runboard.yaml").read_text())
    assert m["data"]["packages"] == [{"key": "data", "dir": "data/packages"}]  # one dataset, both packages
    assert m["backends"]["kaggle"]["setup"][0].startswith("pip install -q ultralytics==")
    cmds = []
    monkeypatch.setattr(Runtime, "_new_job", lambda self, p, kind, title, cmd: cmds.append(cmd))
    Runtime().start_job(Project(root), "evaluate", "R2s1")
    assert "--run R2s1 --weights" in cmds[0] and cmds[0].endswith('--data "data/packages/flir/data.yaml"')


def test_resume_finds_the_stopped_attempts_checkpoint(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(PKG))
    train = load(PKG / "templates" / "runboard_train.py", "train_resume")
    inp = tmp_path / "input"
    given = inp / "study-r1s1" / "R1s1" / "weights"
    given.mkdir(parents=True)
    (given / "last.pt").write_bytes(b"w")
    assert train.find_checkpoint(str(inp / "study-r1s1" / "R1s1"), "R1s1", inp) == given / "last.pt"
    elsewhere = inp / "notebooks" / "me" / "study-r1s1" / "R1s1" / "weights"  # Kaggle mounted it elsewhere
    elsewhere.mkdir(parents=True)
    (elsewhere / "last.pt").write_bytes(b"w")
    import shutil
    shutil.rmtree(inp / "study-r1s1")
    assert train.find_checkpoint(str(inp / "study-r1s1" / "R1s1"), "R1s1", inp) == elsewhere / "last.pt"
    with pytest.raises(SystemExit, match="no checkpoint"):
        train.find_checkpoint(str(inp / "gone" / "R2"), "R2", inp)


def test_a_wizard_project_can_resume_on_kaggle(tmp_path, monkeypatch, rbhome):
    from runboard import wizard
    root = tmp_path / "study"
    study(root)
    wizard.create({"path": str(root), "kind": "research", "name": "Inputs", "backends": ["kaggle"],
                   "research": {"packages": [{"key": "minmax", "data": "data/packages/minmax/data.yaml"},
                                             {"key": "flir", "data": "data/packages/flir/data.yaml"}],
                                "model": "yolov8s.pt", "designs": [{"type": "variants", "seeds": "0"}],
                                "protocol": {"sets": "val={dir}/images/val"}}})
    m = yaml.safe_load((root / "runboard.yaml").read_text())
    assert m["backends"]["kaggle"]["resume"] == "python -u runboard_train.py --run {id} --resume {resume}"
