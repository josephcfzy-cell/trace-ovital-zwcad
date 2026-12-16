"""End-to-end checks using a generated CAD reference, without project images."""
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import ezdxf
from PIL import Image

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "trace.py"


class TraceTest(unittest.TestCase):
    def cli(self, *args, check=True):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args], cwd=self.root,
            capture_output=True, encoding="utf-8", check=check,
        )

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        Image.new("RGB", (480, 320), "gray").save(self.root / "map.png")
        doc = ezdxf.new("R2010", units=6)
        entity = doc.modelspace().add_image(
            doc.add_image_def("map.png", (480, 320)),
            (37858200.25, 3250200), (120, 96), rotation=32,
        )
        self.handle = entity.dxf.handle
        self.corners = [tuple(p)[:2] for p in entity.boundary_path_wcs()[:4]]
        doc.saveas(self.root / "base.dxf")
        self.original = (self.root / "base.dxf").read_bytes()
        self.cli("prepare", "base.dxf", self.handle, "map.png", "job",
                 "--grid", "--tile", "256", "--overlap", "32")

    def write_trace(self, features):
        data = {"handle": self.handle, "features": features}
        (self.root / "job/trace.json").write_text(json.dumps(data), encoding="utf-8")

    def test_wcs_layers_and_audit(self):
        self.write_trace([
            dict(id="P", kind="pond", points=[[0, 0], [480, 0], [480, 320], [0, 320]]),
            dict(id="R", kind="road", tile="x224_y0.png", points=[[0, 0], [256, 0]]),
            dict(id="H", kind="house", points=[[10, 10], [50, 10], [50, 40], [10, 40]],
                 review=True, note="檐口待核"),
        ])
        self.cli("build", "base.dxf", "out", "job")
        out = self.root / "out"
        doc = ezdxf.readfile(out / "trace_1to2000.dxf")
        pond, road, house = doc.modelspace()
        self.assertEqual(doc.units, 6)
        self.assertTrue(pond.closed and house.closed)
        self.assertFalse(road.closed)
        self.assertEqual(pond.dxf.layer, "SX_堰塘")
        self.assertEqual(road.dxf.layer, "DL_道路边线")
        self.assertEqual(house.dxf.layer, "QC_待核实")
        self.assertEqual(doc.layers.get(house.dxf.layer).dxf.plot, 0)
        self.assertEqual(len(pond), 4)
        for pt, corner in zip(pond.get_points("xy"), self.corners):
            self.assertLess(math.dist(pt, corner), 1e-7)
        self.assertLess(math.dist(road.get_points("xy")[-1], self.corners[1]), 1e-7)
        qa = json.loads((out / "QA.json").read_text(encoding="utf-8"))
        self.assertEqual(qa["review"], ["H"])
        self.assertLess(qa["roundtrip_max_px"], 1e-4)
        self.assertEqual((self.root / "base.dxf").read_bytes(), self.original)

    def test_reject_self_intersection(self):
        self.write_trace([dict(id="B", kind="pond", points=[[0, 0], [80, 80], [0, 80], [80, 0]])])
        result = self.cli("build", "base.dxf", "bad", "job", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("自交", result.stderr)
        self.assertFalse((self.root / "bad/trace_1to2000.dxf").exists())
