import hashlib
import json
import os
import platform
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from urllib.request import urlopen

import av

from codehunter.core import scan, settings
from codehunter.web import Jobs
from tests.test_codehunter import VIDEO


def short_video(path):
    with av.open(str(VIDEO)) as source, av.open(str(path), "w") as target:
        source_stream = source.streams.video[0]
        video = target.add_stream("libx264", rate=source_stream.average_rate, options={"crf": "12"})
        video.width, video.height, video.pix_fmt = source_stream.width, source_stream.height, "yuv420p"
        for index, frame in enumerate(source.decode(source_stream)):
            if index == 8:
                break
            for packet in video.encode(frame):
                target.mux(packet)
        for packet in video.encode():
            target.mux(packet)


@contextmanager
def native_workspace(root):
    with (root / "workspace.log").open("w+", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, "-m", "codehunter.web", "--port", "0", "--data", str(root / "jobs")],
                                   stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
                                   env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        started = queue.Queue()
        reader = threading.Thread(target=lambda: started.put(process.stdout.readline()), daemon=True)
        reader.start()
        try:
            message = started.get(timeout=20).strip()
            if not message.startswith("CodeHunter · http://127.0.0.1:"):
                log.seek(0)
                raise RuntimeError(log.read())
            yield message.split()[-1]
        except Exception as error:
            log.seek(0)
            error.add_note(log.read()[-6000:])
            raise
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            reader.join(timeout=3)
            process.stdout.close()


class TestPortableWorkspace(unittest.TestCase):
    def test_existing_workspace_lock_blocks_second_writer_and_reopens(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            lock_path = directory / ".lock"
            lock_path.write_bytes(b"legacy")
            first = Jobs(directory)
            try:
                with self.assertRaisesRegex(ValueError, "Otra instancia"):
                    Jobs(directory)
            finally:
                first.shutdown()
            second = Jobs(directory)
            second.shutdown()
            self.assertEqual(lock_path.read_bytes(), b"legacy")

    @unittest.skipUnless(os.environ.get("CODEHUNTER_TEST_NATIVE_PADDLE") == "1", "requires the optional PaddleOCR models")
    def test_real_paddle_through_workspace_preserves_pts_and_png(self):
        from codehunter.sdk import Client

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            video = root / "eight-frames.mp4"
            short_video(video)
            options = {"kind": "pattern", "pattern": "K7DX-83QP|VX4P-67HT", "engines": "paddle"}
            reference = scan(video, root / "reference", settings(options))
            with native_workspace(root) as origin:
                with urlopen(origin, timeout=8) as home:
                    self.assertIn(b"CodeHunter", home.read())
                with urlopen(origin + "/ui.js", timeout=8) as script:
                    self.assertEqual(script.status, 200)
                client = Client(origin)
                job = client.upload(video, **options)
                observed = list(client.watch(job, interval=0.25, deadline_seconds=180))[-1]
                self.assertEqual(observed["state"], "done", observed)
                result = client.get_results(job)
                self.assertEqual((result["decoded"], result["analyzed"]), (8, 8))
                self.assertEqual([row["text"] for row in result["detections"]], ["K7DX-83QP", "VX4P-67HT"])
                hashes = {}
                for actual, expected in zip(result["detections"], reference["detections"], strict=True):
                    for field in ("text", "pts", "time_base", "timestamp_ms", "image"):
                        self.assertEqual(actual[field], expected[field], field)
                    png = client.get_evidence(job, actual["image"])
                    self.assertEqual(png, (root / "reference" / "frames" / actual["image"]).read_bytes())
                    hashes[actual["image"]] = hashlib.sha256(png).hexdigest()
            print(json.dumps({"platform": platform.platform(), "engine": "paddle", "frames": 8,
                              "detections": len(result["detections"]), "png_sha256": hashes}))
