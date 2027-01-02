# Shared by the live ACT driver and Workbench geometry journals (IronPython 2.7).
class _DMNative(object):
    def __init__(self, api, factor):
        self.api = api
        self.dm = api.Application.InternalObject.AppletList.Applet("AGApplet").App
        self.gb = self.dm.BatchMgr
        self.fm = self.dm.FeatureMgr
        self.gui = self.dm.GUIModeler
        self.model = api.DataModel
        self.factor = factor

    def items(self, kind, spec):
        # ACT IDs identify entities in the response. The selection manager requires SeqNum.
        seen = set()
        index = 0
        bodies = [b for b in self.model.GeoData.Bodies if not b.Suppressed]
        for num, body in enumerate(bodies, 1):
            if spec.get("body") and spec["body"] != num:
                continue
            entities = (
                [body]
                if kind == "body"
                else getattr(body, kind.title() + "s" if kind != "vertex" else "Vertices")
            )
            for entity in entities:
                ident = int(entity.Id)
                if ident in seen:
                    continue
                seen.add(ident)
                index += 1
                if spec.get("ids") and ident not in spec["ids"]:
                    continue
                if spec.get("indices") and index not in spec["indices"]:
                    continue
                # ACT gives vertex XYZ in session units, centroids in metres.
                center = (
                    [v * self.factor for v in (entity.X, entity.Y, entity.Z)]
                    if kind == "vertex"
                    else [v * 1000 for v in entity.Centroid]
                )
                tol = spec.get("tolerance", 0.0001)
                if spec.get("center") and any(abs(a - b) > tol for a, b in zip(center, spec["center"])):
                    continue
                if spec.get("within"):
                    low, high = spec["within"]
                    if any(v < a - tol or v > b + tol for v, a, b in zip(center, low, high)):
                        continue
                row = {"id": ident, "index": index, "body": num, "body_id": int(body.Id), "center_mm": center}
                if kind == "face":
                    row["type"] = str(entity.SurfaceType)
                    if row["type"] == "GeoSurfacePlane":
                        row["normal"] = list(entity.NormalAtParam(0.0, 0.0))
                if spec.get("normal"):
                    n = spec["normal"]
                    norm = sum(v * v for v in n) ** 0.5
                    if "normal" not in row or any(abs(a - b / norm) > 1e-6 for a, b in zip(row["normal"], n)):
                        continue
                yield entity, row

    def query(self, kind, spec, offset, limit):
        result = []
        total = 0
        for ent, row in self.items(kind, spec):
            total += 1
            if total <= offset or len(result) >= limit:
                continue
            if kind != "vertex":
                row["bounds_mm"] = [v * 1000 for v in ent.GetBoundingBox()]
            if kind in ("edge", "face"):
                row["vertices"] = [int(v.Id) for v in ent.Vertices]
            if kind == "edge":
                row.update(
                    type=str(ent.CurveType),
                    length_mm=ent.Length * self.factor,
                    faces=[int(f.Id) for f in ent.Faces],
                )
            elif kind == "face":
                row.update(area_mm2=ent.Area * self.factor**2, edges=[int(e.Id) for e in ent.Edges])
            elif kind == "body":
                row.update(name=ent.Name, type=str(ent.BodyType), volume_mm3=ent.Volume * self.factor**3)
            else:
                row["edges"] = [int(e.Id) for e in ent.Edges]
            result.append(row)
        return {"entity": kind, "entities": result, "total": total, "offset": offset}

    def resolve(self, kind, spec):
        items = list(self.items(kind, spec))
        for key, field in (("ids", "id"), ("indices", "index")):
            if spec.get(key) and set(spec[key]) != set(row[field] for item, row in items):
                raise ValueError("Incomplete or stale " + kind + " selection")
        if not items or (spec.get("expected") and len(items) != spec["expected"]):
            raise ValueError("Unexpected selection count for %s: %d" % (kind, len(items)))
        return [entity for entity, row in items]

    def pick(self, entities):
        sel = self.api.SelectionManager
        info = sel.CreateSelectionInfo(sel.CurrentSelection.SelectionType)
        seq = [int(e.SeqNum) for e in entities]
        info.Ids = seq
        sel.NewSelection(info)
        if set(sel.CurrentSelection.Ids) != set(seq):
            raise ValueError("DesignModeler did not select the requested geometry")
        return [int(e.Id) for e in entities]

    def finish(self):
        engine = self.api.Application.ScriptByName("jscript")
        engine.ExecuteCommand(
            'var dmHost=WB.AppletList.Applet("AGApplet").App.Script;'
            'dmHost.agSelectionMode(true);dmHost.agTreeRefresh(true);returnFromScript("ok");'
        )

    def apply(self, step):
        import math

        spec = step["native"]
        kind = spec["kind"]
        gui, gb = self.gui, self.gb
        unit = float(self.factor)

        def choose(what, key):
            return self.pick(self.resolve(what, spec[key]))

        self.api.SelectionManager.ClearSelection()
        if kind == "import_cad":
            f = gb.Import(spec["path"])
            f.Operation = 11
        elif kind in ("fillet", "chamfer"):
            chosen = choose("edge", "edges")
            if kind == "fillet":
                f = gui.CreateBlend()
                f.FixedRadius = spec["radius"] / unit
            else:
                f = gui.CreateChamfer()
                f.type = 0
                f.Left = spec["distance"] / unit
                f.Right = spec.get("second_distance", spec["distance"]) / unit
            if f.NumEdges != len(chosen):
                raise ValueError("Invalid edge selection for this operation")
        elif kind == "boolean":
            targets = self.resolve("body", spec["targets"])
            tools = self.resolve("body", spec["tools"])
            if set(b.Id for b in tools).intersection(b.Id for b in targets):
                raise ValueError("Targets and tools must be disjoint selections")
            mode = spec["mode"]
            self.pick(tools if mode == "subtract" else targets + tools)
            f = gui.CreateBoolean()
            f.Operation = {"unite": 0, "intersect": 1, "subtract": 2}[mode]
            if mode == "subtract":
                f.Preserve = int(spec["preserve_tools"])
                self.pick(targets)
                f.ProcessSelection(1)
                if f.NumTargets != len(targets) or f.numBodies != len(tools):
                    raise ValueError("Invalid Boolean selection")
            elif f.numBodies != len(tools) + len(targets):
                raise ValueError("Invalid Boolean body set")
        elif kind == "shell":
            opened = "remove_faces" in spec
            selected = (
                self.resolve("face", spec["remove_faces"]) if opened else self.resolve("body", spec["bodies"])
            )
            self.pick(selected)
            f = gui.CreateShell()
            f.SelectionType = 0 if opened else 2
            self.pick(selected)
            f.ProcessFaces()
            f.Direction = 0
            f.Thickness = spec["thickness"] / unit
        elif kind in ("linear_pattern", "circular_pattern"):
            count = len(choose("body", "bodies"))
            f = gui.CreatePattern()
            if kind == "linear_pattern":
                f.type = 0
                vector = spec["displacement"]
                length = math.sqrt(sum(x * x for x in vector))
                f.PutDirection(*[x / length for x in vector])
                f.offset = length / unit
            else:
                if self.dm.Modeler.Units.AngleUnit() != "Degree":
                    raise ValueError("Set the angular unit to degrees")
                f.type = 1
                axis = spec["axis"]
                line = (
                    gb.GetYZPlane().GetYAxis()
                    if axis == "Z"
                    else (gb.GetXYPlane().GetXAxis() if axis == "X" else gb.GetXYPlane().GetYAxis())
                )
                f.PutAxis(line)
                f.Angle = spec["angle"]
            f.NumCopies = spec["copies"]
            if f.NumGeometry != count:
                raise ValueError("Pattern did not accept all input bodies")
        elif kind == "mirror":
            choose("body", "bodies")
            f = gui.CreateBodyOp(0)
            f.KeepBodies = int(spec["keep_original"])
            f.PutMirrorPlane({"XY": gb.GetXYPlane, "YZ": gb.GetYZPlane, "XZ": gb.GetZXPlane}[spec["plane"]]())
        elif kind == "named_selection":
            ids = choose(spec["entity"], "selection")
            f = gui.CreateSelectionSet()
            f.ExportNamedSelection = 1
            if f.NumGeometry != len(ids):
                raise ValueError("Named Selection rejected one or more entities")
        elif kind == "share_topology":
            if len(choose("body", "bodies")) < 2:
                raise ValueError("Shared topology requires two or more bodies")
            group = gb.FormNewPartFromSelectedBodies()
            group.SharedTopology = 0
            gb.Regen()
            f = gui.CreateFinalize()
        elif kind == "fluid_volume":
            choose("face", "faces")
            f = gui.CreateCap()
            f.ExtractionType = 0
            f.PreserveSolidBodies = int(spec["preserve_solids"])
        else:
            raise ValueError("Unsupported operation")
        f.Name = step["name"]
        gb.Regen()
        self.finish()
        if f.State not in (2, 8) or not f.IsGenerated():
            error = self.dm.Modeler.GetDisplayFeatureErrors(1, f.Name) or ""
            raise RuntimeError(
                "Native feature failed: %s (state %s) %s" % (kind, f.State, error.split("\n")[0])
            )
        if f.Name != step["name"]:
            raise RuntimeError("DesignModeler changed the requested feature name")
        return int(f.State)

    def sketches(self):
        seen = set()
        for index in range(self.fm.FeatureCount):
            parent = self.fm.feature(index)
            if not hasattr(parent, "NumChildren"):
                continue
            for j in range(parent.NumChildren):
                try:
                    sk = parent.Child(j)
                    if int(sk.FeatureType()) != 2002:
                        continue
                    ident = int(sk.SeqNumber)
                    if ident in seen:
                        continue
                    seen.add(ident)
                except (AttributeError, EnvironmentError, TypeError):
                    continue
                yield ident, sk

    def needs_sketch_reload(self, edit):
        # In 2024 R2 FileSaveAs on a reopened model can clear the solver state
        # of line endpoints while the lines themselves are still constrained.
        sk = dict(self.sketches()).get(edit["sketch_id"])
        if sk is None:
            return False
        for i in edit["edges"]:
            if i <= int(sk.Edges.Count):
                edge = sk.Edges.Item(i)
                if (
                    edge.GetEdgeType() == 2
                    and edge.ConstraintStatus
                    and not edge.Base.ConstraintStatus
                    and not edge.End.ConstraintStatus
                ):
                    return True
        return False

    def describe_sketches(self):
        rows = []
        for ident, sk in self.sketches():
            dims = []
            for i in range(1, int(sk.Dimensions.Count) + 1):
                dim = sk.Dimensions.Item(i)
                is_angle = dim.type == "Angle"
                dims.append(
                    {
                        "name": dim.Name,
                        "value": dim.DimValue * (1 if is_angle else self.factor),
                        "unit": "deg" if is_angle else "mm",
                        "reference": bool(dim.DimRefFlag),
                    }
                )
            edges = []
            for i in range(1, int(sk.Edges.Count) + 1):
                e = sk.Edges.Item(i)
                item = {
                    "index": i,
                    "type": e.EdgeType,
                    "name": e.Name,
                    "constraints": int(e.TotalConstraintCount),
                }
                if e.GetEdgeType() == 2:
                    item.update(
                        start_mm=[e.BaseX * self.factor, e.BaseY * self.factor],
                        end_mm=[e.EndX * self.factor, e.EndY * self.factor],
                    )
                elif e.GetEdgeType() == 3:
                    item.update(
                        center_mm=[e.CenterX * self.factor, e.CenterY * self.factor],
                        radius_mm=e.Radius * self.factor,
                    )
                edges.append(item)
            rows.append(
                {
                    "sketch_id": ident,
                    "name": sk.Name,
                    "plane": sk.GetBasePlane().Name,
                    "dimensions": dims,
                    "edges": edges,
                }
            )
        return rows

    def edit_sketch(self, spec):
        sketches = dict(self.sketches())
        if spec["sketch_id"] not in sketches:
            raise ValueError("Unknown sketch")
        sk = sketches[spec["sketch_id"]]
        pl = sk.GetBasePlane()
        if any(i > int(sk.Edges.Count) for i in spec["edges"]):
            raise ValueError("Invalid sketch edge index")
        edges = [sk.Edges.Item(i) for i in spec["edges"]]
        self.gb.SetActivePlane(pl)
        pl.SetActiveSketch(sk)
        op = spec["action"]
        dim = None
        unit = float(self.factor)
        xy = [v / unit for v in spec["location"]]
        args = []
        for edge, point in zip(edges, spec["points"]):
            chosen = edge
            if edge.GetEdgeType() == 2 and op in (
                "coincident",
                "distance_dim",
                "vertical_dim",
                "horizontal_dim",
            ):
                for x, y, candidate in (
                    (edge.BaseX, edge.BaseY, edge.Base),
                    (edge.EndX, edge.EndY, edge.End),
                ):
                    if abs(x * unit - point[0]) < 1e-6 and abs(y * unit - point[1]) < 1e-6:
                        chosen = candidate
                        break
            args.extend([chosen, point[0] / unit, point[1] / unit])
        if op == "set":
            for i in range(1, int(sk.Dimensions.Count) + 1):
                candidate = sk.Dimensions.Item(i)
                if candidate.Name == spec["dimension"]:
                    dim = candidate
                    break
            if dim is None or dim.DimRefFlag:
                raise ValueError("No driving dimension with this name on the sketch")
        elif op in ("radius", "diameter"):
            method = pl.RadiusDim if op == "radius" else pl.DiameterDim
            dim = method(edges[0], xy[0], xy[1], 0)
        elif op.endswith("_dim"):
            method = {
                "horizontal_dim": pl.HorizontalDim,
                "vertical_dim": pl.VerticalDim,
                "distance_dim": pl.DistanceDim,
            }[op]
            dim = method(*(args + xy))
        else:
            before = int(edges[0].TotalConstraintCount)
            if op in ("coincident", "tangent", "perpendicular"):
                {
                    "coincident": pl.CoincidentCon,
                    "tangent": pl.TangentCon,
                    "perpendicular": pl.PerpendicularCon,
                }[op](*args)
            elif op == "fixed":
                pl.FixedCon(edges[0], 0)
            else:
                method = {
                    "horizontal": pl.HorizontalCon,
                    "vertical": pl.VerticalCon,
                    "parallel": pl.ParallelCon,
                    "equal_length": pl.EqualLengthCon,
                    "equal_radius": pl.EqualRadiusCon,
                    "concentric": pl.ConcentricCon,
                }[op]
                method(*edges)
            pl.EvalDimCons()
            if int(edges[0].TotalConstraintCount) <= before:
                raise ValueError("Constraint not added. Check existing constraints and geometry.")
        if dim is not None and spec.get("value") is not None:
            if dim.type == "Angle":
                if self.dm.Modeler.Units.AngleUnit() != "Degree":
                    raise ValueError("Use degrees for angular dimensions")
                unit = 1.0
            dim.DimValue = spec["value"] / unit
        pl.EvalDimCons()
        self.gb.Regen()
        self.finish()
        if (
            dim is not None
            and spec.get("value") is not None
            and abs(dim.DimValue * unit - spec["value"]) > 1e-7
        ):
            raise RuntimeError("The sketch solver did not accept the dimension")
        return {
            "action": op,
            "sketch_id": spec["sketch_id"],
            "dimension": dim.Name if dim is not None else None,
        }
