"""Translate a typed recipe to DesignModeler JScript. No client code is evaluated."""

import json
import math

from .model import Box, Circle, Cylinder, Hole, Model, Polygon, Rectangle, Revolve, Step, operation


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


def _feature(step: Step, index: int, *, scale=1.0, zx=False, prefix=""):
    plane, offset, profile = _sketch(step)
    # In the XZ convention u=X,v=Z, the sketch normal points towards -Y.
    swap = plane == "XZ" and zx
    sign = -1 if plane == "XZ" and not swap else 1
    api_plane = "ZX" if plane == "XZ" else plane
    name = f"{prefix}F{index:03d}_{step.name or step.kind}"
    lines = [f"var pl = agb.Get{api_plane}Plane();"]
    if offset:
        lines.extend([
            "pl = agb.PlaneFromPlane(pl);",
            f"pl.AddTransform(agc.XformZOffset, {_number(offset * sign * scale)});",
            f'pl.Name = "{prefix}Plane_{index:03d}";',
            "agb.Regen();",
        ])
    lines += [
        "agb.SetActivePlane(pl);",
        "var sk = pl.NewSketch();",
        f'sk.Name = "{prefix}Profile_{index:03d}";',
        *_edges(profile, scale, swap),
        "pl.EvalDimCons();",
        "agb.Regen();",
    ]
    op = operation(step)
    mode = "agc." + op.capitalize()
    if isinstance(step, Revolve):
        axis = "GetXAxis" if (step.axis == "u") != swap else "GetYAxis"
        direction = "DirNormal" if step.angle > 0 else "DirReversed"
        cmd = (f"agb.Revolve({mode}, sk, pl.{axis}(), agc.{direction}, "
               f"{_number(abs(step.angle))}, 0, agc.No, 0, 0)")
    else:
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
    lines.extend([f"var feature = {cmd};", f"feature.Name = {json.dumps(name)};", "agb.Regen();"])
    return {"name": name, "operation": op, "plane": plane, "script": "\n".join(lines)}


def compile_live(features: list[Step], first: int, mm_per_unit: float, zx: bool) -> list[dict]:
    """Append to a live model without changing its units or coordinate convention."""
    return [_feature(s, i, scale=1 / mm_per_unit, zx=zx, prefix="MCP_")
            for i, s in enumerate(features, first)]


def compile_model(model: Model) -> list[dict]:
    steps = [_feature(s, i) for i, s in enumerate(model.features, 1)]
    units = "agb.SetSessionUnits(agc.UnitMillimeter, agc.UnitDegree, agc.No);"
    steps[0]["script"] = units + "\n" + steps[0]["script"]
    return steps


def combined_script(steps: list[dict]) -> str:
    return "\n\n".join(step["script"] for step in steps) + "\n"
