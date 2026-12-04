"""End-to-end checks with real HTTPS, yt-dlp, FFmpeg and Apple Vision."""
import hashlib
import json
import os
import re
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from tests.job_wait import wait_for_job
from tests.test_codehunter import MEDIA, PROJECT, VIDEO

PATTERN = r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b"
CONFIG = {"mode": "all", "kind": "pattern", "pattern": PATTERN}


class FixtureOrigin(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/page":
            self.body(b'<!doctype html><title>CodeHunter test</title><video src="/range.mp4" controls></video>',
                      "text/html")
            return
        if self.path == "/not-found":
            self.send_error(404)
            return
        if self.path == "/resolve-slow":
            self.server.blocked.set()
            self.server.release.wait(15)
            self.body(b"<!doctype html>", "text/html")
            return
        payload = self.server.media[self.path]
        if self.path == "/wrong-media-type.mp4":
            self.body(payload, "text/html; charset=utf-8")
            return
        if self.path == "/stall.mp4":
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.server.blocked.set()
            self.server.release.wait(15)
            return
        if self.path == "/cut.mp4":
            self.body(payload[:len(payload) // 2], "video/mp4", declared=len(payload))
            return
        if self.path == "/linear.mp4":
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            break_at = len(payload) * 3 // 4
            self.wfile.write(payload[:break_at])
            self.server.blocked.set()
            if self.server.release.wait(10):
                self.wfile.write(payload[break_at:])
            return
        value = self.headers.get("Range")
        if value:
            start = int(re.fullmatch(r"bytes=(\d+)-", value)[1])
            end = min(start + 65536, len(payload))
            self.server.ranges.append((self.path, start))
            self.body(payload[start:end], "video/mp4", byte_range=f"bytes {start}-{end-1}/{len(payload)}")
        else:
            self.body(payload, "video/mp4")

    def body(self, payload, media_type, *, declared=None, byte_range=None):
        try:
            self.send_response(206 if byte_range else 200)
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Length", str(len(payload) if declared is None else declared))
            self.send_header("ETag", '"fixture"')
            if byte_range:
                self.send_header("Content-Range", byte_range)
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            pass

    def log_message(self, *args):
        pass


@contextmanager
def fixture_origin(directory, media, handler=FixtureOrigin, *, tls_from=None):
    location = directory if tls_from is None else tls_from
    key, cert = location / "key.pem", location / "cert.pem"
    if tls_from is None:
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
            "-keyout", str(key), "-out", str(cert),
        ], check=True, capture_output=True)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as origin:
        origin.socket = tls.wrap_socket(origin.socket, server_side=True)
        origin.media, origin.ranges = media, []
        origin.blocked, origin.release = threading.Event(), threading.Event()
        thread = threading.Thread(target=origin.serve_forever, daemon=True)
        thread.start()
        try:
            yield origin, cert
        finally:
            origin.release.set()
            origin.shutdown()
            thread.join()


class App:
    def __init__(self, origin, cert, directory, parallel_jobs=1, server_args=()):
        self.origin = origin
        self.data = directory / "data"
        self.process = subprocess.Popen(
            [sys.executable, "-m", "codehunter.web", "--port", "0", "--data", str(self.data),
             "--parallel-jobs", str(parallel_jobs), *server_args],
            cwd=PROJECT, env={**os.environ, "SSL_CERT_FILE": str(cert)},
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )
        try:
            self.base = self.process.stdout.readline().strip().split()[-1]
            self.token = self.get("/session")["token"]
        except Exception:
            self.close()
            raise

    def close(self):
        try:
            self.process.send_signal(signal.SIGINT)
            self.process.communicate(timeout=20)
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.communicate()

    def request(self, route, data=None):
        headers = {"X-CodeHunter-Token": self.token} if data is not None else {}
        request = Request(self.base + route, data=data, headers=headers)
        with urlopen(request, timeout=8) as response:
            return json.load(response)

    def get(self, route):
        return self.request(route)

    def local(self, path, **options):
        query = urlencode({**CONFIG, **options, "name": path.name})
        return self.request("/jobs/file?" + query, path.read_bytes())["id"]

    def link(self, path, acquisition="stream", source_type="direct", **options):
        url = f"https://localhost:{self.origin.server_port}{path}"
        body = dict({**CONFIG, **options}, url=url, acquisition=acquisition,
                    source_type=source_type, authorized=True)
        return self.request("/jobs/url", json.dumps(body).encode())["id"]

    def cancel(self, job):
        return self.request(f"/jobs/{job}/cancel", b"{}")["state"]

    def wait(self, job, timeout=45):
        return wait_for_job(lambda: self.get(f"/jobs/{job}"), timeout=timeout)

    def result(self, job):
        return self.get(f"/jobs/{job}/results")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestStreaming(unittest.TestCase):
    @contextmanager
    def app(self, directory, media, parallel_jobs=1):
        with fixture_origin(directory, media) as (origin, cert):
            app = App(origin, cert, directory, parallel_jobs)
            try:
                yield app
            finally:
                origin.release.set()
                app.close()

    def measured(self, app, create, *, saved_source, timeout=None):
        started = time.perf_counter()
        job = create()
        if timeout is None:
            timeout = int(os.environ.get("CODEHUNTER_TEST_PARITY_TIMEOUT", "45"))
        state, phases = app.wait(job, timeout=timeout)
        self.assertEqual(state["state"], "done", state)
        result = app.result(job)
        files = app.data / job
        images = {p.name: sha(p) for p in (files / "frames").glob("*.png")}
        self.assertEqual(images.keys(), {row["image"] for row in result["detections"]})
        stored = {entry.name for entry in files.iterdir()}
        self.assertEqual(stored, {"job.json", "result.json", "frames"} | ({"source"} if saved_source else set()))
        metrics = dict(seconds=round(time.perf_counter() - started, 3),
                       evidence_bytes=sum(p.stat().st_size for p in (files / "frames").iterdir()),
                       retained_source_bytes=(files / "source").stat().st_size if saved_source else 0,
                       decoded=result["decoded"], analyzed=result["analyzed"], detections=len(result["detections"]))
        scan_metrics = result.pop("metrics")
        self.assertEqual(scan_metrics["evidence_bytes"], metrics["evidence_bytes"])
        self.assertEqual(scan_metrics["retained_source_bytes"], metrics["retained_source_bytes"])
        self.assertGreater(scan_metrics["frames_per_second"], 0)
        metrics.update(analysis_seconds=round(scan_metrics["seconds"], 3), phases=phases)
        return result, images, metrics, phases.keys(), job

    def test_remote_decode_errors_identify_acquisition_options(self):
        config = {"mode": "2", "pattern": "K7DX-83QP"}
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            sequential = directory / "metadata-at-end.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(VIDEO), "-c", "copy",
                            "-movflags", "-faststart", str(sequential)], check=True)
            payload = sequential.read_bytes()
            self.assertGreater(payload.index(b"moov"), payload.index(b"mdat"))
            video = VIDEO.read_bytes()
            files = {"/linear.mp4": payload, "/range.mp4": video, "/wrong-media-type.mp4": video}
            with self.app(directory, files) as app:
                app.origin.release.set()
                for acquisition, phase in (("download", "analyzing"), ("stream", "streaming")):
                    job = app.link("/page", acquisition=acquisition, **config)
                    failure, _ = app.wait(job)
                    self.assertEqual((failure["state"], failure["failure_phase"], failure["error_code"]),
                                     ("failed", phase, "remote_html_decode"))
                    self.assertIn("Página de vídeo", failure["error"])
                    self.assertFalse((app.data / job / "result.json").exists())

                job = app.link("/linear.mp4", **config)
                failure, _ = app.wait(job)
                self.assertEqual((failure["state"], failure["failure_phase"], failure["error_code"]),
                                 ("failed", "streaming", "remote_sequential_decode"))
                self.assertIn("Descarga completa", failure["error"])
                self.assertEqual({p.name for p in (app.data / job).iterdir()}, {"job.json"})

                for path, source_type in (("/page", "page"), ("/linear.mp4", "direct"),
                                          ("/wrong-media-type.mp4", "direct")):
                    job = app.link(path, acquisition="download", source_type=source_type, **config)
                    state, _ = app.wait(job)
                    self.assertEqual(state["state"], "done", state)
                    self.assertEqual([row["text"] for row in app.result(job)["detections"]], ["K7DX-83QP"])

    def test_full_frame_parity_with_yt_dlp_and_https_ranges(self):
        timeout = int(os.environ.get("CODEHUNTER_1080P_JOB_TIMEOUT", "45"))
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            encoded = VIDEO.read_bytes()
            with self.app(directory, {"/range.mp4": encoded}) as app:
                local, images, local_stats, _, _ = self.measured(
                    app, lambda: app.local(VIDEO), saved_source=True, timeout=timeout)
                stream, stream_images, stream_stats, visited, stream_job = self.measured(
                    app, lambda: app.link("/page", source_type="page"), saved_source=False, timeout=timeout)
                fetched, fetched_images, fetched_stats, _, fetched_job = self.measured(
                    app, lambda: app.link("/page", acquisition="download", source_type="page"), saved_source=True, timeout=timeout)
                self.assertEqual(local, stream)
                self.assertEqual(local, fetched)
                self.assertEqual(images, stream_images)
                self.assertEqual(images, fetched_images)
                self.assertEqual(sha(VIDEO), sha(app.data / fetched_job / "source"))
                self.assertTrue({"resolving", "streaming"} <= visited)
                self.assertTrue(any(start > 0 for _, start in app.origin.ranges))
                with self.assertRaises(HTTPError) as disabled:
                    app.get(f"/jobs/{stream_job}/clip/1")
                self.assertEqual(disabled.exception.code, 422)
                disabled.exception.close()
                with self.assertRaises(HTTPError) as absent_source:
                    app.get(f"/jobs/{stream_job}/video")
                self.assertEqual(absent_source.exception.code, 404)
                absent_source.exception.close()
                self.check_truth(local, "truth.json", 25)
                print(json.dumps(dict(video=VIDEO.name, local=local_stats, streaming=stream_stats,
                                      download=fetched_stats, range_requests=len(app.origin.ranges))))

    def test_difficult_codes_without_http_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            stress = MEDIA / "stress-720p.mp4"
            faststart = directory / stress.name
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(stress), "-c", "copy",
                            "-movflags", "+faststart", str(faststart)], check=True)
            with self.app(directory, {"/linear.mp4": faststart.read_bytes()}) as app:
                local, images, local_stats, _, _ = self.measured(app, lambda: app.local(faststart), saved_source=True)
                def start_stream():
                    job = app.link("/linear.mp4")
                    self.assertTrue(app.origin.blocked.wait(5))
                    route = f"/jobs/{job}"
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        state = app.get(route)
                        if state.get("analyzed", 0):
                            break
                        self.assertEqual(state["state"], "streaming")
                        time.sleep(0.05)
                    self.assertGreater(state.get("analyzed", 0), 0, state)
                    self.assertLess(state["analyzed"], 72)
                    self.assertFalse((app.data / job / "source").exists())
                    self.assertFalse((app.data / job / "source.part").exists())
                    app.origin.release.set()
                    return job

                stream, stream_images, stream_stats, _, _ = self.measured(app, start_stream, saved_source=False)
                self.assertEqual(local, stream)
                self.assertEqual(images, stream_images)
                self.assertFalse(app.origin.ranges)
                correct = self.check_truth(local, "stress-truth.json")
                print(json.dumps(dict(video=stress.name, local=local_stats, streaming=stream_stats,
                                      correct=correct, expected=12)))

    def test_vfr_nonzero_pts_and_rotation_over_https(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            video = directory / "vfr.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-i", str(VIDEO), "-t", "1.1",
                "-vf", "select=not(eq(mod(n\\,7)\\,3))", "-fps_mode", "vfr",
                "-output_ts_offset", "1.25", "-c:v", "libx264", "-preset", "ultrafast", str(video),
            ], check=True)
            rotated = directory / "rotation.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-copyts", "-display_rotation", "180", "-i", str(video),
                            "-map", "0:v:0", "-c:v", "copy", str(rotated)], check=True)
            frames = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_frames",
                "-show_entries", "frame=pts:frame_side_data=rotation", "-of", "json", str(rotated),
            ]))["frames"]
            self.assertGreater(frames[0]["pts"], 0)
            rotation = frames[0]["side_data_list"][0]["rotation"]
            self.assertEqual(abs(rotation), 180)
            with self.app(directory, {"/range.mp4": rotated.read_bytes()}) as app:
                local, images, _, _, _ = self.measured(
                    app, lambda: app.local(rotated, workers=2), saved_source=True)
                stream, stream_images, _, _, _ = self.measured(
                    app, lambda: app.link("/range.mp4", workers=2), saved_source=False)
                self.assertEqual(local, stream)
                self.assertEqual(images, stream_images)
                self.assertTrue(images)
                self.assertEqual(stream["decoded"], len(frames))
                self.assertEqual(stream["analyzed"], len(frames))
                for row in local["detections"]:
                    self.assertEqual(row["pts"], frames[row["frame"]]["pts"])
                print(json.dumps(dict(video=rotated.name, decoded=len(frames), detections=len(images),
                                      first_pts=frames[0]["pts"], rotation=rotation)))

    def test_serial_queue_starts_waiting_job_after_active_cancellation(self):
        source = MEDIA / "stress-720p.mp4"
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with self.app(directory, {"/stall.mp4": source.read_bytes()}) as app:
                reference, reference_images, _, _, _ = self.measured(
                    app, lambda: app.local(source), saved_source=True)
                self.assertTrue(reference["detections"])

                active = app.link("/stall.mp4", acquisition="download")
                self.assertTrue(app.origin.blocked.wait(5))
                waiting = app.local(source)
                self.assertEqual(app.get(f"/jobs/{waiting}")["state"], "queued")
                self.assertEqual(app.cancel(active), "cancelling")
                app.origin.release.set()
                self.assertEqual(app.wait(active)[0]["state"], "cancelled")
                self.assertEqual({path.name for path in (app.data / active).iterdir()}, {"job.json"})

                completed, images, _, _, _ = self.measured(app, lambda: waiting, saved_source=True)
                self.assertEqual(completed, reference)
                self.assertEqual(images, reference_images)

    def test_parallel_queue_admits_two_vision_jobs_and_preserves_cancelled_peer(self):
        source = MEDIA / "stress-720p.mp4"
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with self.app(directory, {"/stall.mp4": source.read_bytes()}, parallel_jobs=2) as app:
                active = app.link("/stall.mp4", acquisition="download")
                self.assertTrue(app.origin.blocked.wait(5))
                peer = app.local(source)
                exclusive = app.local(source, workers=2)
                self.assertEqual(app.get(f"/jobs/{exclusive}")["state"], "queued")
                deadline = time.monotonic() + 4
                while app.get(f"/jobs/{peer}")["state"] == "queued" and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertIn(app.get(f"/jobs/{peer}")["state"], ("analyzing", "done"))
                self.assertEqual(app.get(f"/jobs/{active}")["state"], "downloading")
                self.assertEqual(app.cancel(active), "cancelling")
                app.origin.release.set()
                self.assertEqual(app.wait(active)[0]["state"], "cancelled")
                self.assertEqual({path.name for path in (app.data / active).iterdir()}, {"job.json"})

                peer_result, peer_images, _, _, _ = self.measured(app, lambda: peer, saved_source=True)
                exclusive_result, exclusive_images, _, _, _ = self.measured(
                    app, lambda: exclusive, saved_source=True)
                self.assertEqual(peer_result["detections"], exclusive_result["detections"])
                self.assertEqual(peer_images, exclusive_images)
                self.assertGreaterEqual(app.result(peer)["metrics"]["queue_seconds"], 0)
                self.assertGreater(app.result(exclusive)["metrics"]["queue_seconds"], 0)

    def test_resource_budget_waits_for_exact_cache_without_changing_the_job(self):
        source = MEDIA / "stress-720p.mp4"
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with fixture_origin(directory, {"/stall.mp4": source.read_bytes()}) as (origin, cert):
                app = App(origin, cert, directory, parallel_jobs=2, server_args=("--ocr-cache-budget-mib", "4"))
                try:
                    active = app.link("/stall.mp4", acquisition="download", reuse_cache_mib=4)
                    self.assertTrue(app.origin.blocked.wait(5))
                    waiting = app.local(source, reuse_cache_mib=4)
                    self.assertEqual(app.get(f"/jobs/{waiting}")["state"], "queued")
                    self.assertEqual(app.cancel(active), "cancelling")
                    app.origin.release.set()
                    self.assertEqual(app.wait(active)[0]["state"], "cancelled")
                    status, _ = app.wait(waiting)
                    self.assertEqual(status["state"], "done")
                    self.assertEqual(status["config"]["reuse_cache_mib"], 4)
                    exhaustive = app.result(waiting)
                    self.assertEqual((exhaustive["decoded"], exhaustive["analyzed"], exhaustive["skipped_frames"]), (72, 72, 0))
                finally:
                    app.close()

    def test_parallel_queue_recovers_persisted_states_after_forced_exit(self):
        source = MEDIA / "stress-720p.mp4"
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with self.app(directory, {"/stall.mp4": source.read_bytes()}, parallel_jobs=2) as app:
                running = [app.link("/stall.mp4", acquisition="download") for _ in range(2)]
                pending = app.local(source)
                self.assertTrue(app.origin.blocked.wait(5))
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    phases = [app.get(f"/jobs/{job}")["state"] for job in running]
                    if phases == ["downloading", "downloading"]:
                        break
                    time.sleep(0.05)
                self.assertEqual(phases, ["downloading", "downloading"])
                self.assertEqual(app.get(f"/jobs/{pending}")["state"], "queued")
                app.process.kill()
                app.process.wait(timeout=10)

            with self.app(directory, {}, parallel_jobs=2) as app:
                for job, phase in zip([*running, pending], ["downloading", "downloading", "queued"], strict=True):
                    recovered = app.get(f"/jobs/{job}")
                    self.assertEqual((recovered["state"], recovered["failure_phase"]), ("failed", phase))
                    self.assertFalse((app.data / job / "source.part").exists())
                    self.assertFalse((app.data / job / "result.json").exists())

    def test_interrupted_transport_and_cancellation_leave_no_partial_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            encoded = VIDEO.read_bytes()
            with self.app(directory, {"/stall.mp4": encoded, "/cut.mp4": encoded}) as app:
                for acquisition in ("stream", "download"):
                    interrupted = app.link("/cut.mp4", acquisition=acquisition)
                    failed, _ = app.wait(interrupted)
                    self.assertEqual(failed["state"], "failed", failed)
                    self.assertIn("incompleto", failed["error"])
                    self.assertEqual(failed["failure_phase"], "streaming" if acquisition == "stream" else "downloading")
                    self.assertNotIn("error_code", failed)
                    self.assertEqual({p.name for p in (app.data / interrupted).iterdir()}, {"job.json"})
                missing = app.link("/not-found")
                failed, _ = app.wait(missing)
                self.assertEqual(failed["state"], "failed", failed)
                self.assertIn("HTTP 404", failed["error"])

                resolving = app.link("/resolve-slow", source_type="page")
                self.assertTrue(app.origin.blocked.wait(6))
                self.assertEqual(app.get(f"/jobs/{resolving}")["state"], "resolving")
                queued = app.local(VIDEO)
                self.assertEqual(app.cancel(queued), "cancelled")
                self.assertEqual(app.cancel(resolving), "cancelling")
                self.assertEqual(app.wait(resolving)[0]["state"], "cancelled")
                app.origin.release.set()

                app.origin.blocked.clear()
                app.origin.release.clear()
                streaming = app.link("/stall.mp4")
                self.assertTrue(app.origin.blocked.wait(6))
                self.assertEqual(app.get(f"/jobs/{streaming}")["state"], "streaming")
                self.assertEqual(app.cancel(streaming), "cancelling")
                app.origin.release.set()
                self.assertEqual(app.wait(streaming)[0]["state"], "cancelled")
                for job in (queued, resolving, streaming):
                    self.assertEqual({p.name for p in (app.data / job).iterdir()}, {"job.json"})

    @unittest.skipUnless(os.environ.get("CODEHUNTER_TEST_PADDLE") == "1",
                         "Prueba opcional con los modelos de PaddleOCR.")
    def test_hybrid_provenance_and_evidence_match_over_https(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            video = directory / "short.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(VIDEO), "-frames:v", "8",
                            "-c:v", "libx264", "-preset", "ultrafast", "-movflags", "+faststart",
                            str(video)], check=True)
            with self.app(directory, {"/range.mp4": video.read_bytes()}) as app:
                local, local_images, _, _, _ = self.measured(
                    app, lambda: app.local(video, engines="hybrid"), saved_source=True)
                stream, stream_images, _, _, _ = self.measured(
                    app, lambda: app.link("/range.mp4", engines="hybrid"), saved_source=False)
                self.assertEqual(local, stream)
                self.assertEqual(local_images, stream_images)
                self.assertEqual(stream["ocr_frames"], 8)
                self.assertTrue(any(
                    {hit["engine"] for hit in row["ocr_sources"]} == {"vision", "paddle"}
                    for row in stream["detections"]
                ))

    def check_truth(self, result, truth_name, expected_correct=None):
        truth = json.loads((MEDIA / truth_name).read_text())
        self.assertEqual(result["analyzed"], truth["frames"])
        self.assertEqual(result["decoded"], truth["frames"])
        exact = sum(any(row["text"] == target["text"] and
                        target["first_frame"] <= row["frame"] < target["first_frame"] + target["frames"]
                        for row in result["detections"]) for target in truth["appearances"])
        if expected_correct is not None:
            self.assertEqual(exact, expected_correct)
            self.assertEqual(len(result["detections"]), expected_correct)
        return exact


if __name__ == "__main__":
    unittest.main()
