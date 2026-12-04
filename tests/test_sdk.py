import json
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from codehunter.acquisition import HTTPSMedia
from codehunter.core import scan
from codehunter.hls_monitor import run_monitor
from codehunter.resources import ResourceBudget
from codehunter.sdk import Client, WorkspaceError
from codehunter.web import Handler, Jobs
from tests.test_codehunter import VIDEO
from tests.test_hls import create_vod
from tests.test_hls_live import rolling_origin, snapshot
from tests.test_portable_evidence import FixtureEngine
from tests.test_streaming import fixture_origin


@contextmanager
def workspace(root, *, monitors=None, budget=ResourceBudget()):
    def scan_test(source, output, config, progress, *, checkpoint):
        return scan(source, output, config, progress, engine=FixtureEngine(), checkpoint=checkpoint)

    with patch("codehunter.web.scan", scan_test), ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.jobs = Jobs(root / "jobs", budget=budget)
        server.origin = f"http://127.0.0.1:{server.server_port}"
        server.token = "fixture-token"
        server.monitors = {} if monitors is None else monitors
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.origin
        finally:
            server.shutdown()
            thread.join()
            server.jobs.shutdown()


class TestWorkspaceSDK(unittest.TestCase):
    def test_budget_rejects_impossible_jobs_before_creating_state(self):
        with tempfile.TemporaryDirectory() as name, workspace(Path(name), budget=ResourceBudget(1, 0)) as origin:
            client = Client(origin)
            for options in ({"workers": 2}, {"reuse_cache_mib": 1}):
                with self.subTest(options=options), self.assertRaisesRegex(WorkspaceError, "presupuesto"):
                    client.import_url("https://example.test/video.mp4", authorized=True, **options)
            self.assertEqual(client.list_jobs(), [])
            job = client.upload(VIDEO)
            state = list(client.watch(job, interval=0.1, deadline_seconds=12))[-1]
            self.assertEqual(state["state"], "done")
            self.assertEqual(state["config"]["mode"], "all")

    def test_wait_returns_after_commit_and_replays_bounded_pages(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "camera.sqlite3"
            media = create_vod(root, fragmented=True, seconds=2)
            playlist = snapshot(100, (0, 1), closed=True, independent=True)
            with workspace(root, monitors={"camera": state}) as origin, ThreadPoolExecutor() as pool:
                client = Client(origin)
                waiting = pool.submit(client.list_live_events, "camera", limit=1, wait_ms=4_000)
                with self.assertRaises(TimeoutError):
                    waiting.result(timeout=0.15)
                published = []
                with rolling_origin(root, media, [playlist]) as (_, url):
                    run_monitor(url, state, batch_segments=1, idle_limit=3, batches=1,
                                on_event=lambda event: published.append(time.monotonic()))
                    first = waiting.result(timeout=2)
                    self.assertLess(time.monotonic() - published[0], 1)
                    self.assertEqual((first["next_after"], first["closed"]), (1, False))
                    run_monitor(url, state, batch_segments=1, idle_limit=3, batches=1)
                second = client.list_live_events("camera", after=first["next_after"], limit=1, wait_ms=4_000)
                self.assertEqual((second["next_after"], second["closed"]), (2, True))
                final = client.list_live_events("camera", after=2, wait_ms=4_000)
                self.assertEqual(final, {"events": [], "next_after": 2, "closed": True})

    def test_explicit_monitor_reports_and_replays_local_acquisition(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "private.sqlite3"
            with workspace(root, monitors={"camera": state}) as origin:
                client = Client(origin)
                self.assertEqual(client.list_live_sources(), [{"id": "camera", "state": "waiting",
                                                               "next_sequence": None, "last_event": None}])
                self.assertEqual(client.list_live_events("camera"), {"events": [], "next_after": 0})
                media = create_vod(root, fragmented=True, seconds=1)
                playlist = snapshot(100, (0,), closed=True, independent=True)
                with rolling_origin(root, media, [playlist]) as (_, url):
                    run_monitor(url, state, batch_segments=2, idle_limit=3)
                summary, = client.list_live_sources()
                self.assertEqual((summary["id"], summary["state"], summary["next_sequence"]), ("camera", "closed", 101))
                self.assertNotIn(str(state), json.dumps(summary))
                self.assertEqual(client.list_live_events("camera"), {"events": [summary["last_event"]], "next_after": 1})
                self.assertEqual(client.list_live_events("camera", after=1)["events"], [])
                with self.assertRaises(WorkspaceError) as error:
                    client.list_live_events("unregistered")
                self.assertEqual(error.exception.status, 404)

    def test_local_upload_polls_and_returns_original_evidence(self):
        with tempfile.TemporaryDirectory() as name, workspace(Path(name)) as origin:
            client = Client(origin)
            job_id = client.upload(VIDEO, kind="intelligent", profile={"description": "Busca café"})
            states = [item["state"] for item in client.watch(job_id, interval=0.1, deadline_seconds=12)]
            self.assertEqual(states[-1], "done")
            self.assertEqual(client.list_jobs()[0]["id"], job_id)
            self.assertEqual(client.get_job(job_id)["config"]["profile"]["description"], "Busca café")
            result = client.get_results(job_id)
            marker, = result["detections"]
            png = client.get_evidence(job_id, marker["image"])
            self.assertEqual(png, (Path(name) / "jobs" / job_id / "frames" / marker["image"]).read_bytes())
            with self.assertRaises(WorkspaceError) as error:
                client.get_results("f" * 32)
            self.assertEqual(error.exception.status, 404)

    def test_remote_connection_and_unauthorized_url_are_rejected_locally(self):
        with self.assertRaises(ValueError):
            Client("https://workspace.example")
        with self.assertRaises(ValueError):
            Client().import_url("https://example.com/media.mp4", authorized=False)
        with self.assertRaises(ValueError):
            Client().get_evidence("a" * 32, "source")

    def test_explicitly_authorized_https_job_streams_without_retaining_source(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with fixture_origin(root, {"/video.mp4": VIDEO.read_bytes()}) as (origin, cert):
                with patch.dict(os.environ, SSL_CERT_FILE=str(cert)), workspace(root) as app:
                    client = Client(app)
                    job = client.import_url(f"https://localhost:{origin.server_port}/video.mp4", authorized=True)
                    self.assertEqual(list(client.watch(job, interval=0.1, deadline_seconds=12))[-1]["state"], "done")
                    result = client.get_results(job)
            self.assertEqual(result["metrics"]["retained_source_bytes"], 0)
            self.assertFalse((root / "jobs" / job / "source").exists())

    def test_same_origin_job_passes_approved_origin_and_requires_direct_source(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with fixture_origin(root, {"/video.mp4": VIDEO.read_bytes()}) as (origin, cert):
                with patch.dict(os.environ, SSL_CERT_FILE=str(cert)), workspace(root) as app:
                    with patch("codehunter.web.HTTPSMedia", wraps=HTTPSMedia) as media:
                        client = Client(app)
                        url = f"https://localhost:{origin.server_port}/video.mp4"
                        with self.assertRaises(WorkspaceError) as error:
                            client.import_url(url, authorized=True, same_origin=True, source_type="page")
                        self.assertEqual(error.exception.status, 400)
                        self.assertEqual(client.list_jobs(), [])
                        job = client.import_url(url, authorized=True, same_origin=True)
                        self.assertEqual(list(client.watch(job, interval=0.1, deadline_seconds=12))[-1]["state"], "done")
                        self.assertEqual(media.call_args.kwargs["allowed_origin"], ("localhost", origin.server_port))

    def test_event_cursor_replays_persisted_transitions_after_restart(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with workspace(root) as origin:
                client = Client(origin)
                job = client.upload(VIDEO)
                self.assertEqual(list(client.watch(job, interval=0.1, deadline_seconds=12))[-1]["state"], "done")
                history = client.list_events(job)
                self.assertEqual([row["state"] for row in history["events"]], ["importing", "queued", "analyzing", "done"])
                self.assertEqual([row["event_id"] for row in history["events"]], [1, 2, 3, 4])
            legacy = "7" * 32
            folder = root / "jobs" / legacy
            folder.mkdir()
            (folder / "job.json").write_text(json.dumps({"id": legacy, "state": "done", "created": 0}))
            interrupted = "8" * 32
            folder = root / "jobs" / interrupted
            folder.mkdir()
            importing = {"event_id": 1, "state": "importing", "time": 1}
            (folder / "job.json").write_text(json.dumps({"id": interrupted, "state": "importing",
                                                        "created": 1, "state_events": [importing]}))
            (folder / "source.part").write_bytes(b"incomplete")
            with workspace(root) as origin:
                client = Client(origin)
                self.assertEqual(client.list_events(job), history)
                self.assertEqual(client.list_events(job, after=2)["events"], history["events"][2:])
                self.assertEqual(client.list_events(job, after=4)["events"], [])
                self.assertEqual(client.list_events(legacy), {"events": [], "next_after": 0, "current_state": "done"})
                recovered = client.list_events(interrupted)
                self.assertEqual(recovered["events"][0], importing)
                self.assertEqual(recovered["events"][1]["state"], "failed")
                self.assertEqual(recovered["next_after"], 2)
                self.assertEqual(client.get_job(interrupted)["failure_phase"], "importing")
                self.assertFalse((folder / "source.part").exists())
