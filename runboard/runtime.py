"""The engine: keeps track of every registered project's runs, streams live logs and collects finished runs."""
from __future__ import annotations

import copy
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from . import home, notify
from .backends import ACTIVE, BACKENDS, DONE
from .errors import Busy, Invalid, Missing
from .progress import Parser, redact
from .project import MANIFEST, Project
from .watch import note

POLL_SECONDS = 20  # remote backends (an API call or an ssh round trip per run)
LOCAL_SECONDS = 2  # local runs and the queue while one is going: reading a few files
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\].*?(?:\x07|\x1b\\)")


def clean_line(raw: bytes) -> str:
    """One log line as a terminal would leave it: after the last carriage return, without ANSI codes."""
    # the last redraw that shows something: a bar may end with "\r\x1b[K" (cleared) right before the newline
    for part in reversed(raw.decode("utf-8", "replace").split("\r")):
        text = _ANSI.sub("", part)
        if text.strip():
            return text
    return ""


class Job:
    """A local command with a live log (validation, tests, packaging, uploads, an evaluation …).

    It runs detached through runboard.localrun, like a local run: it goes on when the dashboard restarts, crashes or
    is stopped, and its log, exit code, heartbeat and record are files in the project's state folder (jobs/), so a
    dashboard started again shows it where it is (Runtime.restore_jobs). An evaluation of a held-out test set that
    runs for an hour must not end because the dashboard did."""

    KEEP = 2000  # lines kept for the page; the whole log stays in the file
    LOST_AFTER = 45  # seconds without a heartbeat (localrun touches it every 10 s) and no process: it is gone

    def __init__(self, key: str, title, cmd: list[str] | str, cwd: Path, shell: bool = True,
                 folder: Path | None = None, _record: dict | None = None):
        self.key, self.title = key, title
        self.folder = Path(folder) if folder else home.HOME / "jobs"
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", key)
        self.log, self.code_file, self.alive, self.record = (self.folder / f"{name}.{x}" for x in ("log", "code", "alive", "json"))
        self._lock = threading.Lock()
        self._pos, self._buf, self.lines = 0, b"", []
        if _record is not None:  # a job started before the dashboard restarted
            self.started, self.pid = float(_record.get("started") or 0), _record.get("pid")
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        for p in (self.log, self.code_file, self.alive):
            p.unlink(missing_ok=True)
        if not isinstance(cmd, str):  # a list: one shell line, each part quoted
            import shlex
            cmd = subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd)
        self.started = time.time()
        self.log.touch()
        self.alive.touch()
        from .proc import localrun_argv, popen_detached
        self.pid = popen_detached(localrun_argv(str(self.log), str(self.code_file), str(self.alive), sys.executable, cmd),
                                  cwd=str(cwd)).pid
        home.write_json(self.record, {"key": key, "title": title, "cmd": cmd, "cwd": str(cwd),
                                      "started": self.started, "pid": self.pid})

    @classmethod
    def restore(cls, record: Path) -> Job | None:
        try:
            r = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return cls(r["key"], r.get("title") or r["key"], "", Path(r.get("cwd") or "."), folder=record.parent, _record=r) \
            if r.get("key") else None

    def _exit(self) -> str | None:
        try:
            return self.code_file.read_text().strip() or None
        except OSError:
            return None

    def _beating(self) -> bool:
        from .proc import pid_alive
        try:
            if time.time() - self.alive.stat().st_mtime < self.LOST_AFTER:
                return True
        except OSError:
            pass
        return pid_alive(self.pid)

    @property
    def code(self) -> int | None:
        c = self._exit()
        return int(c) if c and c.lstrip("-").isdigit() else None

    @property
    def status(self) -> str:
        c = self._exit()
        if c is None:
            return "running" if self._beating() else "error"  # no exit code and no heartbeat: lost
        return "ok" if c == "0" else "error"

    @property
    def ended(self) -> float | None:
        try:
            return self.code_file.stat().st_mtime
        except OSError:
            pass
        if self.status == "running":
            return None
        try:  # lost: when it last gave a sign of life
            return self.alive.stat().st_mtime
        except OSError:
            return self.started

    def _read(self) -> None:
        """The lines written since the last look (the log is read once, then only what was added)."""
        with self._lock:
            try:
                size = self.log.stat().st_size
            except OSError:
                return
            if size < self._pos:  # started again over the same file
                self._pos, self._buf, self.lines = 0, b"", []
            if size > self._pos:
                with open(self.log, "rb") as f:
                    f.seek(self._pos)
                    chunk = f.read(size - self._pos)
                self._pos += len(chunk)
                *done, self._buf = (self._buf + chunk).split(b"\n")
                for x in done:
                    line = clean_line(x)
                    if line.strip():
                        self.lines.append(line)
                del self.lines[:-self.KEEP]

    def view(self, tail: int = 400) -> dict:
        self._read()
        status, exit_ = self.status, self._exit()
        lines = list(self.lines)
        last = clean_line(self._buf)  # the unfinished line (a progress bar being redrawn) or the last one without a newline
        if last.strip():
            lines.append(last)
        if status == "error" and exit_ is None:
            lines.append("ERROR: the job stopped without an exit code (its process is gone)")
        return {"key": self.key, "title": self.title, "status": status, "code": self.code,
                "seconds": round((self.ended or time.time()) - self.started),
                "lines": [redact(x) for x in (lines[-tail:] if tail else [])]}


