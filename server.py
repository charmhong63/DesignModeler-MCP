"""Local MCP stdio entry point."""

import asyncio
import base64
import json
import sys
from typing import Annotated, Any, Literal

from mcp.server.fastmcp import FastMCP, Image
from mcp.types import ToolAnnotations
from pydantic import Field

from dm_mcp import jobs, live
from dm_mcp.jscript import combined_script, compile_model
from dm_mcp.model import Length, Model, Step

mcp = FastMCP(
    "DesignModeler",
    instructions=(
        "Use dm_info and dm_example for discovery. Work in mm and degrees. "
        "For an open editor use dm_live_sessions and dm_live_attach. Check the target and current geometry. "
        "Use its session_id and latest revision with dm_live_apply or dm_live_depth. "
        "Inspect partial or conflicting results before editing. Never substitute a batch build for a live edit. "
        "For a separate project use dm_build with the complete ordered recipe. If starting or running, "
        "poll dm_job(wait_seconds=20) until completed, partial or failed. Never resubmit a running job. "
        "Inspect measured geometry and dm_preview. For batch revisions get the model with dm_job(include_model=true), "
        "change its features and submit a new build. Only call dm_open when the user wants the desktop UI."
    ),
    log_level="WARNING",
)
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
LOCAL = ToolAnnotations(destructiveHint=False, openWorldHint=False, idempotentHint=False)
EDIT = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False, idempotentHint=False)
Wait = Annotated[int, Field(ge=0, le=45, description="Max seconds to wait in this call, 0 for immediate status")]


@mcp.tool(annotations=READ)
def dm_info() -> dict[str, Any]:
    """Locate local Ansys Workbench and report capabilities. Does not check out a license."""
    exe = jobs.workbench()
    return {
        "workbench_found": exe is not None and sys.platform == "win32",
        "executable": str(exe) if exe else None, "output": str(jobs.OUTPUT),
        "mode": "dm_live_attach for an open editor, dm_build for an isolated batch project",
        "units": "mm, deg", "features": ["box", "cylinder", "hole", "extrude", "revolve"],
        "profiles": ["circle", "rectangle", "polygon"],
        "files": ["wbpj", "agdb", "step", "x_t", "iges", "stl_mm", "preview.html"],
        "examples": ["plate", "shaft"],
    }


@mcp.tool(annotations=READ)
async def dm_live_sessions() -> dict[str, Any]:
    """List open DesignModeler windows on this Windows desktop, with process IDs, units and busy state."""
    return await live.request("sessions")


@mcp.tool(annotations=READ)
async def dm_live_attach(pid: Annotated[int, Field(gt=0)] | None = None) -> dict[str, Any]:
    """Read a fresh snapshot from an already open editor. Omit pid only for a single window.

    Returns feature IDs, editable depth_mm, bodies, session_id and revision. Call again to see manual edits.
    No new project, permanent connection or save. Use this before modifying an open model.
    """
    return await live.request("attach", pid=pid)


@mcp.tool(annotations=EDIT)
async def dm_live_apply(session_id: str, revision: str,
                        features: Annotated[list[Step], Field(min_length=1, max_length=30)],
                        fit: bool = True) -> dict[str, Any]:
    """Append ordered features directly to an open DesignModeler model and regenerate its viewport.

    Use the latest session_id and revision. Submit ONLY new features in mm. A cut or hole may be first
    when the open model contains material. This changes the unsaved live model. Successful earlier steps
    persist if a later step fails. On conflict or partial results, inspect before proceeding. Never retry blindly.
    """
    return await live.request("apply", session_id=session_id, revision=revision, fit=fit,
                              features=[s.model_dump(mode="json") for s in features])


@mcp.tool(annotations=EDIT)
async def dm_live_depth(session_id: str, revision: str, feature_id: int,
                        depth_mm: Length, fit: bool = True) -> dict[str, Any]:
    """Change the primary depth of an existing fixed-depth extrusion, keeping its direction.

    Only use an id for which dm_live_attach reports depth_mm. Regenerates dependent geometry in the editor.
    This changes the unsaved live model. Review the result before any further changes.
    """
    return await live.request("depth", session_id=session_id, revision=revision, feature_id=feature_id,
                              depth_mm=depth_mm, fit=fit)


@mcp.tool(annotations=LOCAL)
async def dm_live_view(session_id: str, view: Literal["current", "iso", "top", "front", "right"] = "current",
                       fit: bool = False) -> Image:
    """Capture a PNG from the actual open DesignModeler viewport. Non-current views also reorient and fit it."""
    reply = await live.request("view", session_id=session_id, view=view, fit=fit)
    if "image" not in reply:
        raise RuntimeError(reply.get("error", "DesignModeler image capture failed"))
    return Image(data=base64.b64decode(reply["image"]), format="png")


@mcp.tool(annotations=READ)
def dm_example(example: Literal["plate", "shaft"] = "plate") -> dict[str, Any]:
    """Get editable dm_build arguments for a rounded mounting plate with a boss or a hollow stepped shaft."""
    path = jobs.ROOT / "examples" / f"{example}.json"
    return {"model": json.loads(path.read_text(encoding="utf-8"))}


@mcp.tool(annotations=LOCAL)
async def dm_build(model: Model, dry_run: bool = False, wait_seconds: Wait = 40) -> dict[str, Any]:
    """Build a new editable DesignModeler project from ordered solid features in mm.

    A box uses its minimum corner. Cylinder heights and blind-hole depths are signed global
    distances. Holes default to through_all in both directions. To make a slot, extrude
    a rectangle with corner_radius equal to half its smaller side, with operation cut.
    Frozen bodies stay separate and cannot be cut. dry_run validates inputs and returns
    JScript without launching Ansys. Stay connected and poll dm_job for starting/running results.
    """
    if dry_run:
        steps = compile_model(model)
        return {"status": "validated", "feature_count": len(steps), "script": combined_script(steps)}
    job_id = jobs.submit(model)
    return await jobs.wait_for(job_id, wait_seconds)


@mcp.tool(annotations=READ)
async def dm_job(job_id: str, wait_seconds: Wait = 0, include_model: bool = False) -> dict[str, Any]:
    """Read progress, measured bodies, per-feature volume changes, errors and output paths.

    Use include_model to recover the exact input recipe for a revision, including after a failed build.
    partial means the native project was saved but a requested export or preview failed.
    """
    return await jobs.wait_for(job_id, wait_seconds, include_model)


@mcp.tool(annotations=READ)
def dm_list(limit: Annotated[int, Field(ge=1, le=100)] = 10) -> dict[str, Any]:
    """Find recent jobs in this server's output directory, including jobs from prior sessions."""
    return {"jobs": jobs.recent(limit)}


@mcp.tool(annotations=READ)
async def dm_preview(job_id: str, view: Literal["iso", "top", "front", "right"] = "iso") -> Image:
    """View the actual exported mesh as a PNG via a temporary local headless browser. Requires preview=true."""
    from dm_mcp.preview import screenshot
    folder = jobs.folder_for(job_id)
    result = jobs.status(folder)
    if "preview" not in result.get("files", {}):
        raise ValueError("No verified mesh preview for this job. Check dm_job or rebuild with preview=true.")
    png = await asyncio.to_thread(screenshot, folder, result, view)
    return Image(data=png, format="png")


@mcp.tool(annotations=LOCAL)
def dm_open(job_id: str) -> dict[str, Any]:
    """Launch the saved project in a visible Workbench/DesignModeler session on explicit user request."""
    return jobs.open_model(job_id)


if __name__ == "__main__":
    mcp.run(transport="stdio")
