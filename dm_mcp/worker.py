"""One local batch job. Only its own RunWB2 process tree is subject to timeout."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def run_batch(exe: Path, folder: Path):
    import msvcrt

    with (folder.parent / ".workbench.lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError("Another build is running. Wait for it to finish before resubmitting.") from None
        with (folder / "workbench.log").open("wb") as log:
            proc = subprocess.Popen([str(exe), "-B", "-R", str(folder / "build.wbjn")],
                                    cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                return proc.wait(timeout=300)
            except subprocess.TimeoutExpired:
                if proc.poll() is None:
                    kill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
                    subprocess.run([str(kill), "/PID", str(proc.pid), "/T", "/F"], timeout=15)
                raise RuntimeError("Workbench timed out after 300s. Check licensing and workbench.log") from None


def check_result(folder: Path, exit_code: int) -> dict:
    path = folder / "readback.json"
    if not path.exists():
        raise RuntimeError(f"Workbench exited ({exit_code}) without a report. Check workbench.log, ACT and licensing.")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["exit_code"] = exit_code
    if "error" in data:
        return dict(data, status="failed")
    if exit_code != 0:
        raise RuntimeError(f"Unexpected Workbench exit code {exit_code}. See workbench.log")

    def nonempty(p):
        return p.is_file() and p.stat().st_size > 0

    project = folder / "model.wbpj"
    databases = [p for p in (folder / "model_files/dp0").glob("*/DM/*.agdb") if nonempty(p)]
    if not nonempty(project) or len(databases) != 1:
        raise RuntimeError("Expected a Workbench project with one native DesignModeler database")
    paths = {"project": project, "agdb": databases[0], "model": folder / "model.json",
             "script": folder / "model.js", "journal": folder / "build.wbjn"}
    model = json.loads(paths["model"].read_text(encoding="utf-8"))
    if len(data["steps"]) != len(model["features"]) or not data["bodies"]:
        raise RuntimeError("Incomplete DesignModeler measurement report")
    errors = data["export_errors"]
    for fmt in model["exports"]:
        path = folder / ("model." + fmt)
        if fmt not in errors and nonempty(path):
            paths[fmt] = path
        else:
            errors.setdefault(fmt, "Requested export missing or empty")
    if model["preview"] and "stl" not in errors:
        try:
            from dm_mcp.preview import write_preview
            paths.update(write_preview(folder, model["name"], data))
        except Exception as error:
            errors["preview"] = str(error)
    return dict(data, status="partial" if errors else "completed",
                name=model["name"], files={k: str(v) for k, v in paths.items()})


def _complete(exe: Path, folder: Path):
    start = time.monotonic()
    try:
        exit_code = run_batch(exe, folder)
        if json.loads((folder/"model.json").read_text(encoding="utf-8")).get("kind") == "cfd":
            from dm_mcp.cfd import finish
            result = finish(exe, folder, exit_code)
        else:
            result = check_result(folder, exit_code)
    except Exception as error:
        result = {"status": "failed", "error": str(error)}
    result["elapsed_seconds"] = round(time.monotonic() - start, 2)
    path = folder / "result.tmp"
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    path.replace(folder / "result.json")


def main(exe: Path, folder: Path):
    import msvcrt

    # Windows releases this byte-range lock even on abrupt client shutdown.
    with (folder / "worker.lock").open("a+b") as lease:
        msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
        _complete(exe, folder)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    main(Path(sys.argv[1]), Path(sys.argv[2]))
