import json
import math
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from dm_mcp import jobs
from dm_mcp.jscript import combined_script, compile_model
from dm_mcp.model import Model
from dm_mcp.preview import normalize
from dm_mcp.worker import check_result


BOX = {"kind": "box", "size": [10, 20, 5]}


class ModelTests(unittest.TestCase):
    def script(self, *steps):
        return combined_script(compile_model(Model(features=list(steps))))

    def test_examples_round_trip(self):
        for source in (jobs.ROOT / "examples").glob("*.json"):
            model = Model.model_validate_json(source.read_bytes())
            self.assertEqual(Model.model_validate_json(model.model_dump_json()), model)
            steps = compile_model(model)
            self.assertIn("UnitMillimeter", steps[0]["script"])
            for i, step in enumerate(steps, 1):
                if step.get("native",{}).get("kind") == "named_selection":
                    self.assertEqual(step["name"],step["native"]["name"])
                else:
                    self.assertTrue(step["name"].startswith(f"F{i:03d}_"))
                if "native" in step:
                    self.assertEqual(json.loads(step["script"].removeprefix("// ACT: ")),step["native"])
                else:
                    self.assertTrue(step["script"].endswith("agb.Regen();"))
                self.assertTrue(step["script"].isascii())

    def test_reject_invalid_inputs(self):
        invalid = [
            [], [dict(BOX, size=[0, 1, 2])], [dict(BOX, size=[1, 2])],
            [dict(BOX, size=[math.inf, 1, 2])], [dict(BOX, size=[True, 1, 2])],
            [dict(BOX, corner_radius=5.1)], [dict(BOX, operation="cut")],
            [dict(BOX, operation="frozen"), dict(BOX, operation="cut")],
            [dict(BOX, name='x";doSomething()')], [dict(BOX, script="foo")],
            [{"kind": "cylinder", "radius": 1, "height": 0}],
            [BOX, {"kind": "hole", "center": [1, 1, 1], "depth": 0, "diameter": 2}],
            [{"kind": "extrude", "profile": {"kind": "circle", "radius": 1}, "depth": "through_all"}],
            [{"kind": "revolve", "profile": {"kind": "circle", "radius": 1}, "axis": "v"}],
        ]
        for features in invalid:
            with self.subTest(features=features), self.assertRaises(ValidationError):
                Model(features=features)

    def test_polygon(self):
        def extrude(points):
            return self.script({"kind": "extrude", "depth": 1,
                                "profile": {"kind": "polygon", "points": points}})
        self.assertEqual(extrude([[0, 0], [2, 0], [1, 1], [0, 0]]).count("sk.Line"), 3)
        for bad in ([[0, 0], [1, 1], [0, 1], [1, 0]], [[0, 0], [1, 1], [2, 2]]):
            with self.assertRaises(ValidationError):
                extrude(bad)

    def test_y_axis_signs(self):
        js = self.script({"kind": "cylinder", "base": [4, 3, 2], "axis": "Y", "height": 10, "radius": 3})
        self.assertIn("GetZXPlane()", js)
        self.assertIn("XformZOffset, -3", js)
        self.assertIn("sk.Circle(4, 2, 3)", js)
        self.assertIn("agc.DirReversed, agc.ExtentFixed, 10", js)

    def test_cut_and_slot(self):
        js = self.script(dict(BOX, corner_radius=5),
                         {"kind": "hole", "diameter": 4, "center": [5, 6, 7]})
        self.assertEqual(js.count("sk.Line("), 2)
        self.assertEqual(js.count("sk.ArcCtrEdge("), 4)
        self.assertIn("sk.Circle(5, 6, 2)", js)
        self.assertIn("agc.Cut, sk, agc.DirSymmetric, agc.ExtentThruAll", js)

    def test_signed_shaft(self):
        js = self.script({"kind": "revolve", "plane": "YZ", "axis": "u", "angle": -120,
                          "profile": {"kind": "rectangle", "size": [10, 40]}})
        self.assertIn("pl.GetXAxis(), agc.DirReversed, 120", js)

    def test_no_overwrite_and_no_unresolved_tokens(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "中文 job"
            model = Model(name="测试", features=[dict(BOX, name="底座")])
            jobs.prepare(model, folder)
            journal = (folder / "build.wbjn").read_text(encoding="ascii")
            self.assertNotIn("@@", journal)
            compile(journal, "build.wbjn", "exec")
            with self.assertRaises(FileExistsError):
                jobs.prepare(model, folder)

    def test_safe_job_paths(self):
        for name in ("..", "C:\\tmp", "../output", "", "20241225_000000_12345678/../../"):
            with self.assertRaises(ValueError):
                jobs.folder_for(name)

    def test_discovery_respects_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "Framework/bin/Win64/RunWB2.exe"
            exe.parent.mkdir(parents=True)
            exe.touch()
            with patch.dict("os.environ", {"AWP_ROOT999": tmp}, clear=True):
                self.assertEqual(jobs.workbench(), exe.resolve())
                with patch.dict("os.environ", {"DM_MCP_RUNWB2": str(Path(tmp) / "absent.exe")}):
                    self.assertIsNone(jobs.workbench())

    def test_worker_requires_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with self.assertRaises(RuntimeError):
                check_result(folder, 0)
            path = folder / "readback.json"
            path.write_text(json.dumps({"error": "no material removed"}))
            self.assertEqual(check_result(folder, 0)["status"], "failed")
            path.write_text(json.dumps({"steps": [{}], "bodies": [{}], "export_errors": {}}))
            with self.assertRaises(RuntimeError):
                check_result(folder, 0)
            (folder / "model.wbpj").write_bytes(b"fake")
            database = folder / "model_files/dp0/Geom/DM/Geom.agdb"
            database.parent.mkdir(parents=True)
            database.write_bytes(b"fake")
            (folder / "model.json").write_text(Model(features=[BOX], preview=False).model_dump_json())
            self.assertEqual(check_result(folder, 0)["status"], "partial")
            (folder / "model.step").write_bytes(b"fake")
            self.assertEqual(check_result(folder, 0)["status"], "completed")

    def test_inverted_stl_and_volume_mismatch(self):
        vertices = [(0, 0, 0), (-.001, 0, 0), (0, -.001, 0), (0, 0, -.001)]
        order = [0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3]
        with tempfile.TemporaryDirectory() as tmp:
            stl = Path(tmp) / "raw.stl"
            stl.write_text("".join("vertex %g %g %g\n" % vertices[i] for i in order))
            body = {"bounds_mm": [0, 0, 0, 1, 1, 1], "volume_mm3": 1/6}
            mesh, spans = normalize(stl, [body])
            self.assertEqual(spans, (1, 1, 1))
            self.assertEqual(struct.unpack_from("<I", mesh, 80)[0], 4)
            with self.assertRaises(ValueError):
                normalize(stl, [dict(body, volume_mm3=99)])
