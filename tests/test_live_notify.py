import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from codehunter.hls_monitor import list_events, run_monitor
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
