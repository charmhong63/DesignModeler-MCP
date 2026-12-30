"""Validated design inputs. All dimensions are millimetres, all angles degrees."""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

Coord = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Length = Annotated[Coord, Field(gt=0)]
Point2 = Annotated[tuple[Coord, ...], Field(min_length=2, max_length=2)]
Point3 = Annotated[tuple[Coord, ...], Field(min_length=3, max_length=3)]
Size2 = Annotated[tuple[Length, ...], Field(min_length=2, max_length=2)]
Size3 = Annotated[tuple[Length, ...], Field(min_length=3, max_length=3)]
Plane = Literal["XY", "YZ", "XZ"]
Axis = Literal["X", "Y", "Z"]
Op = Literal["add", "cut", "frozen"]
Format = Literal["step", "x_t", "iges"]
Label = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[\w一-鿿 -]+$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Circle(Input):
    kind: Literal["circle"]
    center: Point2 = (0, 0)
    radius: Length


class Rectangle(Input):
    kind: Literal["rectangle"]
    corner: Point2 = Field(default=(0, 0), description="Lower left (u,v)")
    size: Size2
    corner_radius: Coord = Field(default=0, ge=0)

    @model_validator(mode="after")
    def radius_fits(self):
        if 2 * self.corner_radius > min(self.size):
            raise ValueError("corner_radius must be <= half the smaller side")
        return self


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _intersects(a, b, c, d):
    for axis in (0, 1):
        if (max(a[axis], b[axis]) < min(c[axis], d[axis])
                or max(c[axis], d[axis]) < min(a[axis], b[axis])):
            return False
    return (_cross(a, b, c) * _cross(a, b, d) <= 0
            and _cross(c, d, a) * _cross(c, d, b) <= 0)


class Polygon(Input):
    kind: Literal["polygon"]
    points: list[Point2] = Field(min_length=3, max_length=256,
                                 description="Ordered vertices, automatically closed")

    @model_validator(mode="after")
    def simple_loop(self):
        p = self.points
        if p[0] == p[-1]:
            p = self.points = p[:-1]
        if len(p) < 3 or len(set(p)) != len(p):
            raise ValueError("A polygon needs at least 3 distinct vertices, with no repeats")
        edges = list(zip(p, p[1:] + p[:1]))
        if not any(_cross(p[0], a, b) for a, b in edges):
            raise ValueError("Polygon vertices are collinear")
        for i, (a, b) in enumerate(edges):
            for j in range(i + 2, len(edges)):
                if i == 0 and j == len(edges) - 1:
                    continue
                if _intersects(a, b, *edges[j]):
                    raise ValueError(f"Polygon edges {i+1} and {j+1} intersect")
        return self


Profile = Annotated[Union[Circle, Rectangle, Polygon], Field(discriminator="kind")]


class Feature(Input):
    name: Label | None = None
    operation: Op = Field(default="add", description="Add material, cut material, or add a separate frozen body")


class Box(Feature):
    kind: Literal["box"]
    corner: Point3 = Field(default=(0, 0, 0), description="Minimum x,y,z")
    size: Size3 = Field(description="Lengths along +X,+Y,+Z")
    corner_radius: Coord = Field(default=0, ge=0, description="Rounds the four vertical edges")

    @model_validator(mode="after")
    def radius_fits(self):
        if 2 * self.corner_radius > min(self.size[:2]):
            raise ValueError("corner_radius must be <= half the smaller XY dimension")
        return self


class Cylinder(Feature):
    kind: Literal["cylinder"]
    base: Point3 = Field(default=(0, 0, 0), description="Base center x,y,z")
    axis: Axis = "Z"
    radius: Length
    height: Coord = Field(description="Signed distance along axis")

    @model_validator(mode="after")
    def height_nonzero(self):
        if self.height == 0:
            raise ValueError("height must be nonzero")
        return self


class Hole(Input):
    kind: Literal["hole"]
    name: Label | None = None
    center: Point3 = Field(description="x,y,z of hole start. For through_all the axial coordinate is ignored.")
    axis: Axis = "Z"
    diameter: Length
    depth: Coord | Literal["through_all"] = Field(
        default="through_all", description="Signed distance from center, or through in both directions")

    @model_validator(mode="after")
    def depth_nonzero(self):
        if self.depth == 0:
            raise ValueError("depth must be nonzero")
        return self


class SketchFeature(Feature):
    plane: Plane = Field(default="XY", description="Sketch (u,v) axes. XY uses (x,y), YZ (y,z), XZ (x,z)")
    offset: Coord = Field(default=0, description="Global coordinate on the remaining axis Z, X or Y")
    profile: Profile


class Extrude(SketchFeature):
    kind: Literal["extrude"]
    depth: Coord | Literal["through_all"] = Field(
        description="Signed global distance along remaining axis, or through_all for a cut")

    @model_validator(mode="after")
    def depth_ok(self):
        if self.depth == 0 or (self.depth == "through_all" and self.operation != "cut"):
            raise ValueError("Use nonzero depth. through_all is only valid for cuts")
        return self


class Revolve(SketchFeature):
    kind: Literal["revolve"]
    axis: Literal["u", "v"] = Field(description="Local horizontal (u) or vertical (v) sketch axis through origin")
    angle: Coord = Field(default=360, ge=-360, le=360, description="Signed sweep in degrees")

    @model_validator(mode="after")
    def valid_sweep(self):
        if self.angle == 0:
            raise ValueError("angle must be nonzero")
        k = 1 if self.axis == "u" else 0
        p = self.profile
        if isinstance(p, Circle):
            if abs(p.center[k]) <= p.radius:
                raise ValueError("Revolved circle must be clear of the rotation axis")
        else:
            limits = ([v[k] for v in p.points] if isinstance(p, Polygon)
                      else [p.corner[k], p.corner[k] + p.size[k]])
            if min(limits) < 0 < max(limits):
                raise ValueError("Profile must not cross the rotation axis")
        return self


Step = Annotated[Union[Box, Cylinder, Hole, Extrude, Revolve], Field(discriminator="kind")]


def operation(step: Step) -> Op:
    return "cut" if isinstance(step, Hole) else step.operation


class Model(Input):
    name: Label = "Part"
    features: list[Step] = Field(min_length=1, max_length=150, description="Ordered solid modelling steps, in mm")
    exports: list[Format] = Field(default_factory=lambda: ["step"], max_length=3,
                                  description="Additional CAD exports. Native .wbpj and .agdb are always saved")
    preview: bool = Field(default=True, strict=True, description="Create an offline 3D viewer and an STL in mm")

    @model_validator(mode="after")
    def valid_sequence(self):
        if len(set(self.exports)) != len(self.exports):
            raise ValueError("Duplicate export formats")
        active = False
        for i, feature in enumerate(self.features, 1):
            op = operation(feature)
            if op == "cut" and not active:
                raise ValueError(f"Feature {i} requires an earlier add. Frozen bodies cannot be cut")
            active |= op == "add"
        return self
