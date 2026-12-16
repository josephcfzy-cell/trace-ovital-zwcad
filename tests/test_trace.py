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

    def test_aci_and_global_width(self):
        styles = {"river": (5, 0), "stream": (5, 0), "canal": (5, 0), "pond": (5, 0),
                  "road": (4, .4), "street": (4, .4), "house": (6, 0)}
        features = []
        for i, kind in enumerate(styles):
            x = 15 + i * 50
            points = [[x, 20], [x+30, 20]]
            if kind in ("pond", "house"):
                points += [[x+30, 80], [x, 80]]
            features.append(dict(id=kind, kind=kind, points=points))
        self.write_trace(features)
        self.cli("build", "base.dxf", "out", "job")
        doc = ezdxf.readfile(self.root / "out/trace_1to2000.dxf")
        self.assertEqual(len(doc.modelspace()), len(styles))
        for (kind, (aci, width)), e in zip(styles.items(), doc.modelspace()):
            self.assertEqual(e.dxftype(), "LWPOLYLINE")
            self.assertEqual(doc.layers.get(e.dxf.layer).dxf.color, aci)
            self.assertEqual(e.dxf.const_width, width)
            self.assertEqual(e.closed, kind in ("pond", "house"))
            self.assertTrue(all(a == b == 0 for a, b in e.get_points("se")))

    def test_four_land_blocks_only(self):
        names = {"vegetable": "菜地", "forest": "林地", "paddy": "水田", "dry": "旱地"}
        features = []
        for i, name in enumerate(names):
            x, y = (i % 2)*240, (i // 2)*160
            features.append(dict(id=name, kind=name,
                                 points=[[x,y], [x+240,y], [x+240,y+160], [x,y+160]]))
        self.write_trace(features)
        self.cli("build", "base.dxf", "out", "job")
        doc = ezdxf.readfile(self.root / "out/trace_1to2000.dxf")
        qa = json.loads((self.root / "out/QA.json").read_text(encoding="utf-8"))
        self.assertEqual(qa["symbol_spacing_units"], 20)
        self.assertTrue(all(e.dxftype()=="INSERT" for e in doc.modelspace()))
        for kind, name in names.items():
            refs = [e for e in doc.modelspace() if e.dxf.layer=="ZB_"+name]
            self.assertGreaterEqual(len(refs), 2)
            style = doc.layers.get("ZB_"+name).dxf
            self.assertEqual((style.color, style.lineweight), (3, 0))
            self.assertTrue(all((e.dxf.color, e.dxf.lineweight) == (256, -1) for e in refs))
            self.assertTrue(all((e.dxf.color, e.dxf.lineweight) == (0, -2)
                                for e in doc.blocks.get("OV_ZB_"+name)))
            self.assertEqual(len(refs), qa["symbol_counts"][kind])
            self.assertTrue(all(e.dxf.name=="OV_ZB_"+name for e in refs))
            self.assertTrue(all(e.dxftype() in ("LINE","CIRCLE") for e in doc.blocks.get("OV_ZB_"+name)))
            x0, y0, _ = refs[0].dxf.insert
            for e in refs:
                x, y, _ = e.dxf.insert
                for delta in (x-x0, y-y0):
                    self.assertAlmostEqual(delta/20, round(delta/20), places=6)

    def test_symbol_exclusion_review_and_tiny_parcel(self):
        self.write_trace([
            dict(id="B",kind="forest",review=True,note="待核树种",
                 points=[[0,0],[480,0],[480,300],[0,300]],
                 exclude=[[[120,75],[360,75],[360,225],[120,225]]]),
            dict(id="T",kind="dry",points=[[20,310],[22,310],[22,312],[20,312]])])
        self.cli("build", "base.dxf", "out", "job")
        doc = ezdxf.readfile(self.root / "out/trace_1to2000.dxf")
        qa = json.loads((self.root / "out/QA.json").read_text(encoding="utf-8"))
        self.assertEqual(qa["review"], ["B"])
        self.assertEqual(qa["symbol_counts"]["T"], 0)
        self.assertEqual(qa["unresolved"][0]["item"]["id"], "T")
        self.assertGreater(len(doc.modelspace()), 0)
        angle = math.radians(32)
        for e in doc.modelspace():
            self.assertEqual(e.dxftype(), "INSERT")
            self.assertEqual(e.dxf.layer, "QC_待核实")
            self.assertEqual((e.dxf.color, e.dxf.lineweight), (3, 0))
            dx, dy, _ = e.dxf.insert - self.corners[0]
            x = (dx*math.cos(angle)+dy*math.sin(angle))/.25
            y = (dx*math.sin(angle)-dy*math.cos(angle))/.30
            self.assertTrue(0 < x < 480 and 0 < y < 300)
            self.assertFalse(120 <= x <= 360 and 75 <= y <= 225)

    def test_rotated_narrow_parcel(self):
        self.write_trace([dict(id="S",kind="vegetable",
                               points=[[20,40],[460,40],[460,70],[20,70]])])
        self.cli("build", "base.dxf", "out", "job")
        doc = ezdxf.readfile(self.root / "out/trace_1to2000.dxf")
        points = [e.dxf.insert for e in doc.modelspace()]
        self.assertEqual(len(points), 6)
        for a,b in zip(points, points[1:]):
            self.assertAlmostEqual(math.dist(a,b), 20, places=6)
        self.assertTrue(all(e.dxf.rotation == 0 for e in doc.modelspace()))

    def test_concave_arms_and_pond_exclusion(self):
        pond = [[230,60],[315,60],[315,145],[230,145]]
        self.write_trace([
            dict(id="A",kind="forest",points=[[0,0],[240,0],[240,23],[28,23],[28,180],[0,180]]),
            dict(id="B",kind="vegetable",points=[[195,45],[430,45],[430,250],[195,250]],
                 exclude=[pond]),
            dict(id="P",kind="pond",points=pond[::-1]),
        ])
        self.cli("build","base.dxf","out","job")
        qa=json.loads((self.root/"out/QA.json").read_text(encoding="utf-8"))
        self.assertFalse(qa["warnings"])
        self.assertGreaterEqual(qa["symbol_counts"]["A"], 5)
        self.assertGreater(qa["symbol_counts"]["B"], 0)
