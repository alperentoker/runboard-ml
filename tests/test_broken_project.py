"""A registered project whose runboard.yaml is gone: the Projects page gets a card, and it can be forgotten."""
from fastapi.testclient import TestClient

from runboard import home, server


def local_client(tmp_path, monkeypatch) -> TestClient:
    """A fresh runboard home with no projects, reached from this computer (LOCAL endpoints accept it)."""
    monkeypatch.setattr(home, "HOME", tmp_path / "home")
    monkeypatch.setattr(home, "CONFIG", tmp_path / "home" / "config.yaml")
    home.save_config({"projects": [], "port": 8000})
    return TestClient(server.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))


def test_missing_manifest_is_listed_as_broken(tmp_path, monkeypatch):
    client = local_client(tmp_path, monkeypatch)
    folder = tmp_path / "lost"
    folder.mkdir()
    home.register(folder)
    r = client.get("/api/projects")
    assert r.status_code == 200
    broken = r.json()["broken"]
    assert [(b["path"], b["kind"]) for b in broken] == [(str(folder.resolve()), "missing_manifest")]
    assert broken[0]["error"]


def test_forget_removes_the_project(tmp_path, monkeypatch):
    client = local_client(tmp_path, monkeypatch)
    folder = tmp_path / "lost"
    folder.mkdir()
    home.register(folder)
    r = client.post("/api/projects/forget", json={"path": str(folder)})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert home.project_paths() == []


def test_forget_refuses_an_unregistered_path(tmp_path, monkeypatch):
    client = local_client(tmp_path, monkeypatch)
    r = client.post("/api/projects/forget", json={"path": str(tmp_path / "elsewhere")})
    assert 400 <= r.status_code < 500
    assert r.json()["code"] == "unknown_project"
