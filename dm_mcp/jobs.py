"""Prepare, launch and read isolated Workbench jobs."""

import asyncio
import json
import os
import re
import secrets
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from .jscript import combined_script, compile_model
from .model import Model

PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parent
OUTPUT = Path(os.environ.get("DM_MCP_OUTPUT", ROOT / "output")).resolve()
JOB_ID = re.compile(r"[0-9]{8}_[0-9]{6}_[a-f0-9]{8}")


def workbench() -> Path | None:
    if path := os.environ.get("DM_MCP_RUNWB2"):
        exe = Path(path).resolve()
        return exe if exe.name.lower() == "runwb2.exe" and exe.is_file() else None
    roots = {int(k[8:]): Path(v) for k, v in os.environ.items() if re.fullmatch(r"AWP_ROOT\d+", k)}
    # A stdio client may forward only PATH, HOME and a few other variables.
    for folder in Path(sys.base_prefix).parents:
        if re.fullmatch(r"v\d{3}", folder.name):
            roots.setdefault(int(folder.name[1:]), folder)
    default = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "ANSYS Inc"
    for folder in default.glob("v[0-9][0-9][0-9]"):
        roots.setdefault(int(folder.name[1:]), folder)
    for version in sorted(roots, reverse=True):
        exe = roots[version] / "Framework/bin/Win64/RunWB2.exe"
        if exe.is_file():
            return exe.resolve()
    return None


def prepare(model: Model, folder: Path):
    steps = compile_model(model)
    templates = PACKAGE / "templates"
    journal = (templates / "build.wbjn").read_text(encoding="utf-8")
    values = {
        "STEPS": json.dumps(steps), "FORMATS": model.exports + (["stl"] if model.preview else []), "FOLDER": str(folder),
        "NATIVE": (templates / "native.py").read_text(encoding="utf-8") if any("native" in s for s in steps) else "",
        "READER": (templates / "measure.py").read_text(encoding="utf-8")
    }
    journal = re.sub(r"@@(\w+)@@", lambda m: json.dumps(values[m[1]]), journal)
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "model.json").write_text(model.model_dump_json(indent=2), encoding="utf-8")
    (folder / "model.js").write_text(combined_script(steps), encoding="ascii")
    (folder / "build.wbjn").write_text(journal, encoding="ascii")


def folder_for(job_id: str) -> Path:
    if not JOB_ID.fullmatch(job_id):
        raise ValueError("Invalid DesignModeler job id")
    folder = (OUTPUT / job_id).resolve()
    if folder.parent != OUTPUT or not (folder / "model.json").is_file():
        raise ValueError(f"No DesignModeler job {job_id} under {OUTPUT}")
    return folder


def _require_workbench() -> Path:
    exe = workbench()
    if not exe or sys.platform != "win32":
        raise RuntimeError("Windows Workbench not found. Set DM_MCP_RUNWB2 to the full RunWB2.exe path.")
    return exe


def submit(model: Model) -> str:
    exe = _require_workbench()
    job_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(4)
    folder = OUTPUT / job_id
    prepare(model, folder)
    return _launch(exe, folder)


def submit_cfd(job_id, flow):
    from .cfd import prepare as prepare_mesh
    source, exe = folder_for(job_id), _require_workbench()
    folder = OUTPUT / (datetime.now().strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(4))
    prepare_mesh(source, folder, exe, flow)
    return _launch(exe, folder)


async def submit_live_cfd(session_id, revision, flow):
    from . import live, cfd
    from tempfile import TemporaryDirectory
    exe = _require_workbench()
    if flow.iterations and not cfd.fluent_path(exe).is_file():
        raise ValueError("Fluent not found for the selected Workbench installation")
    folder = OUTPUT / (datetime.now().strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(4))
    OUTPUT.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=OUTPUT,prefix=".mesh-") as tmp:
        path = Path(tmp)/"input.x_t"
        result = await live.request("export_mesh_source",session_id=session_id,revision=revision,target=str(path))
        if result.get("status") != "exported":
            return result
        if flow.iterations and result["body_count"] != 1:
            raise ValueError("The Fluent preset requires a single extracted fluid volume")
        folder.mkdir()
        geometry = path.replace(folder/path.name)
    cfd.prepare_journal(folder,geometry,flow,source_session_id=session_id,source_revision=revision)
    return _launch(exe,folder)


def _launch(exe, folder):
    # Execution continues between tool calls. Some Windows clients terminate
    # the entire process tree on disconnect, so status also checks the worker lock.
    with (folder / "worker.log").open("wb") as log:
        subprocess.Popen([sys.executable, "-I", str(PACKAGE / "worker.py"), str(exe), str(folder)],
                         cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    return folder.name


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _worker_alive(folder: Path) -> bool:
    if sys.platform != "win32":
        return False
    import msvcrt

    path = folder / "worker.lock"
    if not path.is_file():
        return False
    with path.open("r+b") as lease:
        try:
            msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return True
        return False


def status(folder: Path) -> dict:
    result = {"job_id": folder.name, "directory": str(folder)}
    path = folder / "result.json"
    if path.exists():
        result.update(_load(path))
    else:
        log = folder / "progress.log"
        age = time.time() - (folder / "model.json").stat().st_mtime
        result["status"] = "running" if log.exists() else "starting"
        if age > 5 and not _worker_alive(folder):
            if path.is_file():
                result.update(_load(path))
            else:
                result.update(status="failed", interrupted=True, error=(
                    "Build worker exited without reporting. Keep the MCP client connected until completion. "
                    "Use dm_job(include_model=true) to recover the input for a new build. See worker.log."
                ))
        elif age > (960 if (folder / "solve.jou").exists() else 360):
            result.update(status="failed", error="Worker stopped reporting. See worker.log and workbench.log")
    if (log := folder / "progress.log").is_file():
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        if lines:
            result["progress"] = lines[-1]
    return result


async def wait_for(job_id: str, seconds: int, include_model=False) -> dict:
    folder = folder_for(job_id)
    until = time.monotonic() + seconds
    while True:
        result = status(folder)
        if result["status"] not in ("starting", "running") or time.monotonic() >= until:
            break
        await asyncio.sleep(min(0.5, max(0, until - time.monotonic())))
    if include_model:
        result["model"] = _load(folder / "model.json")
    return result


def recent(limit: int) -> list[dict]:
    if not OUTPUT.exists():
        return []
    folders = sorted((p for p in OUTPUT.iterdir() if JOB_ID.fullmatch(p.name)
                      and p.resolve().parent == OUTPUT and (p / "model.json").is_file()),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"job_id": p.name, "name": _load(p / "model.json")["name"], "status": status(p)["status"]}
            for p in folders[:limit]]


def open_model(job_id: str) -> dict:
    exe, folder = _require_workbench(), folder_for(job_id)
    project = folder / "model.wbpj"
    if status(folder)["status"] not in ("completed", "partial") or not project.is_file():
        raise ValueError("Only a saved project can be opened")
    if (folder / "model_files/.lock").exists():
        raise RuntimeError("Project is locked. Check whether it is already open in Workbench.")
    journal = folder / "open.wbjn"
    journal.write_text(
        "# encoding: utf-8\nOpen(FilePath=u" + json.dumps(str(project)) + ")\n"
        'g = GetAllSystems()[0].GetContainer(ComponentName="Geometry")\n'
        'g.Edit(Interactive=True, IsSpaceClaimGeometry=False, IsDiscoveryGeometry=False)\n',
        encoding="ascii")
    process = subprocess.Popen([str(exe), "-R", str(journal)], cwd=folder,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"status": "launch_requested", "pid": process.pid, "project": str(project)}
