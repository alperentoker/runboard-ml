import json
import re
import zipfile

import pytest

from runboard import home, wizard
from runboard.backends.kaggle import KaggleBackend
from runboard.errors import Invalid
from runboard.project import Project


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(home, "HOME", tmp_path / ".rb")
    root = tmp_path / "birds"
    for split in ("train", "val", "test"):
        (root / "data" / "images" / split).mkdir(parents=True)
        (root / "data" / "images" / split / "a.jpg").write_bytes(b"x")
    (root / "data" / "birds.yaml").write_text("path: .\ntrain: images/train\nval: images/val\ntest: images/test\nnames: {0: bird}\n")
    (root / "notes.py").write_text("print(1)\n")
    return root


def test_scan_finds_dataset(folder):
    sc = wizard.scan(str(folder))
    assert sc["datasets"] == [{"file": "data/birds.yaml", "classes": ["bird"]}]
    assert sc["suggest"] == "yolo" and not sc["has_manifest"]


def test_yolo_project_end_to_end(folder):
    spec = {"path": str(folder), "name": "Birds", "kind": "yolo", "backends": ["local", "kaggle"],
            "yolo": {"data": "data/birds.yaml", "models": ["yolo11n.pt", "yolo11s.pt"], "seeds": [0, 1], "epochs": 3}}
    wizard.create(spec)
    with pytest.raises(FileExistsError):
        wizard.create(spec)
    p = Project(folder)
    assert sorted(p.run_ids()) == ["yolo11n-s0", "yolo11n-s1", "yolo11s-s0", "yolo11s-s1"]
    info = p.info("yolo11n-s1")
    assert info["ready"] and info["name"] == "yolo11n-s1" and info["epochs"] == 3
    assert "runboard_train.py --run yolo11n-s1" in p.render(p.m["backends"]["local"]["command"], info)
    # data: the folder is zipped at upload time without the test split
    row = p.catalog()[0]
    z = KaggleBackend.zip_folder(__import__("pathlib").Path(row["_dir"]), p.state.dir / "x.zip",
                                 [re.compile(r) for r in p.m["data"]["forbid"]], say=lambda *_: None)
    names = zipfile.ZipFile(z).namelist()
    assert "birds.yaml" in names and "images/train/a.jpg" in names and not any("test" in n for n in names)
    # kernel embeds the generated trainer, rb.py and the runs file
    kb = KaggleBackend()
    p.state.set_dataset(row["_key"], "birds-data")
    folder_k = p.state.dir / "k"
    kb.build(p, "yolo11n-s0", p.info("yolo11n-s0"), folder_k, "someone")
    code = (folder_k / "run.py").read_text()
    compile(code, "run.py", "exec")
    # the run is told its name and its output folder, inside /kaggle/working that comes home into output_dir
    assert "os.environ['RUNBOARD_RUN'] = \"yolo11n-s0\"" in code
    assert f"os.environ['RUNBOARD_OUT'] = \"/kaggle/working/{p.info('yolo11n-s0')['name']}\"" in code
    files = json.loads(json.loads(re.search(r"FILES = json.loads\((.*)\)\n", code)[1]))
    assert set(files) == {"runboard_train.py", "rb.py", "runboard_runs.yaml"}
    meta = json.loads((folder_k / "kernel-metadata.json").read_text())
    assert meta["dataset_sources"] == ["someone/birds-data"] and meta["is_private"]


def test_script_project(folder):
    spec = {"path": str(folder), "kind": "script", "backends": ["local"],
            "script": {"file": "notes.py", "runs": [{"id": "Fast LR", "args": "--lr 0.1"}, {"id": "", "args": "--lr 0.01"}]}}
    files = wizard.build(spec)
    wizard.create(spec)
    p = Project(folder)
    assert p.run_ids() == ["fast-lr", "run2"]
    assert p.render(p.m["backends"]["local"]["command"], p.info("fast-lr")).endswith("notes.py --lr 0.1")
    assert "runboard.yaml" in files


def test_bad_specs(folder):
    with pytest.raises(ValueError):
        wizard.build({"path": str(folder), "kind": "yolo", "yolo": {"data": "missing.yaml"}})
    with pytest.raises(ValueError):
        wizard.build({"path": str(folder), "kind": "script", "script": {"file": "nope.py", "runs": [{"id": "a"}]}})


def _write_data_yaml(path, splits=("train", "val")):
    path.write_text("".join(f"{s}: images/{s}\n" for s in splits) + "names: {0: thing}\n")


