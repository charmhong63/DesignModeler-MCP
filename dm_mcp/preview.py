"""Validate DesignModeler's tessellation before emitting a millimetre STL and an offline viewer."""

import base64
import html
import math
import os
import struct
import subprocess
import tempfile
from pathlib import Path


def _cross(a, b):
    return (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _bounds(points):
    return [fn(p[k] for p in points) for fn in (min, max) for k in range(3)]


def normalize(raw: Path, bodies: list[dict]) -> tuple[bytes, list[float]]:
    points = []
    with raw.open(encoding="ascii", errors="replace") as stream:
        for line in stream:
            fields = line.split()
            if fields and fields[0] == "vertex" and len(fields) == 4:
                points.append(tuple(map(float, fields[1:])))
    if not points or len(points) % 3:
        raise ValueError("Expected DesignModeler ASCII STL triangles")

    # Some versions export inverted metre coordinates. Resolve sign and units
    # from signed volume and independently compare with the measured body bounds.
    pivot = points[0]
    determinants = []
    for i in range(0, len(points), 3):
        a, b, c = (_sub(p, pivot) for p in points[i:i+3])
        determinants.append(sum(x*y for x, y in zip(a, _cross(b, c))))
    volume = math.fsum(determinants) / 6
    expected = sum(b["volume_mm3"] for b in bodies)
    scale = min((1, 1000, -1, -1000), key=lambda s: abs(volume * s**3 - expected))
    if not math.isclose(volume * scale**3, expected, rel_tol=0.05):
        raise ValueError("STL volume differs from the measured geometry by more than 5%")
    points = [tuple(v * scale for v in p) for p in points]
    bounds = _bounds([end for b in bodies for end in (b["bounds_mm"][:3], b["bounds_mm"][3:])])
    spans = _sub(bounds[3:], bounds[:3])
    for i, (value, target) in enumerate(zip(_bounds(points), bounds)):
        if abs(value - target) > max(1e-5, spans[i % 3]*0.015, abs(target)*1e-5):
            raise ValueError("STL orientation or bounds do not match DesignModeler")

    data = bytearray(struct.pack("<80sI", b"DesignModeler MCP | millimetres", len(points)//3))
    for i in range(0, len(points), 3):
        a, b, c = points[i:i+3]
        n = _cross(_sub(b, a), _sub(c, a))
        length = math.hypot(*n) or 1
        data.extend(struct.pack("<12fH", *(v/length for v in n), *a, *b, *c, 0))
    return bytes(data), spans


def _html(mesh: bytes, spans, name, report):
    template = Path(__file__).parent / "templates/viewer.html"
    page = template.read_text(encoding="utf-8")
    return (page.replace("@@NAME@@", html.escape(name))
            .replace("@@SPANS@@", " × ".join(f"{x:.6g}" for x in spans))
            .replace("@@VOLUME@@", f'{report["volume_mm3"]:,.3f}')
            .replace("@@COUNT@@", str(int(report["body_count"])))
            .replace("@@MESH@@", base64.b64encode(mesh).decode("ascii")))


def write_preview(folder: Path, name: str, report: dict) -> dict:
    raw = folder / "dm_raw.stl"
    mesh, spans = normalize(raw, report["bodies"])
    page = _html(mesh, spans, name, report)
    stl = folder / "model_mm.stl"
    viewer = folder / "preview.html"
    stl.write_bytes(mesh)
    viewer.write_text(page, encoding="utf-8")
    raw.unlink()
    return {"stl_mm": stl, "preview": viewer}


def screenshot(folder: Path, report: dict, view: str) -> bytes:
    roots = [Path(os.environ.get(k, fallback)) for k, fallback in (
        ("ProgramFiles", "C:/Program Files"), ("ProgramFiles(x86)", "C:/Program Files (x86)"),
        ("LOCALAPPDATA", str(Path.home() / "AppData/Local")))]
    browsers = [root / app for app in ("Google/Chrome/Application/chrome.exe",
                                        "Microsoft/Edge/Application/msedge.exe") for root in roots]
    browser = next((p for p in browsers if p.is_file()), None)
    if not browser:
        raise RuntimeError("Chrome or Edge required for PNG. Open the saved preview.html in a WebGL browser.")
    mesh = (folder / "model_mm.stl").read_bytes()
    bounds = _bounds([end for b in report["bodies"] for end in (b["bounds_mm"][:3], b["bounds_mm"][3:])])
    spans = _sub(bounds[3:], bounds[:3])
    index = ("iso", "top", "front", "right").index(view)
    # Render only the built-in template, never scripts from the output directory.
    with tempfile.TemporaryDirectory(prefix="dm_view_", ignore_cleanup_errors=True) as tmp:
        source, png = Path(tmp) / "view.html", Path(tmp) / "view.png"
        source.write_text(_html(mesh, spans, report["name"], report), encoding="utf-8")
        cmd = [str(browser), "--headless", "--no-first-run", "--disable-background-networking",
               "--disable-extensions", "--disable-sync", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
               "--hide-scrollbars", "--window-size=1220,790", f"--user-data-dir={tmp}/profile",
               f"--screenshot={png}", source.as_uri() + "#" + str(index)]
        subprocess.run(cmd, timeout=25, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        return png.read_bytes()