class Runtime:
    def __init__(self):
        self.lock = threading.Lock()
        self.start_lock = threading.Lock()
        self.queue_lock = threading.Lock()  # the queue file: held only while reading and writing it
        self.queue_run_lock = threading.Lock()  # one pass of run_queue at a time
        self._collecting: set[tuple[str, str]] = set()
        self._stuck: dict[tuple, threading.Thread] = {}  # backend calls that did not answer in time
        self._poll_errors: dict[tuple, str] = {}  # (project, run) -> why its status could not be read
        self.logs: dict[tuple[str, str], list[str]] = {}
        self._files: dict[Path, tuple] = {}
        self._parsed: dict[tuple[str, str], tuple] = {}
        self._saved_len: dict[tuple[str, str], int] = {}
        self.streams: dict[tuple[str, str], threading.Thread] = {}
        self.jobs: dict[tuple[str, str], Job] = {}
        self.job_lock = threading.Lock()
        self.backend_info: dict[str, dict] = {}
        self.errors: dict[str, str] = {}

    # ------------------------------------------------------------ projects

    def projects(self) -> dict[str, Project]:
        out, self.errors = {}, {}
        for path in home.project_paths():
            try:
                p = Project(path)
                out[p.key] = p
            except Exception as e:
                self.errors[str(path)] = f"{type(e).__name__}: {e}"
        return out

    def project(self, key: str) -> Project:
        p = self.projects().get(key)
        if not p:
            raise KeyError(key)
        return p

    @staticmethod
    def add_project(path: Path) -> Project:
        path = Path(path).expanduser().resolve()
        if not (path / MANIFEST).exists():
            raise Invalid("no_manifest", path=path / MANIFEST)
        p = Project(path)
        home.register(path)
        return p

    # ------------------------------------------------------------ runs

    def run_state(self, project: Project, info: dict, saved: dict | None = None) -> dict:
        """Saved record; a run with a local report but no record (e.g. launched by hand) counts as complete."""
        st = dict((saved if saved is not None else project.state.all()).get(info["id"], {}))
        if st.get("status") in (None, "COMPLETE") and info["name"]:
            met = project.metrics(info["id"], info)
            if met:
                st.setdefault("status", "COMPLETE")
                st.setdefault("collected", True)
                st["metrics"] = {k: v for k, v in met.items() if k != "_raw"}
        return st

    def log(self, project: Project, run_id: str) -> list[str]:
        with self.lock:
            live = list(self.logs.get((project.key, run_id)) or [])
        saved = self._saved(project, run_id)
        # after a restart the stream replays from the start: until it has caught up, the saved copy is further along
        return live if len(live) >= len(saved) else saved

    @staticmethod
    def log_file(project: Project, run_id: str) -> Path:
        """A run's saved log. The id comes from a URL, so it must be a run id and nothing that walks out of the
        folder (a URL's `..%5Csecret` arrives here as a Windows path that climbs out)."""
        from .runsfile import RUN_ID
        if not RUN_ID.fullmatch(run_id or "") or ".." in run_id:
            raise Missing("unknown_run", run=run_id)
        return project.state.logs / f"{run_id}.log"

    def _saved(self, project: Project, run_id: str) -> list[str]:
        p = self.log_file(project, run_id)
        if not p.exists():
            return []
        stat = p.stat()
        hit = self._files.get(p)
        if not hit or hit[0] != (stat.st_mtime_ns, stat.st_size):  # a finished run's log is read once, not every look
            hit = (stat.st_mtime_ns, stat.st_size), p.read_text(encoding="utf-8").splitlines()
            with self.lock:
                self._files[p] = hit
                while len(self._files) > self.KEEP_LOGS:  # the oldest read go first; one comes back from disk
                    self._files.pop(next(iter(self._files)))
        return list(hit[1])

    KEEP_LOGS = 32  # logs of runs that no longer stream, kept in memory

    def save_log(self, project: Project, run_id: str, lines: list[str]) -> None:
        if lines:
            project.state.logs.mkdir(parents=True, exist_ok=True)
            p = self.log_file(project, run_id)
            tmp = p.with_name(f"{p.name}.{threading.get_ident()}.tmp")
            tmp.write_text("\n".join(lines), encoding="utf-8")
            home._retry(lambda: tmp.replace(p))

    def _checkpoint_log(self, project: Project, run_id: str) -> None:
        """A running log is saved to disk every poll, so after a restart the page shows where the run is at once
        instead of starting from zero until the stream has replayed."""
        with self.lock:
            live = list(self.logs.get((project.key, run_id)) or [])
        key = (project.key, run_id)
        if key not in self._saved_len:
            self._saved_len[key] = len(self._saved(project, run_id))
        if len(live) > self._saved_len[key]:  # never a shorter copy over a longer one (a replay in progress)
            self.save_log(project, run_id, live)
            self._saved_len[key] = len(live)

    def progress(self, project: Project, run_id: str) -> dict:
        """Parsed progress, kept until the log grows or the project's progress settings change: every open page asks
        for every run every few seconds, and most logs no longer change."""
        lines = self.log(project, run_id)
        cfg = project.m.get("progress")
        sig = (len(lines), lines[-1] if lines else None, json.dumps(cfg, sort_keys=True, default=str))
        key = (project.key, run_id)
        with self.lock:
            hit = self._parsed.get(key)
        if not hit or hit[0] != sig:
            saved = self.log_file(project, run_id)
            # a saved log is read against the time it was last written, not today (lines carry only a clock time)
            streaming = (t := self.streams.get(key)) is not None and t.is_alive()
            at = None if streaming or not saved.exists() else saved.stat().st_mtime
            hit = (sig, Parser(cfg).parse(lines, at))
            with self.lock:
                self._parsed[key] = hit
                while len(self._parsed) > self.KEEP_LOGS * 4:
                    self._parsed.pop(next(iter(self._parsed)))
                while len(self._saved_len) > self.KEEP_LOGS * 4:
                    self._saved_len.pop(next(iter(self._saved_len)))
        return copy.deepcopy(hit[1])

    def start(self, project: Project, run_id: str, backend: str, resume: bool = False) -> dict:
        info = project.info(run_id)
        if not info["ready"]:
            raise Invalid("not_ready", run=run_id, fields=info["missing"])
        b = BACKENDS.get(backend)
        if not b:
            raise Invalid("unknown_backend", backend=backend)
        if backend not in (project.m.get("backends") or {}):
            raise Invalid("not_configured", backend=backend)
        if backend == "kaggle":  # a typo found here costs nothing; found on Kaggle it costs a session of quota
            from .code import check_files
            check_files(project, ((project.m.get("backends") or {}).get("kaggle") or {}).get("files", {}).values())
        if resume:  # carry on from the stopped attempt's last checkpoint (backends.<name>.resume in runboard.yaml)
            info = {**info, **b.resume_info(project, run_id, project.state.get(run_id), info)}
        try:  # what the run starts from; never a reason not to start it
            from .prereg import provenance
            prov = provenance(project, run_id, backend)
        except Exception as e:  # noqa: BLE001
            prov = {"error": str(e)[:200]}
        # The run is recorded as STARTING before anything is launched, under a lock, so a second click (or a
        # second tab) sees the backend as busy; a failed launch restores the previous record.
        with self.start_lock:
            slot = b.slot(project)  # one run per slot: per backend, per SSH host; a SLURM cluster queues its own
            busy = [f"{k}:{r}" for k, p in self.projects().items() for r, s in p.state.all().items()
                    if slot and s.get("status") in ACTIVE and s.get("backend") in BACKENDS
                    and BACKENDS[s["backend"]].slot(p) == slot]
            if busy:
                raise Busy("busy", backend=b.label, runs=busy)
            previous = project.state.get(run_id)
            # the settings it starts with are kept: later edits to the runs file never rewrite what a run was
            project.state.set(run_id, {"backend": backend, "status": "STARTING", "collected": False,
                                       "pushed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                       "spec": previous.get("spec") if resume else project.spec(run_id),
                                       "provenance": prov,
                                       **({"resumed_from": info["resume"], "attempt": previous.get("attempt", 1) + 1}
                                          if resume else {})})
        try:
            fields = b.submit(project, run_id, info)
        except Exception:
            project.state.set(run_id, previous)
            raise
        with self.lock:
            self.logs[(project.key, run_id)] = []
        project.state.update(run_id, **{"status": "QUEUED", **fields})
        return fields

    def collect(self, project: Project, run_id: str) -> None:
        """Brings outputs home and runs the project's post-run command (results.after)."""
        st = project.state.get(run_id)
        b = BACKENDS[st.get("backend", "kaggle")]
        b.fetch(project, run_id, st)
        info = project.info(run_id)
        after = (project.m.get("results") or {}).get("after")
        check = None
        if after:
            cmd = project.render(after, {**info, "out": project.output_dir(run_id, info)}, shell=True)
            proc = subprocess.run(cmd, shell=True, cwd=project.root, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", creationflags=NO_WINDOW)
            if proc.returncode:
                check = {"error": (proc.stdout[-800:] + proc.stderr[-800:]).strip()}
        project.state.update(run_id, collected=True, check=check)

    def _stream(self, project: Project, run_id: str) -> None:
        key = (project.key, run_id)
        for _ in range(50):
            st = project.state.get(run_id)
            b = BACKENDS[st.get("backend", "kaggle")]
            buf: list[str] = []
            with self.lock:
                self.logs[key] = buf
            try:
                b.stream(project, run_id, st, buf, lambda: project.state.get(run_id).get("status") in ACTIVE)
                self.save_log(project, run_id, buf)
                return
            except Exception:
                time.sleep(10)
                if project.state.get(run_id).get("status") not in ACTIVE:
                    return

    CALL_SECONDS = 60  # one call to a backend (a run's status, its availability, the quota) gets this long

    def _call(self, key: tuple, fn: Callable, *args):
        """fn(*args) in a thread of its own, waited for at most CALL_SECONDS. A provider that never answers (a
        half-open connection: the Kaggle client sets no timeout) then costs this one call, not the whole poll loop,
        which every project's status and the queue depend on. While an earlier call with the same key is still
        stuck it is not made again, so stuck threads do not pile up; it ends by itself or with the process."""
        stuck = self._stuck.get(key)
        if stuck is not None and stuck.is_alive():
            raise TimeoutError(f"still no answer from an earlier call (over {self.CALL_SECONDS} s)")
        box: dict = {}

        def run():
            try:
                box["value"] = fn(*args)
            except BaseException as e:  # noqa: BLE001 — handed to the caller below
                box["error"] = e

        t = threading.Thread(target=run, name=f"call {key}", daemon=True)
        t.start()
        t.join(self.CALL_SECONDS)
        if t.is_alive():
            self._stuck[key] = t
            raise TimeoutError(f"no answer within {self.CALL_SECONDS} s")
        self._stuck.pop(key, None)
        if "error" in box:
            raise box["error"]
        return box["value"]

    def _poll_error(self, key: tuple, e: Exception | None) -> None:
        """A run whose status cannot be read is written to server.log once per new reason (and once when it can
        be read again), so a run that seems frozen has an explanation."""
        msg = f"{type(e).__name__}: {e}" if e is not None else None
        if self._poll_errors.get(key) == msg:
            return
        if msg:
            self._poll_errors[key] = msg
            note(f"status of {key[0]}/{key[1]} could not be read: {msg}")
        elif self._poll_errors.pop(key, None):
            note(f"status of {key[0]}/{key[1]} can be read again")

    def poll_once(self, only: set[str] | None = None) -> None:
        """Every backend's availability and every unfinished run's status; `only` limits it to those backends' runs
        (without asking the backends again)."""
        for name, b in BACKENDS.items():
            if only is not None:
                break
            try:
                ok, why = self._call(("available", name), b.available)
            except Exception as e:
                ok, why = False, str(e)
            info = {}
            if ok:
                try:
                    info = self._call(("info", name), b.info)
                except Exception as e:
                    why = str(e)
            self.backend_info[name] = {"name": name, "label": b.label, "ok": ok, "error": why, **info,
                                       "can_cancel": b.can_cancel, "has_data": b.has_data}
        for project in self.projects().values():
            for run_id, st in project.state.all().items():
                b = BACKENDS.get(st.get("backend", "kaggle"))
                if only is not None and (not b or b.name not in only):
                    continue
                if st.get("status") in DONE and (st.get("collected") or st.get("status") != "COMPLETE")                         and not (b and b.may_still_run(project, run_id, st)):  # e.g. marked lost while asleep
                    continue
                if not b or not self.backend_info.get(b.name, {}).get("ok"):
                    continue
                try:
                    status, failure = self._call(("status", project.key, run_id), b.status, project, run_id, st)
                except Exception as e:  # this round goes on with the next run; the reason is written down
                    self._poll_error((project.key, run_id), e)
                    continue
                self._poll_error((project.key, run_id), None)
                project.state.update(run_id, status=status, failure=failure)
                key = (project.key, run_id)
                if status in ("ERROR", "CANCELLED") and st.get("status") not in DONE:  # a finished run: after collection
                    notify.run_ended(project, run_id, status, failure)
                if status in ACTIVE:
                    t = self.streams.get(key)
                    if not t or not t.is_alive():
                        self.streams[key] = threading.Thread(target=self._stream, args=(project, run_id), daemon=True)
                        self.streams[key].start()
                    self._checkpoint_log(project, run_id)
                elif status in DONE:
                    try:
                        lines = b.final_log(project, run_id, st)
                        if lines:
                            with self.lock:
                                self.logs[key] = lines
                            self.save_log(project, run_id, lines)
                    except Exception:
                        pass
                    if status == "COMPLETE" and not st.get("collected") and key not in self._collecting:
                        # downloading outputs can take minutes: the next poll must not wait for it
                        self._collecting.add(key)
                        threading.Thread(target=self._collect_bg, args=(project, run_id), daemon=True).start()

    def _collect_bg(self, project: Project, run_id: str) -> None:
        try:
            self.collect(project, run_id)
        except Exception as e:
            project.state.update(run_id, check={"error": f"collect: {e}"})
        finally:
            # told first, then no longer "collecting": whoever waits for the collection to end (a page, a test) sees
            # the notice already given; and a notice that fails never leaves the run marked as collecting
            try:
                notify.run_ended(project, run_id, "COMPLETE")  # with its score, now that the outputs are here
            finally:
                self._collecting.discard((project.key, run_id))

    def loop(self) -> None:
        try:
            self.restore_jobs()  # what was running when the dashboard stopped is shown again, still running
        except Exception as e:
            print("restoring jobs:", e, file=sys.stderr)
        last = 0.0
        while True:
            try:
                if time.time() - last >= POLL_SECONDS:
                    self.poll_once()
                    last = time.time()
                    self.run_queue()
                elif self._local_busy():  # a short local run should not wait 20 s to be seen finishing
                    self.poll_once(only={"local"})
                    self.run_queue()
            except Exception as e:
                print("poll error:", e, file=sys.stderr)
            time.sleep(LOCAL_SECONDS)

    def _local_busy(self) -> bool:
        if any(e.get("backend") == "local" for e in self.queue()):
            return True
        return any(s.get("backend") == "local" and s.get("status") in ACTIVE
                   for p in self.projects().values() for s in p.state.all().values())

    # ------------------------------------------------------------ queue
    # One list for all projects (~/.runboard/queue.json). Each backend runs one thing at a time; when it is free the
    # first entry for it starts. An entry that cannot start yet stays with the reason (busy, quota, backend down).

    def queue(self) -> list[dict]:
        return home.read_json(home.HOME / "queue.json", [])

    def _save_queue(self, q: list[dict]) -> None:
        home.write_json(home.HOME / "queue.json", q)

    MIN_QUOTA_H = 1.0

    def _can_queue(self, project: Project, run_id: str, backend: str) -> None:
        if run_id not in project.run_ids():
            raise Invalid("unknown_run", run=run_id)
        info = project.info(run_id)
        if not info["ready"]:
            raise Invalid("not_ready", run=run_id, fields=info["missing"])
        if backend not in BACKENDS or backend not in (project.m.get("backends") or {}):
            raise Invalid("not_configured", backend=backend)
        if project.state.get(run_id).get("status") in ACTIVE:
            raise Busy("busy", backend=BACKENDS[backend].label, runs=[run_id])

    @staticmethod
    def _entry(project: Project, run_id: str, backend: str, who: str) -> dict:
        return {"id": secrets.token_hex(4), "project": project.key, "run": run_id, "backend": backend,
                "added": time.strftime("%Y-%m-%dT%H:%M:%S"), "who": who, "waiting": None}

    def enqueue(self, project: Project, run_id: str, backend: str, who: str = "") -> dict:
        self._can_queue(project, run_id, backend)
        with self.queue_lock:
            q = self.queue()
            if any(e["project"] == project.key and e["run"] == run_id for e in q):
                raise Invalid("queue_has", run=run_id)
            entry = self._entry(project, run_id, backend, who)
            q.append(entry)
            self._save_queue(q)
        return entry

    def enqueue_many(self, project: Project, run_ids: list[str], backend: str, who: str = "") -> list[dict]:
        """All or nothing: every run is checked before one is added, so a refused run leaves the queue as it was.
        Runs already waiting in the queue are skipped."""
        for rid in run_ids:
            self._can_queue(project, rid, backend)
        with self.queue_lock:
            q = self.queue()
            have = {e["run"] for e in q if e["project"] == project.key}
            added = [self._entry(project, rid, backend, who) for rid in dict.fromkeys(run_ids) if rid not in have]
            q += added
            self._save_queue(q)
        return added

    def forget(self, project_key: str, run_id: str) -> None:
        """A run removed from the plan leaves the queue too."""
        with self.queue_lock:
            self._save_queue([e for e in self.queue() if not (e["project"] == project_key and e["run"] == run_id)])

    def dequeue(self, entry_id: str) -> None:
        with self.queue_lock:
            q = self.queue()
            keep = [e for e in q if e["id"] != entry_id]
            if len(keep) == len(q):
                raise Missing("queue_unknown", run=entry_id)
            self._save_queue(keep)

    def move(self, entry_id: str, by: int) -> None:
        with self.queue_lock:
            q = self.queue()
            i = next((i for i, e in enumerate(q) if e["id"] == entry_id), None)
            if i is None:
                raise Missing("queue_unknown", run=entry_id)
            j = max(0, min(len(q) - 1, i + by))
            q.insert(j, q.pop(i))
            self._save_queue(q)

    @staticmethod
    def estimate_hours(project: Project, run_id: str) -> float | None:
        """Hours a run will take: hours per epoch of the project's finished runs times this run's epochs."""
        rates = []
        for rid in project.run_ids():
            met = project.metrics(rid) or {}
            if met.get("hours") and met.get("epochs"):
                rates.append(met["hours"] / met["epochs"])
        epochs = project.spec(run_id).get("epochs")
        if not rates or not epochs:
            return None
        rates.sort()
        return round(rates[len(rates) // 2] * float(epochs), 2)

    def queue_view(self) -> list[dict]:
        ps = self.projects()
        out = []
        for e in self.queue():
            p = ps.get(e["project"])
            out.append({**e, "project_name": p.m.get("name", p.key) if p else e["project"],
                        "hours": self.estimate_hours(p, e["run"]) if p and e["run"] in p.run_ids() else None,
                        "backend_label": BACKENDS[e["backend"]].label if e["backend"] in BACKENDS else e["backend"]})
        return out

    def run_queue(self) -> list[str]:
        """Starts the first waiting entry of every free backend. Returns what it started."""
        started = []
        with self.queue_run_lock:
            # starting a run is a network call that can take seconds; the queue file is locked only to read it
            # and to write the outcome, so adding, moving and removing entries meanwhile is not held up
            with self.queue_lock:
                q = self.queue()
            if not q:
                return started
            ps = self.projects()
            busy = {BACKENDS[s["backend"]].slot(p) for p in ps.values() for s in p.state.all().values()
                    if s.get("status") in ACTIVE and s.get("backend") in BACKENDS} - {None}
            for e in list(q):
                b = e["backend"]
                p = ps.get(e["project"])
                if not p or e["run"] not in p.run_ids():  # gone from the plan: it must not hold up the others
                    e["waiting"] = "missing"
                    continue
                slot = BACKENDS[b].slot(p) if b in BACKENDS else b
                if slot and slot in busy:
                    e["waiting"] = "busy"
                    continue
                if slot:
                    busy.add(slot)  # the first entry of a slot blocks the ones behind it, even when it cannot start
                if not self.backend_info.get(b, {}).get("ok"):
                    e["waiting"] = "backend"
                    continue
                quota = self.backend_info.get(b, {}).get("quota") if b == "kaggle" else None
                # without a finished run to estimate from, an hour left is the least a run gets started with
                need = (self.estimate_hours(p, e["run"]) or self.MIN_QUOTA_H) if quota else None
                if quota and quota["total_h"] - quota["used_h"] < need:
                    e["waiting"] = "quota"
                    continue
                try:
                    self.start(p, e["run"], b)
                except Exception as ex:
                    e["waiting"] = f"error: {ex}"[:300]
                    continue
                e["started"] = True
                started.append(f"{p.key}:{e['run']}")
            outcome = {e["id"]: e for e in q}
            with self.queue_lock:  # entries added or removed meanwhile stay as they are now
                now = []
                for e in self.queue():
                    seen = outcome.get(e["id"])
                    if seen and seen.get("started"):
                        continue
                    now.append({**e, "waiting": seen["waiting"]} if seen else e)
                self._save_queue(now)
        return started

    # ------------------------------------------------------------ jobs

    def _new_job(self, project: Project, kind: str, title, cmd: list[str] | str) -> Job:
        """One job at a time per project; checked and started under a lock, so two clicks start one."""
        with self.job_lock:
            running = [j for (k, _), j in self.jobs.items() if k == project.key and j.status == "running"]
            if running:
                raise Busy("job_running", job=running[0].key)
            job = Job(kind, title, cmd, project.root, folder=project.state.dir / "jobs")
            self.jobs[(project.key, kind)] = job
            return job

    def start_job(self, project: Project, kind: str, run_id: str | None = None) -> Job:
        jobs = project.m.get("jobs") or {}
        if kind not in jobs:
            raise Invalid("unknown_job")
        spec = jobs[kind]
        ctx = {}
        if spec.get("per_run"):
            info = project.info(run_id or "")
            # every field of the run, shown or not ({data} for the evaluation), then the generic ones on top
            ctx = {**project.spec(run_id or ""), **info, "out": project.output_dir(run_id, info)}
        return self._new_job(project, kind, spec.get("title", kind), project.render(spec["cmd"], ctx, shell=True))

    def upload_job(self, project: Project, keys: list[str]) -> Job:
        return self._new_job(project, "upload", {"en": "Upload to Kaggle", "tr": "Kaggle'a yükleme"},
                             [sys.executable, "-u", "-m", "runboard", "upload", str(project.root), *keys])

    def restore_jobs(self) -> None:
        """Jobs started before this dashboard: they ran on by themselves; their records are in each project's
        state folder. A job this dashboard already knows is left as it is."""
        for p in self.projects().values():
            for rec in sorted((p.state.dir / "jobs").glob("*.json")):
                job = Job.restore(rec)
                if job:
                    with self.job_lock:
                        self.jobs.setdefault((p.key, job.key), job)
