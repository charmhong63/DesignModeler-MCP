# Executed by the DesignModeler ACT add-in under IronPython 2.7.
# Keep request variables out of the user's ACT namespace.
def _dm_mcp_request(input_file):
    import hashlib
    import json
    import math
    import os
    import System
    import traceback

    with open(input_file) as stream:
        request = json.load(stream)
    folder = request["folder"]
    factor = request["mm_per_unit"]
    action = request["action"]
    response = {"status": "failed", "applied": []}
    recovery = []

    def execute():
        if System.Diagnostics.Process.GetCurrentProcess().Id != request["pid"]:
            raise RuntimeError("Unexpected DesignModeler process")
        wb = ExtAPI.Application.InternalObject
        app = wb.AppletList.Applet("AGApplet").App
        manager = app.FeatureMgr
        model = ExtAPI.DataModel
        engine = ExtAPI.Application.ScriptByName("jscript")
        native = _DMNative(ExtAPI, factor)

        def script(body):
            command = (
                '(function(){try{var host=WB.AppletList.Applet("AGApplet").App.Script;'
                "var a=host.ag;var g=a.gb;"
                + body
                + 'returnFromScript("ok");}catch(e){returnFromScript("Error: "+e.message);}})();'
            )
            status = engine.ExecuteCommand(command)
            if status != "ok":
                raise RuntimeError(unicode(status))

        def snapshot():
            if model.CurrentUnitFromQuantityName("Length") != request["unit"]:
                raise RuntimeError("Editor units changed. Reattach to read the current model.")
            features = []
            for i in range(manager.FeatureCount):
                raw = manager.feature(i)
                entry = {
                    "id": int(manager.FeatureID(raw)[1:]),
                    "name": raw.Name,
                    "type_code": int(raw.FeatureType()),
                    "state": int(raw.State),
                }
                if entry["type_code"] == 2003 and raw.Extent == 0:
                    entry["depth_mm"] = raw.Depth * factor
                if hasattr(raw, "NumChildren"):
                    entry["children"] = int(raw.NumChildren)
                features.append(entry)
            bodies = []
            for b in model.GeoData.Bodies:
                if not b.Suppressed:
                    # DesignModeler defers mass properties above MeasureSelectionLimit.
                    # Reading the centroid forces evaluation before Volume and Area.
                    center = [x * 1000 for x in b.Centroid]
                    volume, area = b.Volume, b.Area
                    if volume < 0 or area < 0:
                        raise RuntimeError("Mass properties pending. Inspect the model before retrying.")
                    bodies.append(
                        {
                            "id": int(b.Id),
                            "name": b.Name,
                            "type": str(b.BodyType),
                            "faces": b.Faces.Count,
                            "edges": b.Edges.Count,
                            "volume_mm3": volume * factor**3,
                            "area_mm2": area * factor**2,
                            "centroid_mm": center,
                            "bounds_mm": [x * 1000 for x in b.GetBoundingBox()],
                        }
                    )
            state = {
                "model": app.Modeler.ModelName,
                "model_directory": app.Modeler.ModelPath,
                "unit": request["unit"],
                "features": features,
                "sketches": native.describe_sketches(),
                "feature_count": len(features),
                "bodies": bodies,
                "body_count": len(bodies),
                "volume_mm3": sum(b["volume_mm3"] for b in bodies),
            }
            encoded = json.dumps(state, sort_keys=True, allow_nan=False).encode("ascii")
            state["revision"] = hashlib.sha256(encoded).hexdigest()[:20]
            return state

        def preserve_or_restore(path, restore=False):
            mo = app.Modeler
            name, directory, dirty = mo.ModelName, mo.ModelPath, mo.NeedsSaving
            try:
                if restore:
                    # FileOpen alone leaves stale ACT entity caches. Use the editor's full open sequence.
                    command = (
                        "if(!host.agFileOpen("
                        + json.dumps(path)
                        + ',false,false)){throw new Error("Open failed");}'
                    )
                    script(command)
                elif not mo.FileSaveAs(path, True) or not os.path.isfile(path) or os.path.getsize(path) == 0:
                    raise RuntimeError("Cannot checkpoint this geometry")
            finally:
                mo.ModelName = name
                mo.ModelPath = directory or ""
                mo.NeedsSaving = 1 if restore else dirty
            if restore:
                native.finish()
                script("host.agInteropStateChange(1);g.FitView();g.Redraw(a.c.RedrawAll);")

        def viewport():
            view = request["view"]
            orient = {
                "current": "",
                "iso": "g.SetIsoView();",
                "top": "g.SetTopView();",
                "front": "g.SetFrontView();",
                "right": "g.SetRightView();",
            }[view]
            if request["fit"] or orient:
                orient += "g.FitView();g.Redraw(a.c.RedrawAll);"
            path = json.dumps(os.path.join(folder, "viewport.png"))
            script(
                orient + "var w=g.MemStreamWidth,h=g.MemStreamHeight;"
                "try{g.MemStreamWidth=1100;g.MemStreamHeight=780;g.StreamMode=1;"
                "g.Redraw(a.c.RedrawAll);g.ImageCaptureControl.Write(0," + path + ");}"
                "finally{g.StreamMode=0;g.MemStreamWidth=w;g.MemStreamHeight=h;g.Redraw(a.c.RedrawAll);}"
            )

        def apply_file(path):
            response["may_have_changed"] = True
            script("host.agRunScript(" + json.dumps(path) + ");")
            state = snapshot()
            response.update(state)
            return state

        if action == "view":
            viewport()
            response["status"] = "captured"
            return
        state = snapshot()
        response.update(state)
        if action == "attach":
            response["status"] = "attached"
            return
        if action == "topology":
            response.clear()
            response.update(status="inspected", revision=state["revision"])
            response.update(
                native.query(request["entity"], request["selection"], request["offset"], request["limit"])
            )
            return
        if request["revision"] != state["revision"]:
            response.update(
                status="conflict", error="Model changed. Review the returned state before editing."
            )
            return
        if (
            wb.ReadOnlyMode
            or app.Modeler.Busy
            or not app.Modeler.READY
            or not app.GUIModeler.IsSelectState()
            or app.GUIModeler.SketchingFlag
        ):
            raise RuntimeError("Editor is read-only or busy. Finish editing and switch to Modeling.")
        script(
            'if(host.agFeatureCreation()){throw new Error("Finish the active feature before live edits");}'
        )

        if action == "select":
            selection = request["selection"]
            if selection:
                ids = native.pick(native.resolve(request["entity"], selection))
            else:
                ExtAPI.SelectionManager.ClearSelection()
                ids = []
            response.clear()
            response.update(
                status="selected", selected_ids=ids, entity=request["entity"], revision=state["revision"]
            )
            return
        if action == "export_mesh_source":
            if not bodies_are_valid(state):
                raise ValueError("Regenerate the geometry before meshing. Select a nonempty solid model.")
            path = os.path.join(folder, "input.x_t")
            app.Modeler.fileExport(path)
            if not os.path.isfile(path) or not os.path.getsize(path):
                raise RuntimeError("DesignModeler did not export a Parasolid snapshot")
            response.clear()
            response.update(status="exported", body_count=state["body_count"], revision=state["revision"])
            return
        recovery.extend([native.finish, snapshot])
        preserve_or_restore(request["checkpoint"])
        if action == "save":
            mode = request["mode"]
            root = app.Modeler.Interop.GetUserFolderPath()
            response.update(user_files=root, status="backed_up")
            if mode == "backup":
                return
            if mode == "project":
                files = os.path.dirname(os.path.normpath(root or ""))
                if not files.endswith("_files") or not os.path.isfile(files[:-6] + ".wbpj"):
                    raise ValueError("Use Save As in Workbench once before requesting a project save")
                if app.Modeler.Interop.SaveProject():
                    raise RuntimeError("Workbench is busy. Check the project before retrying.")
                response.update(status="save_requested", project=files[:-6] + ".wbpj")
                return
            if mode != "geometry" or not state["model_directory"]:
                raise ValueError("Geometry has no saved path. Use Save As once in Workbench.")
            path = os.path.join(state["model_directory"], state["model"] + ".agdb")
            if not os.path.isfile(path):
                raise ValueError("Cannot verify the original geometry path")
            script('if(!host.agMenuFileSave()){throw new Error("Geometry save failed");}')
            if not os.path.getsize(path) or app.Modeler.NeedsSaving:
                raise RuntimeError("Failed to confirm geometry save")
            response.update(status="saved", geometry=path)
            return
        if action == "undo":
            response["may_have_changed"] = True
            preserve_or_restore(request["restore"], True)
            response.update(snapshot())
            response.pop("may_have_changed", None)
            response["status"] = "restored"
            return
        if action == "sketch":
            response["may_have_changed"] = True
            if native.needs_sketch_reload(request["edit"]):
                # Reinitialise the solver from the exact pre-edit database, before
                # submitting any change. Do not replay a partially applied edit.
                if snapshot()["revision"] != state["revision"]:
                    raise RuntimeError("Geometry changed during checkpoint creation. Inspect the sketch.")
                preserve_or_restore(request["checkpoint"], True)
                response["sketch_reloaded"] = True
            response["applied"].append(native.edit_sketch(request["edit"]))
            response.update(snapshot())
            if any(f.get("state") == 6 for f in response["features"]):
                raise RuntimeError("Regeneration reported a feature error")
        elif action == "apply":
            for index, step in enumerate(request["steps"]):
                response["attempted"] = step["name"]
                if step["operation"] == "cut" and not state["volume_mm3"]:
                    raise ValueError("No existing solid to cut")
                if any(f["name"] == step["name"] for f in state["features"]):
                    raise ValueError("Duplicate feature name. Choose a different name.")
                previous = state["volume_mm3"]
                if "native" in step:
                    response["may_have_changed"] = True
                    native.apply(step)
                    state = snapshot()
                    response.update(state)
                else:
                    state = apply_file(os.path.join(folder, "step%d.js" % index))
                delta = state["volume_mm3"] - previous
                if not state["features"] or state["features"][-1]["name"] != step["name"]:
                    raise RuntimeError("The requested feature was not generated")
                if state["features"][-1].get("state") == 6:
                    raise RuntimeError("DesignModeler reported a feature error")
                if step["operation"] != "native" and (
                    delta >= 0 if step["operation"] == "cut" else delta <= 0
                ):
                    raise RuntimeError(
                        "Unexpected volume change. Check the new feature and its intersections."
                    )
                response["applied"].append({"name": step["name"], "delta_mm3": delta})
        elif action == "depth":
            feature_id, depth = request["feature_id"], request["depth_mm"]
            matching = [(i, f) for i, f in enumerate(state["features"]) if f["id"] == feature_id]
            if not matching or "depth_mm" not in matching[0][1]:
                raise ValueError("Select a feature with an editable fixed depth_mm from dm_live_attach")
            idx, original = matching[0]
            if depth <= 0 or math.isnan(depth) or math.isinf(depth):
                raise ValueError("Depth must be positive and finite")
            if abs(original["depth_mm"] - depth) < 1e-10:
                response["status"] = "unchanged"
                return
            path = os.path.join(folder, "depth.js")
            with open(path, "w") as stream:
                stream.write(
                    "var mcpFeature=ag.fm.feature(%d);\nmcpFeature.Depth=%.16g;\nagb.Regen();\n"
                    % (idx, depth / float(factor))
                )
            state = apply_file(path)
            if (
                idx >= len(state["features"])
                or state["features"][idx]["id"] != feature_id
                or abs(state["features"][idx].get("depth_mm", -1) - depth) > 1e-7
                or not manager.feature(idx).IsGenerated()
                or any(f.get("state") == 6 for f in state["features"])
            ):
                raise RuntimeError("Failed to verify the requested extrusion depth")
            response["applied"].append(
                {"id": feature_id, "old_depth_mm": original["depth_mm"], "depth_mm": depth}
            )
        else:
            raise ValueError("Unknown request")
        if request["fit"]:
            script("g.FitView();g.Redraw(a.c.RedrawAll);")
        response.pop("attempted", None)
        response.pop("may_have_changed", None)
        response["status"] = "applied"

    def bodies_are_valid(state):
        return (
            state["body_count"]
            and all(b["volume_mm3"] > 0 for b in state["bodies"])
            and all(f["state"] != 6 for f in state["features"])
        )

    def error_text():
        # IronPython can append many translated .NET stack frames after the COM error.
        # Keep the Python context and the beginning of the exception instead of the final frame.
        detail = traceback.format_exc().strip().splitlines()
        if len(detail) > 1 and detail[0].startswith("Traceback"):
            detail = detail[1:]
        return "\n".join(detail[:9])[:1200]

    def on_ui_thread():
        try:
            execute()
        except:
            response["error"] = error_text()
            response["status"] = "failed"
            if response.get("may_have_changed"):
                try:
                    recovery[0]()
                    response.update(recovery[1]())
                except:
                    pass
                response["status"] = "partial"
                response["warning"] = (
                    "Inspect the editor before retrying. Changes were not rolled back or saved."
                )

    try:
        ExtAPI.Application.InvokeUIThread(on_ui_thread)
    except:
        response["error"] = error_text()
    with open(os.path.join(folder, "response.json"), "w") as stream:
        stream.write(json.dumps(response, allow_nan=False))


_dm_mcp_request(__DM_MCP_INPUT__)
del _dm_mcp_request
del _DMNative
