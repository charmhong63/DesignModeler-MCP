"""On-demand Windows COM access to an already running DesignModeler.

Each request uses its own STA process. A busy editor can block a COM call
indefinitely. Only our short-lived helper is subject to the timeout.
"""

import asyncio
import base64
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED
from pathlib import Path
from urllib.parse import unquote

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import TypeAdapter

from dm_mcp.jscript import compile_live
from dm_mcp.jobs import OUTPUT
from dm_mcp.model import Step

SESSION_ID = re.compile(r"([1-9]\d{0,9})-([0-9a-f]{16})")
MM_PER_UNIT = {"m": 1000, "cm": 10, "mm": 1, "um": 0.001, "µm": 0.001, "μm": 0.001,
               "in": 25.4, "ft": 304.8, "inch": 25.4, "foot": 304.8}


async def request(action: str, **params) -> dict:
    if sys.platform != "win32":
        raise RuntimeError("Live DesignModeler requires Windows on the same desktop.")
    data = json.dumps({"action": action, **params}, allow_nan=False).encode("ascii")
    try:
        cp = await asyncio.to_thread(
            subprocess.run, [sys.executable, "-I", str(Path(__file__).resolve())],
            input=data, capture_output=True, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise RuntimeError("DesignModeler did not respond. Check for dialogs, then read the model again. "
                           "The operation might have run. Do not automatically retry.") from None
    if cp.returncode:
        raise RuntimeError(cp.stderr.decode("utf-8", "replace")[-600:] or "DesignModeler COM helper failed")
    response = json.loads(cp.stdout)
    if "connection_error" in response:
        raise RuntimeError(response["connection_error"])
    return response


def _windows(pid):
    import win32api
    import win32gui
    import win32process

    candidates = []

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetClassName(hwnd).startswith("ATL:"):
            return
        owner = win32process.GetWindowThreadProcessId(hwnd)[1]
        if pid and owner != pid:
            return
        try:
            handle = win32api.OpenProcess(0x1000, False, owner)
            try:
                path = Path(win32process.GetModuleFileNameEx(handle, 0))
                if path.name.lower() != "ansyswbu.exe" or path.parents[2].name.lower() != "aisol":
                    return
                created = win32process.GetProcessTimes(handle)["CreationTime"].isoformat()
            finally:
                handle.Close()
            panes = []

            def find_pane(child, _):
                if (win32gui.GetClassName(child) == "Internet Explorer_Server"
                        and win32process.GetWindowThreadProcessId(child)[1] == owner):
                    panes.append(child)

            win32gui.EnumChildWindows(hwnd, find_pane, None)
            if panes:
                candidates.append((owner, hwnd, created, path.parents[2], panes))
        except (OSError, win32api.error):
            return

    win32gui.EnumWindows(visit, None)
    return candidates


def _indexed(obj, name, key):
    """Some Ansys COM collections require property-get and method flags together."""
    import win32com.client

    disp = obj._oleobj_
    item = disp.Invoke(disp.GetIDsOfNames(name), 0, 3, 1, key)
    return win32com.client.Dispatch(item)


def _is_zx(plane):
    # GetCoordSysXAxis is returned in session units (e.g. 1000 in mm).
    axis = [plane.GetCoordSysXAxis(i) for i in range(3)]
    magnitude = math.hypot(*axis)
    if not math.isfinite(magnitude) or not magnitude:
        raise RuntimeError("Invalid XZ reference frame")
    direction = tuple(round(value / magnitude, 6) for value in axis)
    if direction not in ((0, 0, 1), (1, 0, 0)):
        raise RuntimeError("Unknown XZ reference frame")
    return direction == (0, 0, 1)


def _connections(pid=None):
    import pythoncom
    import win32com.client
    import win32gui
    import win32api

    # DesignModeler 2024 R2 hosts its own print preview document even when the
    # tab isn't selected. Bind only the installed DM document in the target process.
    msg = win32gui.RegisterWindowMessage("WM_HTML_GETOBJECT")
    for owner, hwnd, created, aisol, panes in _windows(pid):
        expected = aisol / "AGP/AGPages/html/printpreview.htm"
        for pane in panes:
            try:
                _, token = win32gui.SendMessageTimeout(pane, msg, 0, 0, 2, 1000)
                if not token:
                    continue
                doc = win32com.client.Dispatch(pythoncom.ObjectFromLresult(token, pythoncom.IID_IDispatch, 0))
                url = doc.url
                if not url.lower().startswith("file://") or Path(unquote(url[7:]).lstrip("/")) != expected:
                    continue
                wb, app = doc.Script.wb, doc.Script.agp
                if int(wb.ProcessId) != owner or int(wb.hWnd) != hwnd or not app.BatchMgr:
                    continue
                identity = f"{created}/{hwnd}/{pane}"
                key = hashlib.sha256(identity.encode()).hexdigest()[:16]
                meta = {
                    "pid": owner, "session_id": f"{owner}-{key}", "title": win32gui.GetWindowText(hwnd),
                    "model_directory": app.Modeler.ModelPath, "ansys_version": str(wb.Version),
                    "model": app.Modeler.ModelName, "unit": app.Modeler.Units.LengthSymbol,
                    "feature_count": app.FeatureMgr.FeatureCount, "body_count": app.FeatureMgr.BodyCount,
                    "busy": bool(app.Modeler.Busy or not app.Modeler.READY or not win32gui.IsWindowEnabled(hwnd)),
                    "read_only": bool(wb.ReadOnlyMode),
                }
                yield meta, wb, app
                break
            except (pythoncom.com_error, win32api.error, OSError, AttributeError, TypeError):
                continue


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _backup_project(user_files, dest):
    # Copy only the associated saved Workbench project. Never traverse junctions.
    import stat
    if not user_files:
        raise ValueError("No saved project. The current geometry checkpoint is available.")
    users = Path(user_files)
    root = users.parent
    if users.name.lower() != "user_files" or not root.name.lower().endswith("_files"):
        raise ValueError("Cannot establish the current Workbench project path")
    project = root.with_name(root.name[:-6] + ".wbpj")
    def check(p):
        if p.is_symlink() or getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Cannot back up linked project files")
    check(root)
    check(project)
    if root.resolve() in dest.resolve().parents:
        raise ValueError("Choose DM_MCP_OUTPUT outside the project directory")
    temp = dest / "project.tmp"
    def propagate(error):
        raise error
    with ZipFile(temp, "x", compression=ZIP_DEFLATED, compresslevel=2) as archive:
        archive.write(project, project.name)
        for base, dirs, names in os.walk(root, onerror=propagate):
            for entry in dirs:
                check(Path(base)/entry)
            for name in names:
                p = Path(base)/name
                if name.lower() in (".lock", ".project_cache"):
                    continue
                check(p)
                if p.is_file():
                    archive.write(p, p.relative_to(root.parent).as_posix())
    archive_path = dest / "project.zip"
    temp.replace(archive_path)
    return str(archive_path)


def _checkpoint(payload, params, meta):
    root = OUTPUT / "live" / meta["session_id"]
    if params["action"] == "undo":
        key = params["checkpoint_id"]
        if not re.fullmatch("[0-9a-f]{24}", key):
            raise ValueError("Invalid checkpoint ID")
        prior = root / key
        record = json.loads((prior / "state.json").read_text(encoding="utf-8"))
        source = prior / "geometry.agdb"
        if (record["session_id"] != meta["session_id"] or
                record["after"] != params["revision"] or source.resolve().parent != prior or
                record["digest"] != _digest(source)):
            raise ValueError("Checkpoint does not match the current session and revision")
        payload["restore"] = str(source)
    key = secrets.token_hex(12)
    dest = root / key
    dest.mkdir(parents=True, exist_ok=False)
    payload["checkpoint"] = str(dest / "geometry.agdb")
    return dest


def _invoke(params, meta, wb, app, folder):
    action = params["action"]
    if meta["busy"]:
        raise RuntimeError("DesignModeler is busy. Finish the current operation or dialog first.")
    editing = action in {"apply", "depth", "sketch", "save", "undo"}
    if editing and meta["read_only"]:
        raise RuntimeError("The selected DesignModeler is read-only.")
    unit = meta["unit"]
    if unit not in MM_PER_UNIT:
        raise RuntimeError(f"Unsupported DesignModeler length unit {unit!r}. Select mm in the editor.")
    factor = MM_PER_UNIT[unit]
    payload = {"action": action, "pid": meta["pid"], "unit": unit, "mm_per_unit": factor,
               "revision": params.get("revision"), "fit": params.get("fit", False),
               "view": params.get("view", "current"), "folder": str(folder), "steps": []}
    if action == "apply":
        features = TypeAdapter(list[Step]).validate_python(params["features"])
        needs_xz = any(getattr(f, "plane", "") == "XZ" or getattr(f,"path_plane","") == "XZ" or getattr(f, "axis", "") == "Y"
                       for f in features)
        zx = needs_xz and _is_zx(app.BatchMgr.GetZXPlane())
        if any(f.kind in ("revolve", "circular_pattern") for f in features) and app.Modeler.Units.AngleUnit != "Degree":
            raise RuntimeError("Set the current angle unit to degrees before revolving.")
        steps = compile_live(features, meta["feature_count"] + 1, factor, zx=zx)
        for index, step in enumerate(steps):
            source = step.pop("script")
            (folder / f"step{index}.js").write_text(source, encoding="ascii")
            payload["steps"].append(step)
    elif action == "depth":
        payload["feature_id"] = params["feature_id"]
        payload["depth_mm"] = params["depth_mm"]
    elif action in {"topology","select"}:
        payload.update(entity=params["entity"], selection=params.get("selection") or {},
                       offset=params.get("offset",0),limit=params.get("limit",100))
    elif action == "sketch":
        payload["edit"] = params["edit"]
    elif action == "save":
        payload["mode"] = params["mode"]
    if editing:
        dest = _checkpoint(payload, params, meta)
    templates = Path(__file__).parent / "templates"
    source = "\n".join((templates / name).read_text(encoding="utf-8") for name in ("native.py","live_act.py"))
    (folder / "input.json").write_text(json.dumps(payload, allow_nan=False), encoding="ascii")
    driver = folder / "live_act.py"
    driver.write_text(source.replace("__DM_MCP_INPUT__", "u" + json.dumps(str(folder / "input.json"))),
                      encoding="ascii")
    addin = _indexed(wb.AddinManager, "Addin", "AAPWBAddin")
    try:
        addin.ExecuteCommandFile("", str(driver))
    except Exception as exc:
        message = "DesignModeler connection interrupted. Inspect the editor before retrying."
        if editing and Path(payload["checkpoint"]).is_file():
            message += " Pre-edit geometry: " + payload["checkpoint"]
        raise RuntimeError(message) from exc
    output = folder / "response.json"
    if not output.exists():
        raise RuntimeError("No ACT response. Inspect the DesignModeler window before retrying.")
    result = json.loads(output.read_text(encoding="utf-8"))
    if action == "export_mesh_source" and result["status"] == "exported":
        path = Path(params["target"])
        if path.name != "input.x_t" or path.resolve().parent.parent != OUTPUT:
            raise ValueError("Invalid mesh source directory")
        with path.open("xb") as dst, (folder/"input.x_t").open("rb") as src:
            shutil.copyfileobj(src,dst)
    if editing:
        checkpoint = Path(payload["checkpoint"])
        if checkpoint.exists() and checkpoint.stat().st_size:
            result.update(checkpoint_id=dest.name, geometry_backup=str(checkpoint))
            record = {"session_id":meta["session_id"], "before":params["revision"],
                      "after":result.get("revision"), "digest":_digest(checkpoint)}
            (dest / "state.json").write_text(json.dumps(record), encoding="utf-8")
            if payload.get("mode") == "backup" and result["status"] == "backed_up":
                try:
                    result["project_backup"] = _backup_project(result.get("user_files"),dest)
                except (OSError,ValueError) as exc:
                    result.update(status="partial", error=str(exc))
        elif not any(dest.iterdir()):
            dest.rmdir()
    if action == "view" and "error" not in result:
        png = (folder / "viewport.png").read_bytes()
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("DesignModeler did not return a PNG")
        return {"image": base64.b64encode(png).decode("ascii")}
    return {**meta, **result}


def _run(params):
    action = params["action"]
    pid = params.get("pid")
    if action not in {"sessions", "attach"}:
        match = SESSION_ID.fullmatch(params["session_id"])
        if not match:
            raise ValueError("Invalid live session. Call dm_live_attach again.")
        pid = int(match[1])

    connections = list(_connections(pid))
    if action == "sessions":
        return {"sessions": [m for m, _, _ in connections]}
    if not connections:
        raise RuntimeError("No accessible DesignModeler window. Open Geometry in DesignModeler, finish any "
                           "startup dialog and run dm_live_sessions on the same Windows desktop.")
    if len(connections) != 1:
        raise RuntimeError("Multiple editors detected. Choose a pid returned by dm_live_sessions.")
    meta, wb, app = connections[0]
    if params.get("session_id", meta["session_id"]) != meta["session_id"]:
        raise RuntimeError("The selected editor changed. Call dm_live_attach again.")
    import win32api
    import win32event

    mutex = win32event.CreateMutex(None, False, f"Local\\DesignModelerMCP-{meta['pid']}")
    if win32event.WaitForSingleObject(mutex, 0) not in (0, 128):
        win32api.CloseHandle(mutex)
        raise RuntimeError("Another live command is in progress for this editor.")
    try:
        with tempfile.TemporaryDirectory(prefix="dm_live_", ignore_cleanup_errors=True) as tmp:
            return _invoke(params, meta, wb, app, Path(tmp))
    finally:
        win32event.ReleaseMutex(mutex)
        win32api.CloseHandle(mutex)


if __name__ == "__main__":
    try:
        output = _run(json.loads(sys.stdin.buffer.read()))
        print(json.dumps(output, allow_nan=False))
    except Exception as exc:
        print(json.dumps({"connection_error": str(exc)}))
