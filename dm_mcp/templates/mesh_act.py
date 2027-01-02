# Executed inside Ansys Meshing. The journal supplies folder and options as data.
import json
import os
import traceback


def generate():
    model = ExtAPI.DataModel.Project.Model
    mesh = model.Mesh
    mesh.PhysicsPreference = type(mesh.PhysicsPreference).CFD
    mesh.SolverPreference = type(mesh.SolverPreference).Fluent
    mesh.ElementSize = Quantity("%.15g [mm]" % options["element_size_mm"])
    ports = {}
    if options["inlet"] is not None:
        bodies = [b for a in ExtAPI.DataModel.GeoData.Assemblies for part in a.Parts for b in part.Bodies]
        if len(bodies) != 1:
            raise ValueError("Port selection needs one body")
        faces = list(bodies[0].Faces)
        centers = dict((f.Id, [x * 1000 for x in f.Centroid]) for f in faces)
        for name in ("inlet", "outlet"):
            where = options[name]
            if isinstance(where, basestring):
                axis = "xyz".index(where[-1])
                extreme = min if where.startswith("min") else max
                limit = extreme(v[axis] for v in centers.values())
                ids = [i for i, v in centers.items() if abs(v[axis] - limit) < 0.0001]
            else:
                ids = [i for i, v in centers.items() if all(abs(a - b) < 0.0001 for a, b in zip(v, where))]
            if len(ids) != 1 or (ports and ids[0] == ports["inlet"]["face_id"]):
                raise ValueError(
                    "Ambiguous, missing or overlapping " + name + ". Specify a unique face centroid in mm."
                )
            selection = ExtAPI.SelectionManager.CreateSelectionInfo(SelectionTypeEnum.GeometryEntities)
            selection.Ids = ids
            group = model.AddNamedSelection()
            group.Location = selection
            group.Name = name
            if group.Name != name:
                raise ValueError("Failed to name " + name)
            ports[name] = {"face_id": ids[0], "center_mm": centers[ids[0]]}
    mesh.GenerateMesh()
    data = ExtAPI.DataModel.MeshDataByName("Global")
    return {"nodes": int(data.NodeCount), "elements": int(data.ElementCount), "ports": ports}


try:
    result = generate()
except:
    result = {"error": traceback.format_exc()}
with open(os.path.join(folder, "mesh.json"), "w") as output:
    output.write(json.dumps(result))