def _make_package(root, name, ext, frames):
    for split, stems in frames.items():
        (root / "data" / "packages" / name / "images" / split).mkdir(parents=True, exist_ok=True)
        (root / "data" / "packages" / name / "labels" / split).mkdir(parents=True, exist_ok=True)
        for stem in stems:
            (root / "data" / "packages" / name / "images" / split / f"{stem}{ext}").write_bytes(b"x")
            (root / "data" / "packages" / name / "labels" / split / f"{stem}.txt").write_text("0 0.5 0.5 0.1 0.1\n")
    _write_data_yaml(root / "data" / "packages" / name / "data.yaml")


def test_scan_packages_variants_and_resample(tmp_path, monkeypatch):
    monkeypatch.setattr(home, "HOME", tmp_path / ".rb")
    root = tmp_path / "proj"
    frames = {"train": ["f1", "f2", "f3"], "val": ["f4", "f5"], "test": ["f6"]}
    _make_package(root, "a", ".png", frames)
    _make_package(root, "b", ".jpg", frames)
    _make_package(root, "c", ".png", {"train": ["g1", "g2"], "val": ["g3"], "test": ["g4"]})
    (root / "data" / "work" / "images" / "train").mkdir(parents=True)
    (root / "data" / "work" / "images" / "val").mkdir(parents=True)
    _write_data_yaml(root / "data" / "work" / "data.yaml")
    (root / "eval").mkdir()
    (root / "eval" / "resample-val.json").write_text(json.dumps({"ids": ["f4", "f5"], "replicates": 1000, "seed": 0}))

    sc = wizard.scan(str(root))
    assert len(sc["packages"]) == 4
    assert sc["ignored"] == [{"file": "data/work/data.yaml", "reason": "temporary folder"}]
    assert sc["variant_groups"] == [{"packages": ["data/packages/a/data.yaml", "data/packages/b/data.yaml"],
                                     "splits": ["train", "val", "test"]}]
    assert [d["file"] for d in sc["datasets"]] == ["data/packages/a/data.yaml", "data/packages/b/data.yaml",
                                                   "data/packages/c/data.yaml"]
    assert sc["resample"] == [{"set": "val", "n": 2, "replicates": 1000, "seed": 0,
                               "matches": ["data/packages/a/data.yaml", "data/packages/b/data.yaml"]}]
    a = next(p for p in sc["packages"] if p["file"] == "data/packages/a/data.yaml")
    assert a["splits"]["test"]["detected"] is True
    assert a["splits"]["train"] == {"images": 3, "labels": 3, "ext": [".png"],
                                    "ids": wizard._ids_hash(["f1", "f2", "f3"]), "path": "images/train"}
    assert a["splits"]["test"]["path"] == "images/test"


def test_scan_git(tmp_path, monkeypatch):
    monkeypatch.setattr(home, "HOME", tmp_path / ".rb")
    root = tmp_path / "proj"
    root.mkdir()
    g = wizard.scan(str(root))["git"]
    assert g["repo"] is False and g["clean"] is None and g["changes"] is None
    assert g["missing_ignores"] == ["runs/", ".runboard-tmp/", "*.pt", "__pycache__/"]
    (root / ".git").mkdir()
    (root / ".gitignore").write_text("runs/\n*.pt\n")
    g = wizard.scan(str(root))["git"]
    assert g["repo"] is True
    assert g["missing_ignores"] == [".runboard-tmp/", "__pycache__/"]


def test_research_defaults_from_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(home, "HOME", tmp_path / ".rb")
    root = tmp_path / "proj"
    frames = {"train": ["f1", "f2", "f3"], "val": ["f4", "f5"], "test": ["f6"]}
    _make_package(root, "a", ".png", frames)
    _make_package(root, "b", ".jpg", frames)
    _make_package(root, "c", ".png", {"train": ["g1", "g2"], "val": ["g3"], "test": ["g4"]})
    (root / "data" / "work" / "images" / "train").mkdir(parents=True)
    (root / "data" / "work" / "images" / "val").mkdir(parents=True)
    _write_data_yaml(root / "data" / "work" / "data.yaml")
    (root / "eval").mkdir()
    (root / "eval" / "resample-val.json").write_text(json.dumps({"ids": ["f4", "f5"], "replicates": 1000, "seed": 0}))

    d = wizard.research_defaults(wizard.scan(str(root)))
    assert [p["key"] for p in d["packages"]] == ["a", "b", "c"]
    assert d["designs"][0] == {"type": "variants", "question": "S1", "packages": "a, b", "base": "b", "seeds": "0"}
    assert d["protocol"]["sets"] == "val={dir}/images/val, test={dir}/images/test"
    assert d["protocol"]["sealed"] == "test"
    assert d["protocol"]["replicates"] == 1000


