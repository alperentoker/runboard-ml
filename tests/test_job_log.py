import time
from pathlib import Path

from runboard.runtime import Job, clean_line


def test_clean_line_keeps_last_carriage_return():
    raw = b"\r\x1b[K  1/1 0%\r\x1b[K  1/1 50%\r\x1b[K  1/1 100%\r"
    assert clean_line(raw) == "  1/1 100%"


def test_clean_line_removes_colour_codes():
    assert clean_line(b"\x1b[34m\x1b[1mtrain: \x1b[0mScanning") == "train: Scanning"


def _job(tmp_path: Path, log: bytes, code: str | None = None, alive: bool = False) -> Job:
    job = Job("test", "Test", "", tmp_path, folder=tmp_path, _record={"started": time.time(), "pid": None})
    job.log.write_bytes(log)
    if code is not None:
        job.code_file.write_text(code)
    if alive:
        job.alive.touch()
    return job


def test_view_cleans_finished_log(tmp_path):
    job = _job(tmp_path, b"start\r\n" + b"\r\x1b[Kbar 1\r\x1b[Kbar 2\r\x1b[Kbar 3\n" + b"done\n", code="0")
    assert job.view()["lines"] == ["start", "bar 3", "done"]


def test_view_shows_unfinished_line_while_running(tmp_path):
    job = _job(tmp_path, b"a\n\r\x1b[Kbar 10%\r\x1b[Kbar 20%", alive=True)
    assert job.view()["lines"] == ["a", "bar 20%"]


def test_a_bar_cleared_before_its_newline_keeps_its_last_text():
    assert clean_line(b"\r\x1b[Kbar 50%\r\x1b[Kbar 100%\r\x1b[K") == "bar 100%"
