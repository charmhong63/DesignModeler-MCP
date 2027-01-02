"""Translate a typed recipe to DesignModeler JScript. No client code is evaluated."""

import json
import math
from pathlib import Path

from .model import (Box, Circle, Cylinder, Hole, ImportCAD, Loft, Model, Native, Polygon,
                    Rectangle, Revolve, Step, Sweep, operation)


def local_file(value, suffixes):
    """Only read an explicitly supplied ordinary local file of a supported type."""
    supplied = Path(value)
    if not supplied.is_absolute() or str(supplied).startswith(("//", "\\\\")) or ":" in supplied.name:
        raise ValueError("Use an absolute local path, without network shares or device paths")
    path = supplied.resolve(strict=True)
    if str(path).startswith(("//", "\\\\")) or not path.is_file() or path.suffix.lower() not in suffixes:
        raise ValueError("Unexpected input file. Supported extensions: " + ", ".join(sorted(suffixes)))
    return path


def _number(value: float) -> str:
    if not math.isfinite(value):
        raise ValueError("Coordinate overflow")
    return format(value, ".16g")


def _edges(profile, scale=1.0, swap=False):
    def edge(command, *args):
        if swap:
            # The ZX convention interchanges sketch axes and reverses winding.
            if command == "Circle":
                args = args[1], args[0], args[2]
            elif command == "ArcCtrEdge":
                args = args[1], args[0], args[5], args[4], args[3], args[2]
            else:
                args = args[1], args[0], args[3], args[2]
        return f"sk.{command}({', '.join(_number(x * scale) for x in args)});"

    if isinstance(profile, Circle):
        yield edge("Circle", *profile.center, profile.radius)
    elif isinstance(profile, Polygon):
        points = profile.points
        for a, b in zip(points, points[1:] + points[:1]):
            yield edge("Line", *a, *b)
    else:
        x, y = profile.corner
        w, h = profile.size
        r = profile.corner_radius
        u, v = x + w, y + h
        if w == h == 2 * r:
            yield edge("Circle", x + r, y + r, r)
            return
        # Walk counterclockwise from the bottom edge. Adjacent arcs meet on slots.
        corners = [
            (x + r, y, u - r, y, u - r, y + r, u, y + r),
            (u, y + r, u, v - r, u - r, v - r, u - r, v),
            (u - r, v, x + r, v, x + r, v - r, x, v - r),
            (x, v - r, x, y + r, x + r, y + r, x + r, y),
        ]
        for i, (a, b, c, d, cx, cy, ex, ey) in enumerate(corners):
            if (w if i % 2 == 0 else h) > 2 * r:
                yield edge("Line", a, b, c, d)
            if r:
                yield edge("ArcCtrEdge", cx, cy, c, d, ex, ey)


def _sketch(step):
    if isinstance(step, Box):
        profile = Rectangle(kind="rectangle", corner=step.corner[:2], size=step.size[:2],
                            corner_radius=step.corner_radius)
        return "XY", step.corner[2], profile
    if isinstance(step, (Cylinder, Hole)):
        if isinstance(step, Hole):
            (x, y, z), r = step.center, step.diameter / 2
        else:
            (x, y, z), r = step.base, step.radius
        plane, offset, center = {
            "X": ("YZ", x, (y, z)), "Y": ("XZ", y, (x, z)), "Z": ("XY", z, (x, y))
        }[step.axis]
        if isinstance(step, Hole) and step.depth == "through_all":
            offset = 0
        return plane, offset, Circle(kind="circle", center=center, radius=r)
    return step.plane, step.offset, step.profile


def _draw(plane, offset, profile, tag, scale, zx, path=None):
    # In the XZ convention u=X,v=Z, the sketch normal points towards -Y.
    swap = plane == "XZ" and zx
    sign = -1 if plane == "XZ" and not swap else 1
    api_plane = "ZX" if plane == "XZ" else plane
    lines = [f"var pl = agb.Get{api_plane}Plane();"]
    if offset:
        lines.extend([
            "pl = agb.PlaneFromPlane(pl);",
            f"pl.AddTransform(agc.XformZOffset, {_number(offset * sign * scale)});",
            f'pl.Name = "Plane_{tag}";',
            "agb.Regen();",
        ])
    lines += ["agb.SetActivePlane(pl);", "var sk = pl.NewSketch();", f'sk.Name = "Profile_{tag}";']
    if path is None:
        lines.extend(_edges(profile, scale, swap))
        if isinstance(profile, Rectangle) and not profile.corner_radius:
            # Keep the four sides joined when driving dimensions are changed later.
            horizontal, vertical = ("VerticalCon", "HorizontalCon") if swap else ("HorizontalCon", "VerticalCon")
            lines.extend([
                "for (var i=1; i<=4; i++) {",
                "  var side = sk.Edges.Item(i), nextSide = sk.Edges.Item((i%4)+1);",
                f"  if (i%2) pl.{horizontal}(side); else pl.{vertical}(side);",
                "  pl.CoincidentCon(side.End, side.EndX, side.EndY, nextSide.Base, side.EndX, side.EndY);",
                "}",
            ])
    else:
        def point(p):
            return ", ".join(_number(x * scale) for x in (p[::-1] if swap else p))
        if path.arc_center is not None:
            a, b = path.path[::-1] if swap else path.path
            lines.append(f"sk.ArcCtrEdge({point(path.arc_center)}, {point(a)}, {point(b)});")
        else:
            lines.extend(f"sk.Line({point(a)}, {point(b)});" for a,b in zip(path.path, path.path[1:]))
    return lines + ["pl.EvalDimCons();", "agb.Regen();"]


