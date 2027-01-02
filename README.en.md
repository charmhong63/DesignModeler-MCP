# DesignModeler MCP

[中文文档](README.md) · [MIT License](LICENSE) · [Examples](examples)

A local MCP server for Ansys DesignModeler on Windows. Connect an AI client to a running editor, inspect the feature tree, edit a solid and capture the native viewport. Batch builds create separate Workbench projects with editable geometry and optional STEP, Parasolid, IGES and STL exports.

| Original plate | Same editor after raising the boss and cutting two slots and two blind holes |
| --- | --- |
| ![Original plate](docs/live-before.png) | ![Edited plate](docs/live-after.png) |

| [Patterned bracket](examples/bracket.json) | [Three-section loft](examples/loft.json) |
| --- | --- |
| ![Boolean, fillet, chamfer, mirror and patterns](docs/bracket.png) | ![Lofted connector](docs/loft.png) |

See the [advanced guide in Chinese](docs/advanced.md) for JSON examples of selections, sketch dimensions, native features, DXF reconstruction and a complete Meshing and Fluent run.

## Quick start

Use Windows with a working, licensed installation of Ansys Workbench and DesignModeler. The live adapter uses version-specific COM, ACT and JScript interfaces. It has been tested with Ansys 2024 R2. Compatibility with other versions is unverified.

Run these commands in PowerShell. The installer looks for Python 3.10 or newer, including the Python bundled with Ansys. The execution policy below applies only to the installer process.

```powershell
git clone https://github.com/charmhong63/DesignModeler-MCP.git
cd DesignModeler-MCP
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\setup.ps1
.\.venv\Scripts\python.exe .\demo.py --dry-run
```

The dry run lists the 19 tools and generates a script for the [mounting plate](examples/plate.json) without launching Workbench. To select a specific installation, pass `-PythonExe` and `-RunWB2` with absolute paths to the installer. If you downloaded a source archive, extract it and run the last two commands from its root. On upgrades rerun setup to install the DXF dependency and restart the MCP server to refresh the tool schemas.

* **Codex** can use the generated `.codex/config.toml` in a trusted project. If the file already exists, merge the server entry from `client-config/codex.toml`.
* **Other local stdio clients** can import `client-config/mcp.json` or merge the `mcpServers.designmodeler` entry into their configuration. Restart the MCP server after changing its configuration.

## Edit an open model

Use a copy for the first edit. Run DesignModeler and the client on the same Windows desktop at the same privilege level. Finish any active sketch or feature, close dialogs and switch to Modeling.

> Connect to my open DesignModeler window. Show the project path, feature tree, body count and current viewport. Leave the geometry unchanged.

1. Use `dm_live_sessions` to find open editors. If more than one is open, select the intended PID with `dm_live_attach`.
2. Read the snapshot. Supply its `session_id` and latest `revision` to each edit. Dimensions use millimetres and angles use degrees.
3. Use `dm_live_topology` to query bodies, faces, edges or vertices, and `dm_live_select` to highlight a selection. Requery after regeneration. Specify `expected` to reject selections of the wrong size.
4. Append up to 30 features per call with `dm_live_apply`. Use `dm_live_depth` to change the primary depth of an extrusion that reports `depth_mm`. Use `dm_live_sketch` to update driving dimensions or add dimensions and geometric constraints.
5. Review the measurements and capture a PNG with `dm_live_view`. To undo one MCP edit, pass its `checkpoint_id` and post-edit revision to `dm_live_undo` in the same session. Restoration replaces unsaved geometry and creates another checkpoint.
6. The default `dm_live_save` mode backs up current geometry and the last saved project on disk. Explicit `geometry` mode writes the linked database. The `project` mode requests an asynchronous save of an existing project. Confirm completion in Workbench.

**Live edits change the open model immediately. There is no automatic save or rollback.** Avoid concurrent manual edits. After a conflict, timeout or partial result, inspect the model again before retrying. Earlier steps may have succeeded. Model paths, feature names, geometry data and requested screenshots are returned to the AI client. Check its data handling policy before using confidential projects.

## Build a separate project

Get a recipe from `dm_example` and validate it with `dm_build(dry_run=true)`. Set `dry_run=false` to create a new project. Poll `dm_job` with the returned job ID until the build finishes. Use `dm_list` to find past runs, `dm_preview` for a mesh preview and `dm_open` to open a saved project. Keep the MCP client running during the build.

```powershell
# Read-only discovery of open editors
.\.venv\Scripts\python.exe .\demo.py --live

# Build an example and render its mesh using Chrome or Edge
.\.venv\Scripts\python.exe .\demo.py --example plate --image iso
```

Outputs go to `output/<job_id>/` by default. Keep `model.wbpj` together with `model_files/` when moving a project. Set `DM_MCP_OUTPUT` to select another directory.

The six recipes are `plate`, `shaft`, `bracket`, `elbow`, `loft` and `cavity`. Native operations include body Booleans, rounds and chamfers, sweep, loft, shell, linear and circular body patterns, mirror, STEP/Parasolid import, named selections, shared topology and filling an enclosed cavity. Advanced builds may briefly open a separate interactive editor. The Workbench journal executes the ACT operations listed in the JScript comments.

## From DXF to Fluent

1. Call `dm_drawing` with the absolute path to [channel.dxf](examples/channel.dxf). Review the returned `model` and pass it to `dm_build`, or set `build=true` in the drawing call. The importer extrudes a single closed XY section with nested cutouts. It reads DXF thickness or accepts `depth_mm`. Circles stay analytic. Other curves are approximated. Scans and automatic interpretation of multiple views are outside its scope.
2. Call `dm_cfd` with the resulting geometry `job_id` or the live `session_id` and `revision`. Both create a separate project. Set `flow` to `{"element_size_mm":1.5}` to generate only a mesh.
3. For the channel example, use `{"element_size_mm":1.5,"inlet":"min_x","outlet":"max_x","velocity_m_s":0.025,"iterations":220}` as `flow` to mesh and solve. This requires a single fluid volume and the appropriate Ansys licenses. This preset runs steady laminar air with a velocity inlet, zero-gauge pressure outlet and walls elsewhere. Ports are reassigned by unique face centroid after CAD transfer.
4. Poll the new job with `dm_job`. Inspect the selected ports, residuals, convergence flag, mass imbalance and pressure drop. A completed run alone does not establish convergence or validate the physics. Results include `grid.msh`, `mesh.wbpj` with its project directory and, for successful solves, `flow.cas.h5` and `flow.dat.h5`.

## Tests

For offline development, use Python 3.10+ and run the following commands from the repository root. These tests do not require Ansys.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

To include local integration tests, set `DM_MCP_TEST_ANSYS=1` for batch jobs, `DM_MCP_TEST_LIVE=1` for an isolated interactive session and `DM_MCP_TEST_CFD=1` for the DXF-to-Fluent test. These tests use local Ansys licenses.

## License

The source is available under the [MIT License](LICENSE). This independent project is unaffiliated with Ansys. Ansys software and licenses are distributed separately. Third-party components retain their own licenses.
