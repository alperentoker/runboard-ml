"""KaggleBackend.unused_datasets: the user's own datasets that no project's data mapping names (P9)."""
from types import SimpleNamespace

import runboard.backends.kaggle as K


class FakeApi:
    def dataset_list(self, mine=False, **kw):
        assert mine is True
        return [SimpleNamespace(ref="me/a-data", total_bytes=2 * 2**30, is_private=True),
                SimpleNamespace(ref="me/old-1", total_bytes=2**30, is_private=True),
                SimpleNamespace(ref="me/old-2", total_bytes=0, is_private=True),
                SimpleNamespace(ref="me/other-public", total_bytes=3 * 2**30, is_private=False)]


class FakeState:
    def __init__(self, mapping=None, boom=False):
        self.mapping, self.boom = mapping or {}, boom

    def datasets(self, defaults):
        if self.boom:
            raise RuntimeError("broken state")
        return {**defaults, **self.mapping}


def project(mapping=None, boom=False):
    return SimpleNamespace(m={"data": {}}, state=FakeState(mapping, boom))


def fake(monkeypatch):
    monkeypatch.setattr(K, "api", lambda: FakeApi())
    monkeypatch.setattr(K, "user", lambda a: "me")


def test_unused_datasets(monkeypatch):
    fake(monkeypatch)
    out = K.KaggleBackend().unused_datasets([project({"data": "a-data"}), project()])
    assert [u["dataset"] for u in out] == ["old-1", "old-2", "other-public"]
    by = {u["dataset"]: u for u in out}
    assert by["old-1"]["gb"] == 1.0
    assert by["old-2"]["gb"] == 0.0
    assert by["old-1"]["private"] is True
    assert by["other-public"]["private"] is False
    assert by["old-1"]["url"] == "https://www.kaggle.com/datasets/me/old-1"


def test_unused_datasets_skips_a_broken_project(monkeypatch):
    fake(monkeypatch)
    out = K.KaggleBackend().unused_datasets([project(boom=True), project({"data": "a-data"})])
    assert [u["dataset"] for u in out] == ["old-1", "old-2", "other-public"]