def _feature(step: Step, index: int, *, scale=1.0, zx=False, prefix=""):
    name = f"{prefix}F{index:03d}_{step.name or step.kind}"
    tag = f"{prefix}{index:03d}"
    if isinstance(step, Native):
        payload = step.model_dump(mode="json", exclude_none=True)
        if isinstance(step, ImportCAD):
            payload["path"] = str(local_file(step.path, {".stp", ".step", ".x_t", ".x_b"}))
        if step.kind == "named_selection":
            name = step.name
        return {"name": name, "operation": "native", "plane": None, "native": payload,
                "script": "// ACT: " + json.dumps(payload, ensure_ascii=True)}
    op = operation(step)
    mode = "agc." + op.capitalize()
    if isinstance(step, Loft):
        lines = []
        plane = step.plane
        for j, section in enumerate(step.sections):
            lines.extend(_draw(plane, section.offset, section.profile, f"{tag}_{j}", scale, zx))
            lines.append(f"var section{j} = sk;")
        lines.append(f"var feature = agb.Skin({mode}, agc.No, 0, 0);")
        lines.extend(f"feature.AddBaseObject(section{j});" for j in range(len(step.sections)))
    else:
        plane, offset, profile = _sketch(step)
        swap = plane == "XZ" and zx
        sign = -1 if plane == "XZ" and not swap else 1
        lines = _draw(plane, offset, profile, tag, scale, zx)
    if isinstance(step, Sweep):
        lines.append("var sweepProfile = sk;")
        lines.extend(_draw(step.path_plane, step.path_offset, None, tag+"_path", scale, zx, path=step))
        align = "AlignTangent" if step.alignment == "tangent" else "AlignGlobal"
        cmd = (f"agb.Sweep({mode}, sweepProfile, sk, agc.{align}, {_number(step.scale)}, "
               f"{_number(step.turns)}, agc.No, 0, 0)")
        if step.path_plane == "XZ":
            plane = "XZ"
    elif isinstance(step, Revolve):
        axis = "GetXAxis" if (step.axis == "u") != swap else "GetYAxis"
        direction = "DirNormal" if step.angle > 0 else "DirReversed"
        cmd = (f"agb.Revolve({mode}, sk, pl.{axis}(), agc.{direction}, "
               f"{_number(abs(step.angle))}, 0, agc.No, 0, 0)")
    elif not isinstance(step, Loft):
        if isinstance(step, Box):
            depth = step.size[2]
        elif isinstance(step, Cylinder):
            depth = step.height
        else:
            depth = step.depth
        if depth == "through_all":
            extent = "agc.DirSymmetric, agc.ExtentThruAll, 0"
        else:
            direction = "DirNormal" if depth * sign > 0 else "DirReversed"
            extent = f"agc.{direction}, agc.ExtentFixed, {_number(abs(depth) * scale)}"
        cmd = f"agb.Extrude({mode}, sk, {extent}, agc.ExtentFixed, 0, agc.No, 0, 0)"
    if not isinstance(step, Loft):
        lines.append(f"var feature = {cmd};")
    lines.extend([f"feature.Name = {json.dumps(name)};", "agb.Regen();"])
    return {"name": name, "operation": op, "plane": plane, "script": "\n".join(lines)}


def compile_live(features: list[Step], first: int, mm_per_unit: float, zx: bool) -> list[dict]:
    """Append to a live model without changing its units or coordinate convention."""
    return [_feature(s, i, scale=1 / mm_per_unit, zx=zx, prefix="MCP_")
            for i, s in enumerate(features, first)]


def compile_model(model: Model) -> list[dict]:
    steps = [_feature(s, i) for i, s in enumerate(model.features, 1)]
    units = "agb.SetSessionUnits(agc.UnitMillimeter, agc.UnitDegree, agc.No);"
    if "native" not in steps[0]:
        steps[0]["script"] = units + "\n" + steps[0]["script"]
    return steps


def combined_script(steps: list[dict]) -> str:
    return "\n\n".join(step["script"] for step in steps) + "\n"
