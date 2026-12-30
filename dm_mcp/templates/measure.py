# Executed in DesignModeler's embedded IronPython after one feature is regenerated.
import json
import traceback


def read_geometry():
    dm = ExtAPI.DataModel
    features = [f.Name for f in dm.FeatureManager]
    if dm.CurrentUnitFromQuantityName("Length") != "mm":
        raise ValueError("Could not set DesignModeler length unit to mm")
    bodies = []
    for b in dm.GeoData.Bodies:
        if b.Suppressed:
            continue
        # Evaluate deferred mass properties before reading volume and area.
        center = [x * 1000 for x in b.Centroid]
        volume, area = b.Volume, b.Area
        if volume < 0 or area < 0:
            raise RuntimeError("DesignModeler returned unmeasured mass properties")
        # ACT reports the coordinates in SI but area and volume in session units.
        bodies.append({
            "id": b.Id, "name": b.Name, "type": str(b.BodyType),
            "faces": b.Faces.Count, "edges": b.Edges.Count,
            "volume_mm3": volume, "area_mm2": area,
            "centroid_mm": center,
            "bounds_mm": [x * 1000 for x in b.GetBoundingBox()]
        })
    return {"tree": features, "bodies": bodies}


try:
    measurement = json.dumps(read_geometry(), allow_nan=False)
except:
    measurement = json.dumps({"error": traceback.format_exc()})
with open(measurement_path, "w") as destination:
    destination.write(measurement)
