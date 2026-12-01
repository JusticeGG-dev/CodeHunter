"""Verify portable scan metrics and writer locks with native processes."""
import json
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from PIL import Image

from codehunter.core import scan
from codehunter.decoding import decoded_video, display_image
from codehunter.results import Evidence


MEDIA = Path(__file__).parent / "media"


class MarkerEngine:
    def analyze(self, image):
        return {"fixture-marker": (1.0, "fixture-marker")}


class TestPortableCore(unittest.TestCase):
    def test_native_counter_tracks_resident_allocation(self):
        program = """
import json
from codehunter.process_metrics import peak_rss_bytes

before = peak_rss_bytes()
memory = bytearray(64 * 1024**2)
for offset in range(0, len(memory), 4096):
    memory[offset] = 1
print(json.dumps([before, peak_rss_bytes()]))
"""
        # A Linux child's peak can include the process image it held before exec.
        # Spawn the probe from a lightweight interpreter, after any prior scan in this suite.
        launcher = "import subprocess, sys; subprocess.run([sys.executable, '-c', sys.argv[1]], check=True)"
        output = subprocess.check_output([sys.executable, "-c", launcher, program], text=True, timeout=30)
        before, after = json.loads(output)
        self.assertIsInstance(before, int)
        self.assertIsInstance(after, int)
        self.assertGreater(before, 0)
        self.assertGreaterEqual(after - before, 32 * 1024**2, f"peak before={before} bytes, after={after} bytes")
        self.assertLess(after, 1024**3)

    def test_core_preserves_full_frame_time_and_evidence(self):
        source = MEDIA / "flashes-1080p.mp4"
        truth = json.loads((MEDIA / "truth.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            result = scan(source, output, {}, engine=MarkerEngine())
            self.assertEqual((result["decoded"], result["analyzed"], result["ocr_frames"]), (truth["frames"],) * 3)
            marker, = result["detections"]
            self.assertEqual(marker["samples"], truth["frames"])
            self.assertEqual(marker["first_pts"], 0)
            self.assertEqual(marker["last_pts"] * Fraction(marker["last_time_base"]),
                             Fraction(truth["frames"] - 1, truth["fps"]))
            png, = (output / "frames").iterdir()
            self.assertEqual(png.name, marker["image"])
            with decoded_video(source, lambda: None) as video, Image.open(png) as evidence:
                first = next(video.frames)
                self.assertEqual(first.pts, marker["pts"])
                self.assertEqual(evidence.tobytes(), display_image(first).tobytes())
            self.assertGreater(result["metrics"]["process_peak_rss_bytes"], 0)

    def test_writer_lock_recovers_after_owner_termination(self):
        owner_program = """
from pathlib import Path
import sys
import time
from codehunter.results import Evidence

with Evidence(Path(sys.argv[1])):
    print("locked", flush=True)
    time.sleep(60)
"""
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            with subprocess.Popen([sys.executable, "-c", owner_program, tmp],
                                  stdout=subprocess.PIPE, text=True) as child:
                try:
                    self.assertEqual(child.stdout.readline().strip(), "locked")
                    with self.assertRaisesRegex(ValueError, "Ya hay un análisis usando"):
                        with Evidence(output):
                            self.fail("A second writer acquired the evidence lock")
                finally:
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=15)
            with Evidence(output):
                self.assertEqual(list((output / "frames").iterdir()), [])
