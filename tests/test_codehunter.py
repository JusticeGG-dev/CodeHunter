import csv
import io
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from codehunter.scan import candidate_text, scan, settings
from tests.job_wait import wait_for_job

MEDIA = Path(__file__).parent / "media"
VIDEO = MEDIA / "flashes-1080p.mp4"
PROJECT = MEDIA.parents[1]


class TestScan(unittest.TestCase):
    def test_unknown_format_and_all_text(self):
        line = "Código R7MP-34XD REF2026 SO-AL Leído"
        self.assertEqual(list(candidate_text(line, "unknown", None)),
                         ["R7MP-34XD", "REF2026", "SO-AL"])
        self.assertEqual(list(candidate_text(line, "text", None)), [line])
        with self.assertRaises(ValueError):
            settings({"kind": "pattern", "pattern": "["})

    def test_vfr_nonzero_pts_matches_ffprobe(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            video = directory / "vfr.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-i", str(VIDEO), "-t", "1.1",
                "-vf", "select=not(eq(mod(n\\,7)\\,3))", "-fps_mode", "vfr",
                "-output_ts_offset", "1.25", "-c:v", "libx264", "-preset", "ultrafast", str(video),
            ], check=True, capture_output=True)
            details = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_frames",
                "-show_entries", "frame=pts,pts_time", "-of", "json", str(video),
            ]))["frames"]
            stamps = [float(item["pts_time"]) for item in details]
            self.assertGreater(stamps[0], 1)
            self.assertGreater(len({round(b - a, 2) for a, b in zip(stamps, stamps[1:])}), 1)
            result = scan(video, directory / "output",
                          settings({"kind": "pattern", "pattern": "K7DX-83QP|VX4P-67HT"}))
            self.assertEqual(result["decoded"], len(details))
            self.assertEqual([row["text"] for row in result["detections"]], ["K7DX-83QP", "VX4P-67HT"])
            for row in result["detections"]:
                expected = details[row["frame"]]
                self.assertEqual(row["pts"], expected["pts"])
                self.assertEqual(row["timestamp_ms"], round((float(expected["pts_time"]) - stamps[0]) * 1000))


class TestWeb(unittest.TestCase):
    def test_import_authorized_https_local_file_and_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            key, cert = directory / "key.pem", directory / "cert.pem"
            subprocess.run([
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                "-keyout", str(key), "-out", str(cert),
            ], check=True, capture_output=True)
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            handler = partial(SimpleHTTPRequestHandler, directory=MEDIA)
            with ThreadingHTTPServer(("127.0.0.1", 0), handler) as origin:
                origin.socket = tls.wrap_socket(origin.socket, server_side=True)
                remote = threading.Thread(target=origin.serve_forever, daemon=True)
                remote.start()
                try:
                    self.exercise(directory, cert, f"https://localhost:{origin.server_port}/{VIDEO.name}")
                finally:
                    origin.shutdown()

    def exercise(self, directory, cert, source_url):
        command = [sys.executable, "-m", "codehunter.web", "--port", "0", "--data", str(directory / "data")]
        with subprocess.Popen(command, cwd=PROJECT, env={**os.environ, "SSL_CERT_FILE": str(cert)},
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as app:
            try:
                base = app.stdout.readline().strip().split()[-1]

                def get(route, **headers):
                    with urlopen(Request(base + route, headers=headers), timeout=15) as response:
                        return response.status, response.read()

                token = json.loads(get("/session")[1])["token"]

                def post(route, body, authorized=True):
                    headers = {"X-CodeHunter-Token": token} if authorized else {}
                    with urlopen(Request(base + route, data=body, headers=headers), timeout=15) as response:
                        return json.load(response)

                def wait_done(route):
                    timeout = int(os.environ.get("CODEHUNTER_TEST_WEB_TIMEOUT", "20"))
                    state, phases = wait_for_job(lambda: json.loads(get(route)[1]), timeout=timeout)
                    self.assertEqual(state["state"], "done", state)
                    result = json.loads(get(route + "/results")[1])
                    print(json.dumps({"analysis_seconds": result["metrics"]["seconds"], "phases": phases,
                                      "decoded": result["decoded"], "analyzed": result["analyzed"]}))
                    return result

                config = {"mode": "2", "kind": "pattern", "pattern": "K7DX-83QP"}
                with self.assertRaises(HTTPError) as denied:
                    post("/jobs/url", json.dumps({**config, "url": source_url}).encode())
                self.assertEqual(denied.exception.code, 400)
                denied.exception.close()
                with self.assertRaises(HTTPError) as forbidden:
                    post("/jobs/url", b"{}", authorized=False)
                self.assertEqual(forbidden.exception.code, 403)
                forbidden.exception.close()
                job = post("/jobs/url", json.dumps({**config, "url": source_url, "authorized": True}).encode())
                url_job = "/jobs/" + job["id"]
                self.assertEqual(len(wait_done(url_job)["detections"]), 1)

                with_audio = directory / "audio.mp4"
                subprocess.run([
                    "ffmpeg", "-v", "error", "-i", str(VIDEO), "-f", "lavfi",
                    "-i", "sine=frequency=440:duration=6.4", "-c:v", "copy",
                    "-c:a", "aac", str(with_audio),
                ], check=True, capture_output=True)
                job = post("/jobs/file?" + urlencode({**config, "name": VIDEO.name}), with_audio.read_bytes())
                route = "/jobs/" + job["id"]
                data = wait_done(route)
                row, = data["detections"]
                self.assertEqual((row["text"], row["timestamp_ms"], row["status"]), ("K7DX-83QP", 0, "pending"))
                self.assertTrue(get(route + "/frames/" + row["image"])[1].startswith(b"\x89PNG"))
                status, chunk = get(route + "/video", Range="bytes=0-31")
                self.assertEqual((status, chunk), (206, with_audio.read_bytes()[:32]))
                with self.assertRaises(HTTPError) as cross_origin:
                    get(route + "/video", Origin="https://other.invalid")
                self.assertEqual(cross_origin.exception.code, 403)
                cross_origin.exception.close()
                with self.assertRaises(HTTPError) as invalid_range:
                    get(route + "/video", Range="bytes=999999999-")
                self.assertEqual(invalid_range.exception.code, 416)
                invalid_range.exception.close()
                status, chunk = get(route + "/clip/1", Range="bytes=0-31")
                self.assertEqual((status, len(chunk), chunk[4:8]), (206, 32, b"ftyp"))
                clip = directory / "data" / job["id"] / "clip-0.mp4"
                codec = subprocess.check_output([
                    "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                    "stream=codec_name", "-of", "default=nw=1:nk=1", str(clip),
                ], text=True).strip()
                self.assertEqual(codec, "aac")
                post(route + "/review/1", b'{"status":"confirmed","corrected_text":"=revisado"}')
                exported = json.loads(get(route + "/export.json")[1])["detections"][0]
                self.assertEqual((exported["status"], exported["corrected_text"]), ("confirmed", "=revisado"))
                csv_text = get(route + "/export.csv")[1].decode("utf-8-sig")
                self.assertEqual(next(csv.DictReader(io.StringIO(csv_text)))["corrected_text"], "'=revisado")
            finally:
                app.terminate()
                app.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
