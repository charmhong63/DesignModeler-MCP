"""Translate a planar DXF section into a standard, reviewable DesignModeler recipe."""

import json
import math
import os
from pathlib import Path
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "dm_mcp"

from .jscript import local_file
from .model import Circle, Model, Polygon, _intersects


def parse(**options):
    """Keep CAD parsing and native numeric libraries isolated from the stdio server."""
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve())],
            input=json.dumps(options, allow_nan=False).encode("ascii"),
            capture_output=True,
            env=dict(os.environ, OPENBLAS_NUM_THREADS="1"),
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise ValueError("DXF parsing timed out. Select a smaller profile layer.") from None
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-600:] or "DXF parser failed")
    result = json.loads(proc.stdout)
    if "error" in result:
        raise ValueError(result["error"])
    return result


def _chain(paths, tol):
    """Join unbranched linework. Never add a closing edge across an open gap."""
    while paths:
        path = paths.pop()
        while math.dist(path[0], path[-1]) > tol:
            choices = [
                (i, reverse)
                for i, p in enumerate(paths)
                for reverse in (False, True)
                if math.dist(path[-1], p[-1 if reverse else 0]) <= tol
            ]
            if len(choices) != 1:
                raise ValueError("Open or branching DXF contour near %r. Select one profile layer." % (path[-1],))
            i, reverse = choices[0]
            segment = paths.pop(i)
            path.extend((segment[::-1] if reverse else segment)[1:])
            if len(path) > 257:
                raise ValueError("More than 256 vertices in a contour. Simplify the drawing.")
        yield Polygon(kind="polygon", points=path[:-1])


def _edges(poly):
    return zip(poly.points, poly.points[1:] + poly.points[:1])


def _contains(shape, point):
    if isinstance(shape, Circle):
        return math.dist(shape.center, point) < shape.radius
    x, y = point
    return (
        sum(
            (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]
            for a, b in _edges(shape)
        )
        % 2
        == 1
    )


def _conflict(a, b):
    if isinstance(a, Polygon) and isinstance(b, Polygon):
        return any(_intersects(p, q, r, s) for p, q in _edges(a) for r, s in _edges(b))
    if isinstance(b, Circle):
        if isinstance(a, Circle):
            d = math.dist(a.center, b.center)
            return abs(a.radius - b.radius) <= d <= a.radius + b.radius
        a, b = b, a
    x, y = a.center
    for p, q in _edges(b):
        u, v = q[0] - p[0], q[1] - p[1]
        t = min(1, max(0, ((x - p[0]) * u + (y - p[1]) * v) / (u * u + v * v)))
        nearest = math.hypot(x - p[0] - t * u, y - p[1] - t * v)
        if nearest <= a.radius <= max(math.dist(a.center, p), math.dist(a.center, q)):
            return True
    return False


def _make_model(profiles, thickness):
    if not profiles or len(profiles) > 150:
        raise ValueError("Select 1 to 150 closed contours")
    steps = []
    for i, profile in enumerate(profiles):
        if any(_conflict(profile, other) for other in profiles[:i]):
            raise ValueError("Overlapping or touching DXF boundaries. Isolate a single section.")
        sample = (
            (profile.center[0] + profile.radius, profile.center[1])
            if isinstance(profile, Circle)
            else profile.points[0]
        )
        level = sum(_contains(other, sample) for j, other in enumerate(profiles) if j != i)
        cut = level % 2 == 1
        steps.append(
            (
                level,
                dict(
                    kind="extrude",
                    profile=profile,
                    operation="cut" if cut else "add",
                    depth="through_all" if cut else thickness,
                ),
            )
        )
    return Model(name="DXF", features=[s for _, s in sorted(steps, key=lambda p: p[0])], exports=["step", "x_t"])


def read(path, depth_mm=None, layer=None, unit=None, chord_mm=0.05):
    import ezdxf
    from ezdxf.path import make_path
    from ezdxf.units import conversion_factor

    source = local_file(path, {".dxf"})
    if source.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("DXF is too large. Export the required section separately.")
    doc = ezdxf.readfile(source)
    if not doc.units and not unit:
        raise ValueError("DXF has no length unit. Specify unit explicitly.")
    scale = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4}[unit] if unit else conversion_factor(doc.units, 4)
    profiles, paths, approximated, levels, heights, layers = [], [], [], [], set(), set()
    for ent in doc.modelspace():
        if layer is not None and ent.dxf.layer.casefold() != layer.casefold():
            continue
        kind = ent.dxftype()
        if kind in {"TEXT", "MTEXT", "DIMENSION", "POINT", "HATCH", "LEADER", "MLEADER", "VIEWPORT", "ATTDEF"}:
            continue
        if kind not in {"CIRCLE", "ARC", "LINE", "LWPOLYLINE", "POLYLINE", "ELLIPSE", "SPLINE"}:
            raise ValueError(
                f"Unsupported {kind} on layer {ent.dxf.layer}. Explode blocks or select a contour layer."
            )
        if len(paths) + len(profiles) >= 2048:
            raise ValueError("Too many entities in the section")
        layers.add(ent.dxf.layer)
        thickness = ent.dxf.get("thickness", 0) if ent.dxf.is_supported("thickness") else 0
        if thickness:
            heights.add(thickness * scale)
        if kind == "CIRCLE":
            if abs(ent.dxf.extrusion.normalize().z) < 1 - 1e-8:
                raise ValueError("Select geometry parallel to XY")
            p = ent.ocs().to_wcs(ent.dxf.center)
            levels.append(p.z * scale)
            profiles.append(
                Circle(kind="circle", center=(p.x * scale, p.y * scale), radius=ent.dxf.radius * scale)
            )
            continue
        curve = make_path(ent)
        if curve.has_curves:
            approximated.append(ent.dxf.handle)
        points = []
        for p in curve.flattening(chord_mm / scale, segments=4):
            levels.append(p.z * scale)
            point = (p.x * scale, p.y * scale)
            if not points or math.dist(point, points[-1]) > 1e-8:
                points.append(point)
            if len(points) > 257:
                raise ValueError("More than 256 vertices. Simplify the curve or increase chord_mm.")
        if len(points) < 2:
            raise ValueError("Empty or degenerate DXF edge")
        paths.append(points)
    if not levels or max(levels) - min(levels) > 1e-5:
        raise ValueError("Select a nonempty, single XY section")
    profiles.extend(_chain(paths, 1e-5))
    if depth_mm is None:
        if not heights and doc.header.get("$THICKNESS", 0):
            heights.add(doc.header["$THICKNESS"] * scale)
        if len(heights) != 1 or min(heights) <= 0:
            raise ValueError("No unique positive DXF thickness. Provide depth_mm in mm.")
        depth_mm = heights.pop()
    model = _make_model(profiles, depth_mm)
    return {
        "model": model.model_dump(mode="json", exclude_none=True),
        "layers": sorted(layers),
        "depth_mm": depth_mm,
        "mm_per_unit": scale,
        "contours": len(profiles),
        "source_z_mm": levels[0],
        "approximated_handles": approximated,
        "chord_mm": chord_mm if approximated else None,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(read(**json.load(sys.stdin)), allow_nan=False))
    except Exception as exc:
        print(json.dumps({"error": str(exc)}))
