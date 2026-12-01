"""Integration checks with real video and deterministic engine observations."""
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import av
from PIL import Image, features

from codehunter.core import HTTPSMedia, scan
from codehunter.decoding import decoded_video, display_image
from codehunter.results import Evidence
from tests.test_streaming import MEDIA, VIDEO, fixture_origin


class FixtureEngine:
    def analyze(self, image):
        return {"fixture-marker": (1.0, "fixture-marker")}


def hash_yuv420_planes(frame):
    digest = hashlib.sha256()
    for plane in frame.planes:
        view = memoryview(plane)
        # Skip row padding, which can differ between decoder builds.
        for offset in range(0, plane.height * plane.line_size, plane.line_size):
            digest.update(view[offset:offset + plane.width])
    return digest.hexdigest()


class TestPortableEvidence(unittest.TestCase):
    def test_pyav_pts_and_png_match_over_ranged_https(self):
        truth = json.loads((MEDIA / "truth.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            local_output = directory / "local"
            remote_output = directory / "remote"
            local = scan(VIDEO, local_output, {}, engine=FixtureEngine())

            with fixture_origin(directory, {"/range.mp4": VIDEO.read_bytes()}) as (origin, cert):
                with patch.dict(os.environ, SSL_CERT_FILE=str(cert)):
                    url = f"https://localhost:{origin.server_port}/range.mp4"
                    with HTTPSMedia(url, {}, lambda: None, streaming=True) as media:
                        remote = scan(media, remote_output, {}, engine=FixtureEngine())
                self.assertTrue(any(offset > 0 for _, offset in origin.ranges))

            self.assertEqual((local["decoded"], local["analyzed"], local["ocr_frames"]),
                             (truth["frames"],) * 3)
            self.assertEqual(local["detections"], remote["detections"])
            self.assertEqual((local["decoded"], local["analyzed"]), (remote["decoded"], remote["analyzed"]))
            marker, = local["detections"]
            self.assertEqual(marker["samples"], truth["frames"])
            self.assertEqual(marker["first_pts"], 0)
            self.assertEqual(marker["last_pts"] * Fraction(marker["last_time_base"]),
                             Fraction(truth["frames"] - 1, truth["fps"]))
            hashes = []
            for output in (local_output, remote_output):
                image, = (output / "frames").iterdir()
                self.assertEqual(image.name, marker["image"])
                hashes.append(hashlib.sha256(image.read_bytes()).hexdigest())
            self.assertEqual(hashes[0], hashes[1])
            with Image.open(local_output / "frames" / marker["image"]) as image:
                self.assertEqual(image.mode, "RGB")
                rgb_sha256 = hashlib.sha256(image.tobytes()).hexdigest()
            with decoded_video(VIDEO, lambda: None) as video:
                first = next(video.frames)
                self.assertEqual(first.format.name, "yuv420p")
                self.assertEqual(first.pts, marker["pts"])
                self.assertEqual(hashlib.sha256(display_image(first).tobytes()).hexdigest(), rgb_sha256)
                yuv_sha256 = hash_yuv420_planes(first)
            print(json.dumps({"platform": platform.platform(), "python": platform.python_version(),
                              "pyav": av.__version__, "ffmpeg_libraries": av.library_versions,
                              "pillow": Image.__version__, "pillow_zlib": features.version_codec("zlib"),
                              "frames": local["decoded"], "last_pts": marker["last_pts"],
                              "time_base": marker["last_time_base"], "png_sha256": hashes[0],
                              "yuv420p_sha256": yuv_sha256, "rgb_sha256": rgb_sha256,
                              "ranged_requests": len(origin.ranges)}))

    def test_evidence_directory_lock_survives_process_contention(self):
        command = [
            sys.executable, "-c",
            "from pathlib import Path\nfrom codehunter.results import Evidence\n"
            "import sys\nwith Evidence(Path(sys.argv[1])):\n    pass",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with Evidence(Path(tmp)):
                competing = subprocess.run([*command, tmp], capture_output=True, text=True, timeout=5)
                self.assertNotEqual(competing.returncode, 0)
                self.assertIn("Ya hay un análisis usando esta carpeta", competing.stderr)
            after_release = subprocess.run([*command, tmp], capture_output=True, text=True, timeout=5)
            self.assertEqual(after_release.returncode, 0, after_release.stderr)
