"""Persist bounded acquisition events for an authorized, independent fMP4 live source."""
import argparse
import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from fractions import Fraction
from pathlib import Path

from .acquisition import SourceError, TransportError, https_url
from .evidence_lock import lock_workspace
from .hls import HLSError, configured_media_origin
from .hls_live import probe
from .live_tracks import clock_deltas, presentation


EVENT_RETENTION = 1024
RECONNECT_LIMIT = 2


@contextmanager
def monitor_store(path):
    path = Path(path).resolve()
    try:
        descriptor = lock_workspace(path.with_name(path.name + ".lock"))
    except BlockingIOError:
        raise ValueError("Otro monitor usa este archivo de estado.") from None
    try:
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS source (
                    id INTEGER PRIMARY KEY CHECK(id = 1), fingerprint TEXT NOT NULL, cursor TEXT NOT NULL,
                    closed INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, payload TEXT NOT NULL
                );
            """)
            yield db
    finally:
        os.close(descriptor)


def list_events(path, *, after=0):
    """Return the retained acquisition batches with IDs after the supplied cursor."""
    events, _ = event_window(path, after=after)
    return events


def event_window(path, *, after, limit=-1):
    if type(after) is not int or not 0 <= after < 2**63:
        raise ValueError("El cursor de eventos debe ser un entero no negativo.")
    database = Path(path).resolve(strict=True).as_uri()
    with closing(sqlite3.connect(database + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("BEGIN")
        rows = db.execute("SELECT id, payload FROM events WHERE id > ? ORDER BY id LIMIT ?", (after, limit)).fetchall()
        source = db.execute("SELECT closed FROM source WHERE id = 1").fetchone()
    return [{"event_id": identifier, **json.loads(payload)} for identifier, payload in rows], bool(source and source[0])


def monitor_summary(path):
    database = Path(path).resolve(strict=True).as_uri()
    with closing(sqlite3.connect(database + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("BEGIN")
        source = db.execute("SELECT cursor, closed FROM source WHERE id = 1").fetchone()
        event = db.execute("SELECT id, payload FROM events ORDER BY id DESC LIMIT 1").fetchone()
    if source is None:
        return {"state": "waiting", "next_sequence": None, "last_event": None}
    last = {"event_id": event[0], **json.loads(event[1])} if event else None
    return {"state": "closed" if source[1] else "observed" if last else "waiting",
            "next_sequence": int(source[0]), "last_event": last}


def run_monitor(url, path, *, batch_segments, idle_limit, batches=None, on_event=lambda event: None,
                checkpoint=lambda: None, multitrack=False, media_origins=()):
    """Commit each verified batch and its next sequence before notifying the caller."""
    if batches is not None and (type(batches) is not int or batches < 1):
        raise ValueError("El límite de lotes debe ser un entero positivo.")
    fingerprint = hashlib.sha256(https_url(url).encode()).hexdigest()
    with monitor_store(path) as db:
        source = db.execute("SELECT fingerprint, cursor, closed FROM source WHERE id = 1").fetchone()
        if source and source[0] != fingerprint:
            raise ValueError("Usa un archivo de estado distinto para esta fuente.")
        if source and source[2]:
            return 0
        cursor = int(source[1]) if source else None
        saved = db.execute("SELECT payload FROM events ORDER BY id DESC LIMIT 1").fetchone()
        previous = json.loads(saved[0]) if saved else None
        if previous is not None and bool(previous.get("multitrack")) != multitrack:
            raise ValueError("El modo de pistas debe coincidir con el del estado guardado.")

        def remember_start(start):
            nonlocal cursor
            if cursor is None:
                with db:
                    db.execute("INSERT INTO source(id, fingerprint, cursor) VALUES (1, ?, ?)", (fingerprint, str(start)))
                cursor = start

        count = 0
        while batches is None or count < batches:
            batch_started = time.monotonic()
            reconnects = 0
            while True:
                checkpoint()
                try:
                    result = probe(url, max_segments=batch_segments, idle_limit=idle_limit, cursor=cursor,
                                   checkpoint=checkpoint, resumable=True, opened=remember_start, multitrack=multitrack,
                                   media_origins=media_origins)
                    break
                except SourceError as error:
                    transient = (isinstance(error, TransportError) or isinstance(error.__cause__, TransportError) or
                                 isinstance(error, HLSError) and error.code == "hls_live_idle")
                    if not transient or reconnects >= RECONNECT_LIMIT:
                        raise
                    reconnects += 1
                    for _ in range(10 * reconnects):
                        checkpoint()
                        time.sleep(0.05)
            if not result["segments"]:
                with db:
                    db.execute("UPDATE source SET closed = 1 WHERE id = 1")
                break
            if previous:
                first = result["first"]
                last = previous["last"]
                if (previous["initialization_sha256"] != result["initialization_sha256"] or
                        first["pts"] * Fraction(first["time_base"]) <= last["pts"] * Fraction(last["time_base"])):
                    raise HLSError("hls_resume_timestamps", "La fuente cambió de inicialización o repitió marcas previas.")
                previous_date = previous.get("program_date_time", {}).get("last_segment_utc")
                current_date = result["program_date_time"]["first_segment_utc"]
                result["program_date_time"]["increases_from_previous_batch"] = (
                    previous_date < current_date if previous_date and current_date else None)
            if multitrack:
                watermarks = dict(previous.get("track_watermarks", {})) if previous else {}
                for track in result["multitrack"]["tracks"]:
                    if track["first"] is None:
                        continue
                    key = str(track["stream_index"])
                    if key in watermarks and presentation(track["first"]) <= presentation(watermarks[key]):
                        raise HLSError("hls_track_timestamps", "Un lote repitió o retrocedió los PTS de una pista guardada.")
                    watermarks[key] = track["last"]
                result["track_watermarks"] = watermarks
                anchors = result["multitrack"]["clock_candidates"]
                result["last_clock_candidate"] = clock_deltas(anchors, previous.get("last_clock_candidate") if previous else None)
            cursor += result["segments"]
            event = {**result, "next_sequence": cursor, "reconnects": reconnects, "time": time.time(),
                     "ready_wall_seconds_with_recovery": time.monotonic() - batch_started}
            checkpoint()
            started = time.monotonic()
            with db:
                identifier = db.execute("INSERT INTO events(payload) VALUES (?)", (json.dumps(event),)).lastrowid
                db.execute("UPDATE source SET cursor = ?, closed = ? WHERE id = 1", (str(cursor), result["closed"]))
                db.execute("DELETE FROM events WHERE id <= ?", (identifier - EVENT_RETENTION,))
            on_event({"event_id": identifier, **event, "persist_to_notification_seconds": time.monotonic() - started})
            count += 1
            previous = result
            if result["closed"]:
                break
        return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("state", type=Path)
    parser.add_argument("--authorized", action="store_true", required=True)
    parser.add_argument("--batch-segments", type=int, default=3)
    parser.add_argument("--idle-seconds", type=int, default=30)
    parser.add_argument("--batches", type=int)
    parser.add_argument("--multitrack", action="store_true", help="Decodifica vídeo, audio y subtítulos de texto integrados.")
    parser.add_argument("--media-origin", type=configured_media_origin, action="append", default=[])
    args = parser.parse_args()
    try:
        run_monitor(args.url, args.state, batch_segments=args.batch_segments, idle_limit=args.idle_seconds,
                    batches=args.batches, multitrack=args.multitrack, media_origins=args.media_origin,
                    on_event=lambda event: print(json.dumps(event), flush=True))
    except KeyboardInterrupt:
        return
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
