"""Regression tests for the geometry adapters, project protection and Fluent reports."""

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from pydantic import ValidationError

from dm_mcp import cfd, drawing, jobs, live
from dm_mcp.jscript import compile_live, compile_model, local_file
from dm_mcp.model import Model, Pick, SketchEdit


def example(name):
    return Model.model_validate_json((jobs.ROOT / "examples" / (name + ".json")).read_bytes())


BOX = {"kind": "box", "size": [30, 25, 20]}
ONE = {"indices": [1]}


class NativeTests(unittest.TestCase):
    def test_pick_filters_and_counts(self):
        for bad in (
            {},
            {"ids": []},
            {"body": 0},
            {"indices": [1, 1]},
            {"normal": [0, 0, 0]},
            {"within": [[1, 0, 0], [0, 0, 0]]},
            {"all": True, "expected": -1},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                Pick(**bad)
        self.assertEqual(Pick(center=[0, 0, 0], expected=1).expected, 1)

    def test_dimension_validation(self):
        for bad in (
            {"action": "set", "value": 10},
            {"action": "horizontal", "edges": [1], "value": 2},
            {"action": "distance_dim", "edges": [1, 2]},
            {"action": "parallel", "edges": [2]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                SketchEdit(sketch_id=1, **bad)
        dim = SketchEdit(sketch_id=49, action="set", dimension="H1", value=15)
        self.assertEqual(dim.value, 15)
        rectangle = compile_model(Model(features=[BOX]))[0]["script"]
        self.assertIn("CoincidentCon", rectangle)
        self.assertIn("HorizontalCon", rectangle)

    def test_invalid_feature_combinations(self):
        section = {"offset": 4, "profile": {"kind": "circle", "radius": 2}}
        for bad in [
            {
                "kind": "boolean",
                "mode": "unite",
                "targets": ONE,
                "tools": {"indices": [2]},
                "preserve_tools": True,
            },
            {"kind": "shell", "remove_faces": ONE, "bodies": ONE, "thickness": 2},
            {"kind": "linear_pattern", "displacement": [0, 0, 0], "bodies": ONE, "copies": 2},
            {"kind": "circular_pattern", "angle": 90, "copies": 4, "bodies": ONE},
            {"kind": "loft", "sections": [section, section]},
            {
                "kind": "sweep",
                "path_plane": "YZ",
                "path": [[2, 0], [0, 1]],
                "arc_center": [0, 0],
                "profile": section["profile"],
            },
            {"kind": "fillet", "edges": ONE, "radius": -1},
            {"kind": "named_selection", "name": "not;a;name", "entity": "face", "selection": ONE},
        ]:
            with self.subTest(feature=bad), self.assertRaises(ValidationError):
                Model(features=[BOX, bad])

    def test_sweep_arc_and_loft(self):
        elbow = compile_live(example("elbow").features, 4, 1000, zx=True)
        self.assertIn("sk.ArcCtrEdge(0, 0, 0.02, 0, 0, 0.02)", elbow[0]["script"])
        self.assertIn("agb.Sweep(", elbow[0]["script"])
        self.assertEqual(elbow[1]["native"]["thickness"], 1)
        loft = compile_model(example("loft"))[0]["script"]
        self.assertEqual(loft.count("feature.AddBaseObject("), 3)
        self.assertIn("agb.Skin(", loft)

    def test_local_import_only(self):
        with TemporaryDirectory() as directory:
            cad = Path(directory) / "part's 文件.step"
            cad.write_bytes(b"test")
            model = Model(features=[{"kind": "import_cad", "path": str(cad)}])
            job = Path(directory) / "job"
            jobs.prepare(model, job)
            journal = (job / "build.wbjn").read_text(encoding="ascii")
            self.assertNotIn("@@", journal)
            compile(journal, "build.wbjn", "exec")
            self.assertEqual(compile_model(model)[0]["native"]["path"], str(cad.resolve()))
            for path in ("relative.step", r"\\server\share\part.step", str(job / "build.wbjn")):
                with self.assertRaises(ValueError):
                    local_file(path, {".step"})

    def test_project_archive(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            folder = root / "case_files"
            dest = root / "snap"
            dest.mkdir()
            (folder / "user_files").mkdir(parents=True)
            (root / "case.wbpj").write_bytes(b"project")
            (folder / ".lock").touch()
            (folder / "geometry.agdb").write_bytes(b"geometry")
            archive = live._backup_project(folder / "user_files", dest)
            with ZipFile(archive) as z:
                self.assertEqual(set(z.namelist()), {"case.wbpj", "case_files/geometry.agdb"})
                self.assertIsNone(z.testzip())
            with self.assertRaises(ValueError):
                live._backup_project(folder / "user_files", folder / "snap")

    def test_checkpoint_revision_and_integrity(self):
        with TemporaryDirectory() as d, patch.object(live, "OUTPUT", Path(d).resolve()):
            meta = {"session_id": "20-1234567890abcdef"}
            dest = live._checkpoint({}, {"action": "apply"}, meta)
            source = dest / "geometry.agdb"
            source.write_bytes(b"snapshot")
            (dest / "state.json").write_text(json.dumps(dict(meta, after="r", digest=live._digest(source))))
            params = {"action": "undo", "revision": "r", "checkpoint_id": dest.name}
            payload = {}
            live._checkpoint(payload, params, meta)
            self.assertEqual(Path(payload["restore"]), source)
            for change in ({"revision": "stale"}, {"checkpoint_id": "../bad"}):
                with self.assertRaises(ValueError):
                    live._checkpoint({}, dict(params, **change), meta)
            source.write_bytes(b"different")
            with self.assertRaises(ValueError):
                live._checkpoint({}, params, meta)


class DrawingTests(unittest.TestCase):
    def test_dxf_units_thickness_and_holes(self):
        path = str(jobs.ROOT / "examples/channel.dxf")
        result = drawing.parse(path=path, layer="channel")
        model = Model.model_validate(result["model"])
        self.assertEqual([f.operation for f in model.features], ["add", "cut", "cut"])
        self.assertEqual(model.features[0].depth, 10)
        self.assertEqual(model.features[2].profile.radius, 2.5)
        self.assertEqual(result["approximated_handles"], [])
        with self.assertRaises(ValueError):
            drawing.parse(path=path, layer="missing")

    def test_join_lines_and_reject_branches(self):
        square = [[(0, 0), (1, 0)], [(1, 1), (1, 0)], [(1, 1), (0, 1)], [(0, 0), (0, 1)]]
        self.assertEqual(len(list(drawing._chain([s[:] for s in square], 1e-6))), 1)
        with self.assertRaises(ValueError):
            list(drawing._chain([s[:] for s in square[:-1]], 1e-6))
        with self.assertRaises(ValueError):
            list(drawing._chain([s[:] for s in square] + [[(0, 0), (1, 1)]], 1e-6))

    def test_nested_islands_and_intersections(self):
        circles = [drawing.Circle(kind="circle", radius=r) for r in (2, 10, 20)]
        model = drawing._make_model(circles, 5)
        self.assertEqual([s.operation for s in model.features], ["add", "cut", "add"])
        for x in (15, 30):
            with self.assertRaises(ValueError):
                drawing._make_model([circles[2], drawing.Circle(kind="circle", radius=10, center=(x, 0))], 5)


class SolverTests(unittest.TestCase):
    def test_require_explicit_flow_and_ports(self):
        for fields in (
            {"iterations": 1},
            {"inlet": "min_x"},
            {"inlet": "min_x", "outlet": "min_x"},
            {"velocity_m_s": 2},
            {"iterations": True},
            {"velocity_m_s": math.inf, "iterations": 1},
        ):
            with self.assertRaises(ValidationError):
                cfd.Flow(element_size_mm=2, **fields)
        with self.assertRaises(ValueError):
            cfd.journal(cfd.Flow(element_size_mm=2))
        flow = cfd.Flow(element_size_mm=2, iterations=51, inlet="min_x", outlet="max_x", velocity_m_s=0.03)
        script = cfd.journal(flow)
        self.assertIn("vmag no 0.03 quit", script)
        self.assertIn("iterate 51", script)
        self.assertIn("/file/write-case-data", script)

    def test_results_and_convergence_are_separate(self):
        row = "  3  1.0101e-03  1.1e-04  1.2e-05  5.0e-06  0:00:00   0\n"
        result = cfd.parse_solver(row)
        self.assertFalse(result["reported_convergence"])
        self.assertEqual(result["iterations_run"], 3)
        self.assertAlmostEqual(result["residuals"]["continuity"], 0.0010101)
        self.assertTrue(cfd.parse_solver(row + "!  3 solution is converged")["reported_convergence"])
        for log in ("no output", row + "Error: Bad mesh\n", row + "Divergence detected\n"):
            with self.assertRaises(RuntimeError):
                cfd.parse_solver(log)

    def test_mesh_only_does_not_launch_solver(self):
        with TemporaryDirectory() as d:
            folder = Path(d)
            grid = folder / "mesh_files/dp0/FFF/MECH/FFF.msh"
            grid.parent.mkdir(parents=True)
            grid.write_bytes(b"mesh")
            (folder / "mesh.wbpj").write_bytes(b"project")
            flow = cfd.Flow(element_size_mm=1)
            cfd.prepare_journal(folder, folder / "input.x_t", flow, source_job_id="job")
            self.assertFalse((folder / "solve.jou").exists())
            self.assertNotIn("@@", (folder / "build.wbjn").read_text(encoding="ascii"))
            (folder / "mesh.json").write_text('{"elements":45,"nodes":100}')
            with patch.object(cfd, "solve") as solve:
                result = cfd.finish(None, folder, 0)
                self.assertEqual(result["status"], "completed")
                solve.assert_not_called()

    def test_mass_balance_and_pressure(self):
        with TemporaryDirectory() as d:
            folder = Path(d)
            for k, v in {"flow-in": 1, "flow-out": -0.98, "pressure-in": 101, "pressure-out": 3}.items():
                (folder / (k + ".txt")).write_text(k.split("-")[1] + "let   " + str(v))
            values = cfd.integrals(folder)
            self.assertAlmostEqual(values["mass_imbalance_fraction"], 0.02)
            self.assertEqual(values["pressure_drop_pa"], 98)
