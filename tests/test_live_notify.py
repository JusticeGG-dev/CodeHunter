import json
import os
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from codehunter.hls_monitor import list_events, monitor_store, run_monitor
from codehunter.live_notify import run_notifications
from tests.test_hls import SegmentOrigin, create_vod, hls_origin
from tests.test_hls_live import snapshot


class WebhookOrigin(SegmentOrigin):
    def do_POST(self):
        size = int(self.headers["Content-Length"])
        message = json.loads(self.rfile.read(size))
        key = self.headers["Idempotency-Key"]
        self.server.notifications.append((self.path, key, self.headers["Authorization"], message))
        if self.path == "/redirect":
            self.send_response(307)
            self.send_header("Location", "/sink")
            self.end_headers()
            return
        if self.server.fail:
            self.send_error(503)
            return
        self.server.accepted.setdefault(key, message)
        if self.server.drop_response:
            self.server.drop_response = False
            self.close_connection = True
            return
        self.send_response(204)
        self.end_headers()


class TestLiveNotify(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "POSIX file modes")
    def test_delivery_state_is_private_on_create_and_reopen_with_sqlite_sidecars(self):
        def mode(path):
            return stat.S_IMODE(path.stat().st_mode)

        previous_umask = os.umask(0o022)
        try:
            for journal in ("PERSIST", "WAL"):
                with self.subTest(journal=journal), tempfile.TemporaryDirectory() as name:
                    root = Path(name)
                    source, state = root / "monitor.sqlite3", root / "notify.sqlite3"
                    with monitor_store(source) as db, db:
                        db.execute("INSERT INTO source VALUES (1, 'fixture', '7', 1)")
                    endpoint = "https://localhost/unused-fixture"
                    self.assertEqual(run_notifications(source, state, endpoint, authorized=True), 0)
                    self.assertEqual(mode(state), 0o600)
                    with closing(sqlite3.connect(state)) as connection:
                        self.assertEqual(connection.execute(f"PRAGMA journal_mode={journal}").fetchone()[0],
                                         journal.lower())
                        with connection:
                            connection.execute("UPDATE subscriber SET cursor = 7")
                        stored = connection.execute("SELECT * FROM subscriber").fetchone()
                        suffixes = ("-journal",) if journal == "PERSIST" else ("-wal", "-shm")
                        sidecars = [state.with_name(state.name + suffix) for suffix in suffixes]
                        with self.subTest(phase="created"):
                            self.assertEqual([mode(sidecar) for sidecar in sidecars], [0o600] * len(sidecars))
                        for file in [state, *sidecars]:
                            file.chmod(0o644)
                        self.assertEqual(run_notifications(source, state, endpoint, authorized=True), 0)
                        with self.subTest(phase="reopened"):
                            self.assertEqual([mode(file) for file in [state, *sidecars]], [0o600] * (1 + len(sidecars)))
                        self.assertEqual(connection.execute("SELECT * FROM subscriber").fetchone(), stored)
        finally:
            os.umask(previous_umask)

    def test_https_redelivery_reuses_identity_and_resumes_after_receiver_failure(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "notify.sqlite3"
            source = root / "monitor.sqlite3"
            media = create_vod(root, fragmented=True, seconds=2)
            dated = {index: datetime.now(timezone.utc).isoformat() for index in range(2)}
            media["/video.m3u8"] = snapshot(80, (0, 1), independent=True, closed=True, dates=dated)
            with hls_origin(root, media, WebhookOrigin) as (origin, manifest):
                origin.notifications, origin.accepted = [], {}
                origin.fail = False
                origin.drop_response = True
                self.assertEqual(run_monitor(manifest, source, batch_segments=1, idle_limit=3), 2)
                endpoint = manifest.rsplit("/", 1)[0] + "/sink"
                telemetry = []
                config = {"authorized": True, "token": "fixture-token", "on_delivery": telemetry.append}
                self.assertEqual(run_notifications(source, state, endpoint, limit=1, **config), 1)
                self.assertEqual(len(origin.notifications), 2)
                self.assertEqual(origin.notifications[0], origin.notifications[1])
                origin.fail = True
                with self.assertRaisesRegex(ValueError, "503"):
                    run_notifications(source, state, endpoint, **config)
                self.assertEqual(len(origin.notifications), 5)
                second_key = origin.notifications[-1][1]
                origin.fail = False
                self.assertEqual(run_notifications(source, state, endpoint, **config), 1)
                self.assertEqual(origin.notifications[-1][1], second_key)
                self.assertEqual(run_notifications(source, state, endpoint, **config), 0)
                self.assertEqual(len(origin.accepted), 2)
                self.assertEqual(len(origin.notifications), 6)
                for _, _, auth, message in origin.notifications:
                    self.assertEqual(auth, "Bearer fixture-token")
                    self.assertEqual(set(message), {"version", "type", "event_id", "segments", "decoded_frames",
                                                    "next_sequence", "closed"})
                self.assertEqual([row["attempts"] for row in telemetry], [2, 1])
                for row in telemetry:
                    self.assertGreaterEqual(row["batch_start_to_ack_ms"], row["batch_ready_to_ack_ms"])
                    self.assertGreater(row["declared_first_segment_utc_to_ack_ms"], 0)

    def test_requires_explicit_permission_rejects_redirect_and_detects_retention_gap(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "notify.sqlite3"
            source = root / "monitor.sqlite3"
            media = create_vod(root, fragmented=True, seconds=2)
            media["/video.m3u8"] = snapshot(80, (0, 1), independent=True, closed=True)
            with hls_origin(root, media, WebhookOrigin) as (origin, manifest):
                origin.notifications, origin.accepted = [], {}
                origin.fail = origin.drop_response = False
                run_monitor(manifest, source, batch_segments=1, idle_limit=3)
                base = manifest.rsplit("/", 1)[0]
                with self.assertRaisesRegex(ValueError, "autorización"):
                    run_notifications(source, state, base + "/sink")
                self.assertFalse(state.exists())
                with self.assertRaisesRegex(ValueError, "307"):
                    run_notifications(source, state, base + "/redirect", authorized=True)
                self.assertEqual([row[0] for row in origin.notifications], ["/redirect"])
                with closing(sqlite3.connect(source)) as db, db:
                    db.execute("DELETE FROM events WHERE id = 1")
                self.assertEqual([row["event_id"] for row in list_events(source)], [2])
                with self.assertRaisesRegex(ValueError, "perdió eventos"):
                    run_notifications(source, root / "second.sqlite3", base + "/sink", authorized=True)
                self.assertEqual(len(origin.notifications), 1)
