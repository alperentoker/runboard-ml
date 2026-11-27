import json
import shutil

from fastapi.testclient import TestClient

from runboard import home, readiness, server
from runboard.project import Project


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_readiness_and_resample(tmp_path, monkeypatch):
    monkeypatch.setattr(home, "HOME", tmp_path / "home")
    monkeypatch.setattr(home, "CONFIG", home.HOME / "config.yaml")
    home.HOME.mkdir()

    root = tmp_path / "proj"
    root.mkdir()
    _write(root / "runboard.yaml", """version: 2
id: ready
name: Ready
plan: plan.yaml
runs:
  file: runs.yaml
  section: runs
  fields: [data]
  required: [data]
backends:
  local: {}
default_backend: local
jobs:
  check:
    title: Check
    cmd: python scripts/check.py
""")
    _write(root / "runs.yaml", """runs:
  R1:
    data: data/a/data.yaml
  R2:
    data: data/b/data.yaml
""")
    _write(root / "plan.yaml", """protocol:
  sets: [val]
  dir: eval
""")
    _write(root / "scripts/evaluate.py", "PARAMS = {'sets': {'val': '{dir}/images/val'}, 'replicates': 50}\n")
    for d, ext in (("a", "png"), ("b", "jpg")):
        _write(root / f"data/{d}/data.yaml", "")
        for n in (1, 2):
            _write(root / f"data/{d}/images/val/x{n}.{ext}", "x")

    home.register(root)
    server.rt.add_project(root)

    items = {i["key"]: i for i in readiness.check(Project(root))}
    assert items["sets"]["state"] == "ok"
    assert items["same_frames"]["state"] == "ok"
    assert items["resample"]["state"] == "missing"
    assert items["lock"]["state"] == "missing"
    assert items["smoke"]["state"] == "missing"

    client = TestClient(server.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    r = client.post("/api/p/ready/readiness/resample")
    assert r.status_code == 200, r.text
    items = {i["key"]: i for i in r.json()["items"]}
    assert items["resample"]["state"] == "ok"

    plan = json.loads((root / "eval/resample-val.json").read_text(encoding="utf-8"))
    assert plan["ids"] == ["x1", "x2"]
    assert plan["replicates"] == 50

    _write(root / "data/b/images/val/x3.jpg", "x")
    items = {i["key"]: i for i in readiness.check(Project(root))}
    assert items["same_frames"]["state"] == "missing"

    shutil.rmtree(root / "data/a/images/val")
    items = {i["key"]: i for i in readiness.check(Project(root))}
    assert items["sets"]["state"] == "missing"
    assert items["lock"]["state"] == "missing"
    assert items["smoke"]["state"] == "missing"
