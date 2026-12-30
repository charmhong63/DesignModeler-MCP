import unittest
from unittest.mock import Mock, patch

from dm_mcp import live
from dm_mcp.jscript import compile_live
from dm_mcp.model import Hole, Revolve


class LiveTests(unittest.TestCase):
    def test_coordinate_frame_is_independent_of_scale(self):
        for length in (1, 1000, 39.37007874):
            plane = Mock()
            plane.GetCoordSysXAxis.side_effect = (length, 0, 0)
            self.assertFalse(live._is_zx(plane))
            plane.GetCoordSysXAxis.side_effect = (0, 0, length)
            self.assertTrue(live._is_zx(plane))
        for axis in [(0, 0, 0), (1, 1, 0)]:
            plane.GetCoordSysXAxis.side_effect = axis
            with self.assertRaises(RuntimeError):
                live._is_zx(plane)

    def test_live_cut_starts_without_rebuilding_and_preserves_units(self):
        hole = Hole(kind="hole", center=(28, 70, 4), axis="Y", depth=-12, diameter=4)
        step = compile_live([hole], 12, 1, zx=False)[0]
        self.assertEqual(step["name"], "MCP_F012_hole")
        self.assertNotIn("SetSessionUnits", step["script"])
        self.assertIn("XformZOffset, -70", step["script"])
        self.assertIn("sk.Circle(28, 4, 2)", step["script"])
        self.assertIn("agc.DirNormal, agc.ExtentFixed, 12", step["script"])
        meter = compile_live([hole], 12, 1000, zx=True)[0]["script"]
        self.assertIn("XformZOffset, 0.07", meter)
        self.assertIn("sk.Circle(0.004, 0.028, 0.002)", meter)
        self.assertIn("agc.DirReversed, agc.ExtentFixed, 0.012", meter)

    def test_zx_revolve_uses_correct_global_axis(self):
        step = Revolve(kind="revolve", plane="XZ", axis="u",
                       profile={"kind": "rectangle", "corner": [1, 2], "size": [4, 6]})
        self.assertIn("pl.GetYAxis()", compile_live([step], 6, 1, zx=True)[0]["script"])
        self.assertIn("pl.GetXAxis()", compile_live([step], 6, 1, zx=False)[0]["script"])

    def test_reject_busy_readonly_and_unsupported_units(self):
        for state in ({"busy": True}, {"read_only": True}, {"unit": "?"}):
            meta = {"busy": False, "read_only": False, **state}
            with self.subTest(state=state), self.assertRaises(RuntimeError):
                live._invoke({"action": "apply"}, meta, None, None, None)

    @patch.object(live, "_invoke")
    @patch.object(live, "_connections")
    def test_no_implicit_editor_switch(self, connections, invoke):
        connections.return_value = []
        with self.assertRaisesRegex(RuntimeError, "No accessible"):
            live._run({"action": "attach"})
        row = ({"session_id": "42-1234567890abcdef"}, None, None)
        connections.return_value = [row, row]
        with self.assertRaisesRegex(RuntimeError, "Multiple editors"):
            live._run({"action": "attach"})
        connections.return_value = [row]
        with self.assertRaisesRegex(RuntimeError, "changed"):
            live._run({"action": "apply", "session_id": "42-fedcba0987654321"})
        connections.assert_called_with(42)
        with self.assertRaises(ValueError):
            live._run({"action": "depth", "session_id": "../bad"})
        invoke.assert_not_called()
