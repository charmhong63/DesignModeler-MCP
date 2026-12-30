import asyncio
import base64
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from dm_mcp import jobs


@asynccontextmanager
async def connect(output):
    env = {k: v for k, v in os.environ.items() if k.startswith(("DM_MCP_", "AWP_ROOT"))}
    env["DM_MCP_OUTPUT"] = str(output)
    params = StdioServerParameters(command=sys.executable, args=[str(jobs.ROOT / "server.py")],
                                   env=env, cwd=str(output))
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        yield client


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_discover_validate_and_reject(self):
        with tempfile.TemporaryDirectory() as tmp:
            async with connect(tmp) as client:
                tools = {t.name: t for t in (await client.list_tools()).tools}
                self.assertEqual(set(tools), {"dm_info", "dm_build", "dm_example", "dm_list",
                                              "dm_preview", "dm_job", "dm_open",
                                              "dm_live_sessions", "dm_live_attach", "dm_live_apply",
                                              "dm_live_depth", "dm_live_view"})
                self.assertNotIn("prefixItems", json.dumps(tools["dm_build"].inputSchema))
                self.assertEqual((await client.call_tool("dm_info")).structuredContent["units"], "mm, deg")
                example = (await client.call_tool("dm_example")).structuredContent
                dry = await client.call_tool("dm_build", {**example, "dry_run": True})
                self.assertEqual(dry.structuredContent["feature_count"], 7)
                self.assertIn("agc.Cut", dry.structuredContent["script"])
                invalid = {"features": [{"kind": "hole", "center": [0, 0, 0], "diameter": 5}]}
                error = await client.call_tool("dm_build", {"model": invalid, "dry_run": True})
                self.assertTrue(error.isError)
                self.assertTrue((await client.call_tool("dm_job", {"job_id": ".."})).isError)
                self.assertEqual((await client.call_tool("dm_list")).structuredContent["jobs"], [])
                for payload in [
                    {"features": []}, {"features": [{"kind": "script", "source": "bad"}]},
                    {"features": [{"kind": "hole", "center": [1, 1, 1], "diameter": -1}]},
                ]:
                    result = await client.call_tool("dm_live_apply", dict(payload, session_id="bad", revision="old"))
                    self.assertTrue(result.isError)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    async def test_open_prepares_only_own_project(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(jobs, "OUTPUT", Path(tmp).resolve()):
            folder = jobs.OUTPUT / "20260101_000000_aabbccdd"
            folder.mkdir()
            for name in ("model.wbpj", "model.json"):
                (folder / name).touch()
            (folder / "result.json").write_text('{"status":"completed"}')
            with patch.object(jobs, "_require_workbench", return_value=Path("RunWB2.exe")), \
                    patch.object(jobs.subprocess, "Popen") as launch:
                jobs.open_model(folder.name)
                cmd = launch.call_args.args[0]
                self.assertEqual(cmd, ["RunWB2.exe", "-R", str(folder / "open.wbjn")])
                journal = (folder / "open.wbjn").read_text()
                self.assertIn("Edit(Interactive=True", journal)
                self.assertIn("IsSpaceClaimGeometry=False", journal)
                (folder / "model_files").mkdir()
                (folder / "model_files/.lock").touch()
                with self.assertRaises(RuntimeError):
                    jobs.open_model(folder.name)
                launch.assert_called_once()

    @unittest.skipUnless(os.getenv("DM_MCP_TEST_ANSYS") == "1", "Set DM_MCP_TEST_ANSYS=1 to run real Workbench jobs")
    async def test_live_build_reconnect_and_noop(self):
        with tempfile.TemporaryDirectory(prefix="dm_mcp_") as tmp:
            async with connect(tmp) as client:
                request = (await client.call_tool("dm_example")).structuredContent
                request["model"]["exports"] = ["step", "x_t", "iges"]
                submitted = await client.call_tool("dm_build", {**request, "wait_seconds": 0})
                job_id = submitted.structuredContent["job_id"]
                async def wait(key):
                    while True:
                        result = await client.call_tool("dm_job", {"job_id": key, "wait_seconds": 15})
                        self.assertFalse(result.isError, result.content)
                        info = result.structuredContent
                        if info["status"] not in ("starting", "running"):
                            return info

                info = await wait(job_id)
            # Reconnect after completion. The SDK may terminate all children on disconnect.
            async with connect(tmp) as client:
                self.assertEqual(info["status"], "completed", info)
                self.assertEqual(info["body_count"], 1)
                expected = (7000 - 64*(4-math.pi))*8 + math.pi*(18**2*12 - 10**2*20 - 4*4**2*8)
                self.assertAlmostEqual(info["volume_mm3"], expected, places=5)
                self.assertEqual(info["bodies"][0]["faces"], 17)
                for key in ("project", "agdb", "step", "x_t", "iges", "stl_mm", "preview"):
                    self.assertGreater(Path(info["files"][key]).stat().st_size, 0)
                self.assertEqual((await client.call_tool("dm_list")).structuredContent["jobs"][0]["job_id"], job_id)
                miss = {"features": [{"kind": "box", "size": [10, 10, 10]},
                                     {"kind": "hole", "center": [30, 30, 0], "diameter": 4}]}
                second = await client.call_tool("dm_build", {"model": miss, "wait_seconds": 0})
                failure = await wait(second.structuredContent["job_id"])
                self.assertEqual(failure["status"], "failed")
                self.assertIn("F002_hole", failure["error"])
                self.assertTrue(Path(info["files"]["project"]).is_file())

    @unittest.skipUnless(os.getenv("DM_MCP_TEST_ANSYS") == "1", "Set DM_MCP_TEST_ANSYS=1 for a live disconnect")
    async def test_interrupted_job_not_stuck(self):
        with tempfile.TemporaryDirectory(prefix="dm_mcp_") as tmp:
            async with connect(tmp) as client:
                request = (await client.call_tool("dm_example")).structuredContent
                submitted = await client.call_tool("dm_build", {**request, "wait_seconds": 0})
                key = submitted.structuredContent["job_id"]
            async with connect(tmp) as client:
                reply = await client.call_tool("dm_job", {"job_id": key, "wait_seconds": 45, "include_model": True})
                info = reply.structuredContent
                # Hosts can either clean up the process tree or allow the worker to finish.
                self.assertTrue(info.get("interrupted") or info["status"] == "completed", info)
                self.assertEqual(info["model"]["name"], request["model"]["name"])

    @unittest.skipUnless(os.getenv("DM_MCP_TEST_LIVE") == "1", "Set DM_MCP_TEST_LIVE=1 for an interactive editor")
    async def test_edit_isolated_running_editor(self):
        # Target only the newly created empty editor. No discovery fallback to other sessions.
        with tempfile.TemporaryDirectory(prefix="live_dm_") as tmp:
            folder = Path(tmp)
            journal = folder / "test.wbjn"
            pid_command = ("import System\nwith open(u" + json.dumps(str(folder / "pid")) +
                           ",'w') as f:\n    f.write(str(System.Diagnostics.Process.GetCurrentProcess().Id))")
            journal.write_text(
                'import os,time\n'
                's=GetTemplate(TemplateName="Geometry").CreateSystem()\n'
                'g=s.GetContainer(ComponentName="Geometry")\n'
                'g.Edit(Interactive=True,IsSpaceClaimGeometry=False,IsDiscoveryGeometry=False)\n'
                'try:\n'
                '    g.SendCommand(Language="Python",Command=' + json.dumps(pid_command) + ')\n'
                '    until=time.time()+150\n'
                '    while not os.path.exists(u' + json.dumps(str(folder / "stop")) + ') and time.time()<until:\n'
                '        time.sleep(0.3)\n'
                'finally:\n'
                '    g.Exit()\n', encoding="ascii")
            proc = subprocess.Popen([str(jobs._require_workbench()), "-B", "-R", str(journal)],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    cwd=folder, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                for _ in range(180):
                    if (folder / "pid").exists() and (folder / "pid").read_text().isdigit():
                        break
                    self.assertIsNone(proc.poll(), "Test Workbench exited before the editor was ready")
                    await asyncio.sleep(0.5)
                else:
                    self.fail("No isolated editor PID")
                pid = int((folder / "pid").read_text())
                async with connect(tmp) as client:
                    async def call(tool, **kwargs):
                        result = await client.call_tool("dm_live_" + tool, kwargs)
                        self.assertFalse(result.isError, result.content)
                        return result.structuredContent

                    start = await call("attach", pid=pid)
                    self.assertEqual(start["status"], "attached", start)
                    self.assertEqual(start["pid"], pid)
                    self.assertEqual(start["feature_count"], 3)
                    self.assertEqual(start["body_count"], 0)
                    session = start["session_id"]
                    self.assertTrue(session.startswith(str(pid) + "-"))
                    first = await call("apply", session_id=session, revision=start["revision"],
                                       features=[{"kind": "box", "size": [100, 70, 8], "name": "底板"}])
                    self.assertEqual(first["status"], "applied", first)
                    self.assertAlmostEqual(first["volume_mm3"], 56000, places=5)
                    target = first["features"][-1]["id"]
                    stale = await call("depth", session_id=session, revision=start["revision"],
                                       feature_id=target, depth_mm=15)
                    self.assertEqual(stale["status"], "conflict", stale)
                    self.assertEqual(stale["revision"], first["revision"])
                    deeper = await call("depth", session_id=session, revision=first["revision"],
                                        feature_id=target, depth_mm=12)
                    self.assertEqual(deeper["status"], "applied", deeper)
                    self.assertEqual(deeper["feature_count"], first["feature_count"])
                    self.assertAlmostEqual(deeper["volume_mm3"], 84000, places=5)
                    slots = [{"kind": "extrude", "operation": "cut", "depth": "through_all",
                              "profile": {"kind": "rectangle", "corner": [x, 21], "size": [10, 28],
                                          "corner_radius": 5}} for x in (10, 80)]
                    holes = [{"kind": "hole", "center": [x, y, 0], "diameter": 4}
                             for x in range(25, 76, 10) for y in (10, 60)]
                    side = {"kind": "hole", "axis": "Y", "center": [50, 70, 4], "diameter": 4, "depth": -12}
                    part = await call("apply", session_id=session, revision=deeper["revision"],
                                      features=slots + holes + [side])
                    self.assertEqual(part["status"], "applied", part)
                    self.assertEqual(part["unit"], start["unit"])
                    self.assertGreater(part["bodies"][0]["faces"], 25)
                    expected = 84000 - 12 * (2 * (180 + 25 * math.pi) + 13 * math.pi * 4)
                    self.assertAlmostEqual(part["volume_mm3"], expected, places=4)
                    self.assertEqual(len(part["applied"]), 15)
                    self.assertTrue(all(step["delta_mm3"] < 0 for step in part["applied"]))
                    snap = await client.call_tool("dm_live_view", {"session_id": session, "view": "iso"})
                    self.assertFalse(snap.isError, snap.content)
                    self.assertTrue(base64.b64decode(snap.content[0].data).startswith(b"\x89PNG\r\n\x1a\n"))
                async with connect(tmp) as fresh:
                    restored = (await fresh.call_tool("dm_live_attach", {"pid": pid})).structuredContent
                    self.assertEqual(restored["session_id"], session)
                    self.assertEqual(restored["revision"], part["revision"])
            finally:
                (folder / "stop").touch()
                await asyncio.to_thread(proc.wait, timeout=50)
