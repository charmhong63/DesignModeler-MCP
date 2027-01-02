"""Create an independent Workbench Meshing job and optionally run a local Fluent solver."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Literal

from pydantic import Field, model_validator

from .model import Input, Length, Point3

Port = Literal["min_x", "max_x", "min_y", "max_y", "min_z", "max_z"] | Point3


class Flow(Input):
    element_size_mm: Length
    inlet: Port | None = Field(default=None, description="Extreme plane or exact face centroid in mm")
    outlet: Port | None = None
    velocity_m_s: Length | None = Field(default=None, description="Positive inlet speed, required for solve")
    iterations: int = Field(
        default=0,
        ge=0,
        le=2000,
        strict=True,
        description="Zero for meshing only, otherwise run steady laminar air in Fluent",
    )

    @model_validator(mode="after")
    def valid(self):
        if (self.inlet is None) != (self.outlet is None) or (self.inlet and self.inlet == self.outlet):
            raise ValueError("Specify two distinct ports or omit both")
        if self.iterations and (self.inlet is None or self.velocity_m_s is None):
            raise ValueError("Supply inlet, outlet and velocity_m_s for a solver run")
        if self.velocity_m_s is not None and not self.iterations:
            raise ValueError("Set iterations to a positive number to run Fluent")
        return self


def fluent_path(workbench):
    return workbench.parents[3] / "fluent/ntbin/win64/fluent.exe"


def journal(flow):
    if not flow.iterations:
        raise ValueError("No solver iterations requested")
    return (
        "/file/read-case grid.msh\n/mesh/check\n"
        "/define/models/viscous/laminar yes\n"
        f"/define/boundary-conditions/set/velocity-inlet inlet () vmag no {flow.velocity_m_s:.15g} quit\n"
        "/solve/initialize/hyb-initialization\n"
        f"/solve/iterate {flow.iterations}\n/file/write-case-data flow.cas.h5\n"
        "/report/surface-integrals/mass-flow-rate inlet () yes flow-in.txt\n"
        "/report/surface-integrals/mass-flow-rate outlet () yes flow-out.txt\n"
        "/report/surface-integrals/area-weighted-avg inlet () pressure yes pressure-in.txt\n"
        "/report/surface-integrals/area-weighted-avg outlet () pressure yes pressure-out.txt\n"
        "/exit yes\n"
    )


def prepare(source, folder, exe, flow):
    from .jobs import status

    result = status(source)
    if result["status"] not in ("completed", "partial") or result.get("kind") == "cfd":
        raise ValueError("Choose a finished geometry job")
    if flow.iterations and result.get("body_count") != 1:
        raise ValueError("The Fluent preset requires a single extracted fluid volume")
    if flow.iterations and not fluent_path(exe).is_file():
        raise ValueError("Fluent not found for the selected Workbench installation")
    cad = next(
        (
            source / ("model." + ext)
            for ext in ("x_t", "step")
            if ext in result.get("files", {}) and (source / ("model." + ext)).is_file()
        ),
        None,
    )
    if cad is None or cad.resolve().parent != source:
        raise ValueError("Build geometry with an x_t or step export first")
    folder.mkdir(parents=True, exist_ok=False)
    geometry = folder / ("input" + cad.suffix)
    shutil.copyfile(cad, geometry)
    prepare_journal(folder, geometry, flow, source_job_id=source.name)


def prepare_journal(folder, geometry, flow, **origin):
    config = dict(
        name="Mesh " + origin.get("source_job_id", "live"),
        kind="cfd",
        flow=flow.model_dump(mode="json"),
        **origin,
    )
    (folder / "model.json").write_text(json.dumps(config, indent=2), encoding="ascii")
    templates = Path(__file__).parent / "templates"
    script = (templates / "mesh_act.py").read_text(encoding="utf-8")
    header = (
        "import json\nfolder = u"
        + json.dumps(str(folder))
        + "\noptions = json.loads("
        + json.dumps(flow.model_dump_json())
        + ")\n"
    )
    wb = (templates / "mesh.wbjn").read_text(encoding="utf-8")
    values = {"FOLDER": str(folder), "INPUT": str(geometry), "COMMAND": header + script}
    wb = re.sub(r"@@(\w+)@@", lambda m: json.dumps(values[m[1]]), wb)
    (folder / "build.wbjn").write_text(wb, encoding="ascii")
    if flow.iterations:
        (folder / "solve.jou").write_text(journal(flow), encoding="ascii")


def parse_solver(text):
    errors = re.findall(r"(?im)^\s*(?:Error:|Error Object|Divergence detected|Floating point exception).*", text)
    if errors:
        raise RuntimeError(errors[0].strip()[:500])
    rows = re.findall(r"(?mi)^\s*(\d+)\s+" + r"([0-9.]+e[+-]\d+)\s+" * 4 + r"\d+:\d+:\d+", text)
    if not rows:
        raise RuntimeError("No Fluent iteration history found")
    last = rows[-1]
    return {
        "iterations_run": int(last[0]),
        "residuals": dict(zip(("continuity", "x_velocity", "y_velocity", "z_velocity"), map(float, last[1:]))),
        "reported_convergence": bool(re.search(r"(?im)\bsolution is converged", text)),
        "warnings": re.findall(r"(?im)^Warning:.*", text)[:10],
    }


def integrals(folder):
    def value(field, port):
        path = folder / (field + "-" + port + ".txt")
        rows = path.read_text(encoding="ascii", errors="replace").splitlines()
        for row in reversed(rows):
            cols = row.split()
            if len(cols) == 2 and cols[0] == port + "let":
                return float(cols[1])
        raise ValueError("Missing Fluent report for " + path.name)

    m_in, m_out = value("flow", "in"), value("flow", "out")
    p_in, p_out = value("pressure", "in"), value("pressure", "out")
    return {
        "inlet_kg_s": m_in,
        "outlet_kg_s": m_out,
        "mass_imbalance_fraction": abs(m_in + m_out) / abs(m_in) if m_in else None,
        "inlet_pa": p_in,
        "outlet_pa": p_out,
        "pressure_drop_pa": p_in - p_out,
    }


def solve(exe, folder):
    with (folder / "fluent.log").open("wb") as log:
        proc = subprocess.Popen(
            [str(fluent_path(exe)), "3ddp", "-g", "-t1", "-i", "solve.jou"],
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        end = time.monotonic() + 600
        while proc.poll() is None:
            error = None
            if time.monotonic() >= end:
                error = "Fluent exceeded 600 seconds"
            for path in folder.glob("fluent-*.trn"):
                text = path.read_text(encoding="utf-8", errors="replace")
                if "interrupt occurred while reading the journal" in text:
                    error = "Fluent stopped reading the journal. See the solver transcript."
            if error and proc.poll() is None:
                subprocess.run(
                    [
                        str(Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"),
                        "/T",
                        "/F",
                        "/PID",
                        str(proc.pid),
                    ],
                    timeout=15,
                )
                raise RuntimeError(error)
            time.sleep(0.5)
    if proc.returncode:
        raise RuntimeError(f"Fluent exited with code {proc.returncode}. See fluent.log and transcript.")
    transcript = next(folder.glob("fluent-*.trn"), folder / "fluent.log")
    return parse_solver(transcript.read_text(encoding="utf-8", errors="replace")), transcript


def finish(exe, folder, exit_code):
    config = json.loads((folder / "model.json").read_text(encoding="utf-8"))
    report = folder / "mesh.json"
    if not report.exists():
        raise RuntimeError("No Meshing report. Review workbench.log and licensing.")
    result = json.loads(report.read_text(encoding="utf-8"))
    if "error" in result:
        raise RuntimeError(result["error"])
    grids = list((folder / "mesh_files/dp0").glob("*/MECH/*.msh"))
    project = folder / "mesh.wbpj"
    if (
        exit_code
        or len(grids) != 1
        or not grids[0].stat().st_size
        or not project.is_file()
        or not result.get("nodes")
        or not result.get("elements")
    ):
        raise RuntimeError("No verified Fluent mesh and Workbench project. See workbench.log.")
    grid = folder / "grid.msh"
    shutil.copyfile(grids[0], grid)
    files = {"mesh": str(grid), "project": str(project), "parameters": str(folder / "model.json")}
    result.update(config, files=files, status="completed")
    if not config["flow"]["iterations"]:
        return result
    with (folder / "progress.log").open("a", encoding="utf-8") as stream:
        stream.write("Solving steady laminar air in Fluent\n")
    try:
        solver, transcript = solve(exe, folder)
        files["transcript"] = str(transcript)
        files["journal"] = str(folder / "solve.jou")
        for key, filename in (("case", "flow.cas.h5"), ("data", "flow.dat.h5")):
            path = folder / filename
            if not path.exists() or not path.stat().st_size:
                raise RuntimeError("Missing Fluent " + key)
            files[key] = str(path)
        result["solver"] = solver
        solver.update(integrals(folder))
    except Exception as exc:
        result.update(status="partial", error=str(exc))
    return result