def test_research_defaults_single_package(tmp_path, monkeypatch):
    monkeypatch.setattr(home, "HOME", tmp_path / ".rb")
    root = tmp_path / "solo"
    _make_package(root, "solo", ".png", {"train": ["x1"], "val": ["x2"]})

    d = wizard.research_defaults(wizard.scan(str(root)))
    assert d["protocol"]["sets"] == "solo=data/packages/solo/images/val"
    assert d["protocol"]["sealed"] == ""
    assert d["protocol"]["replicates"] == 1000


def _research_spec(root, sets, replicates=50):
    return {"path": str(root), "name": "Study", "kind": "research",
            "research": {"packages": [{"key": "a", "data": "data/packages/a/data.yaml"},
                                      {"key": "b", "data": "data/packages/b/data.yaml"}],
                         "model": "yolo11n.pt", "epochs": 1, "imgsz": 64, "batch": 2,
                         "questions": [{"id": "S1", "text": ""}],
                         "designs": [{"type": "transfer", "question": "S1", "packages": ["a", "b"], "seeds": "0"}],
                         "protocol": {"sets": sets, "sealed": "test", "metric": "map50_95", "replicates": replicates},
                         "hypotheses": [{"id": "H1", "question": "S1", "text": "", "criterion": ""}],
                         "check": False, "lock": False}}


def test_research_create_writes_resample_plans(tmp_path, monkeypatch):
    monkeypatch.setattr(home, "HOME", tmp_path / ".rb")
    root = tmp_path / "study"
    frames = {"train": ["t1"], "val": ["v1", "v2", "v3"], "test": ["x1", "x2", "x3"]}
    _make_package(root, "a", ".png", frames)
    _make_package(root, "b", ".jpg", frames)
    for name in ("a", "b"):
        _write_data_yaml(root / "data" / "packages" / name / "data.yaml", ("train", "val", "test"))
    spec = _research_spec(root, "val={dir}/images/val, test={dir}/images/test", replicates=50)
    files, meta = wizard.build_all(spec)
    assert meta["will_write"] == ["eval/resample-val.json", "eval/resample-test.json"]
    wizard.create(spec)
    for name, stems in (("val", ["v1", "v2", "v3"]), ("test", ["x1", "x2", "x3"])):
        plan = json.loads((root / "eval" / f"resample-{name}.json").read_text())
        assert plan["ids"] == stems
        assert plan["replicates"] == 50 and plan["seed"] == 0


def test_create_adds_gitignore_lines(folder):
    (folder / ".git").mkdir()
    (folder / ".gitignore").write_text("runs/\n")
    spec = {"path": str(folder), "name": "Birds", "kind": "yolo", "backends": ["local"],
            "yolo": {"data": "data/birds.yaml", "models": ["yolo11n.pt"], "seeds": [0], "epochs": 1}}
    wizard.create(spec)
    lines = (folder / ".gitignore").read_text().splitlines()
    assert lines.count("runs/") == 1
    assert "# runboard" in lines
    i = lines.index("# runboard")
    assert lines[i + 1:] == [".runboard-tmp/", ".runboard-backup/", "*.pt", "__pycache__/"]


def test_create_overwrite_backs_up_and_refuses_locked(folder):
    spec = {"path": str(folder), "name": "Birds", "kind": "yolo", "backends": ["local"],
            "yolo": {"data": "data/birds.yaml", "models": ["yolo11n.pt"], "seeds": [0], "epochs": 1}}
    wizard.create(spec)
    (folder / "runboard.yaml").write_text("# old\n")
    wizard.create(spec, overwrite=True)
    backups = list((folder / ".runboard-backup").glob("*/runboard.yaml"))
    assert len(backups) == 1 and backups[0].read_text() == "# old\n"
    (folder / "plan.lock.json").write_text("{}")
    before = sorted(p.name for p in (folder / ".runboard-backup").iterdir())
    with pytest.raises(Invalid):
        wizard.create(spec, overwrite=True)
    assert sorted(p.name for p in (folder / ".runboard-backup").iterdir()) == before
    assert (folder / "runboard.yaml").exists()
