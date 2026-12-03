"""Deliver authorized HLS batch metadata to an optional HTTPS webhook."""
import argparse
import hashlib
import http.client
import json
import os
import sqlite3
import stat
import time
import urllib.error
import urllib.request
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .acquisition import https_url
from .evidence_lock import lock_workspace
from .hls_monitor import event_window


DELIVERY_ATTEMPTS = 3
REQUEST_TIMEOUT = 5
POLL_SECONDS = 0.1
PAGE_SIZE = 8


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def make_request(endpoint, token, namespace, event):
    identifier = event["event_id"]
    key = hashlib.sha256(f"{namespace}:{identifier}".encode()).hexdigest()
    message = {"version": 1, "type": "hls_batch_committed", "event_id": identifier,
               "segments": event["segments"], "decoded_frames": event["decoded_frames"],
               "next_sequence": event["next_sequence"], "closed": event["closed"]}
    headers = {"Content-Type": "application/json", "Idempotency-Key": key, "User-Agent": "CodeHunter live notifier"}
    if token:
        headers["Authorization"] = "Bearer " + token
    return urllib.request.Request(endpoint, json.dumps(message).encode(), headers, method="POST")


def deliver(request, opener, checkpoint):
    for attempt in range(1, DELIVERY_ATTEMPTS + 1):
        checkpoint()
        try:
            with opener.open(request, timeout=REQUEST_TIMEOUT) as response:
                if not 200 <= response.status < 300:
                    raise ValueError("El receptor de avisos respondió con un código inesperado.")
                return attempt
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            transient = status in {408, 425, 429} or 500 <= status < 600
            if not transient or attempt == DELIVERY_ATTEMPTS:
                raise ValueError(f"El receptor de avisos respondió HTTP {status}. Se conservó el cursor anterior.") from None
        except (urllib.error.URLError, OSError, http.client.HTTPException):
            if attempt == DELIVERY_ATTEMPTS:
                raise ValueError("Se agotaron los intentos de entrega. Se conservó el cursor anterior.") from None
        for _ in range(attempt * 5):
            checkpoint()
            time.sleep(0.05)


def latency(event):
    received_at = time.time()
    since_ready = received_at - event["time"]
    metrics = {}
    if since_ready >= 0:
        metrics["batch_ready_to_ack_ms"] = round(since_ready * 1000, 3)
        metrics["batch_start_to_ack_ms"] = round((event["ready_wall_seconds_with_recovery"] + since_ready) * 1000, 3)
    tagged = event.get("program_date_time", {}).get("first_segment_utc")
    if tagged:
        tagged_at = datetime.fromisoformat(tagged).timestamp()
        if received_at >= tagged_at:
            metrics["declared_first_segment_utc_to_ack_ms"] = round((received_at - tagged_at) * 1000, 3)
    return metrics


def protect_delivery_state(path):
    """Establish private database permissions before SQLite reads or creates sidecars."""
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        pass
    if os.name != "posix":
        return
    for suffix in ("", "-journal", "-wal", "-shm"):
        entry = path.with_name(path.name + suffix)
        try:
            descriptor = os.open(entry, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            if suffix:
                continue
            raise
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.geteuid():
                raise ValueError("El estado de avisos y sus archivos auxiliares deben pertenecer al usuario actual.")
            if metadata.st_mode & 0o077:
                os.fchmod(descriptor, metadata.st_mode & 0o700)
        finally:
            os.close(descriptor)


def run_notifications(source, state, endpoint, *, authorized=False, token=None, limit=None,
                      checkpoint=lambda: None, on_delivery=lambda event: None):
    """Advance the private delivery cursor only after an acknowledgement."""
    if authorized is not True:
        raise ValueError("Los avisos requieren autorización explícita del destino.")
    endpoint = https_url(endpoint)
    if urlsplit(endpoint).query or len(endpoint) > 2048:
        raise ValueError("Configura un destino HTTPS sin parámetros en la URL.")
    if token is not None and (not isinstance(token, str) or not token or len(token) > 1024 or
                              any(ord(char) < 33 or ord(char) > 126 for char in token)):
        raise ValueError("El token del receptor debe ser ASCII visible y sin espacios.")
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("El límite de avisos debe ser positivo.")
    source = Path(source).resolve(strict=True)
    state = Path(state).resolve()
    if source == state or state.exists() and state.samefile(source):
        raise ValueError("Usa archivos distintos para monitor y avisos.")
    metadata = source.stat()
    identity = (str(source), metadata.st_dev, metadata.st_ino, endpoint)
    fingerprint = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    opener = urllib.request.build_opener(NoRedirect())
    try:
        lock = lock_workspace(state.with_name(state.name + ".lock"))
    except BlockingIOError:
        raise ValueError("Otro proceso de avisos usa este estado.") from None
    try:
        protect_delivery_state(state)
        with closing(sqlite3.connect(state)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS subscriber (id INTEGER PRIMARY KEY CHECK(id = 1), "
                       "fingerprint TEXT NOT NULL, namespace TEXT NOT NULL, cursor INTEGER NOT NULL)")
            saved = db.execute("SELECT fingerprint, namespace, cursor FROM subscriber WHERE id = 1").fetchone()
            if saved is not None and saved[0] != fingerprint:
                raise ValueError("El estado pertenece a otro origen, archivo o destino.")
            if saved is None:
                namespace, cursor = uuid4().hex, 0
                with db:
                    db.execute("INSERT INTO subscriber VALUES (1, ?, ?, ?)", (fingerprint, namespace, cursor))
            else:
                _, namespace, cursor = saved

            count = 0
            while limit is None or count < limit:
                checkpoint()
                current = source.stat()
                if (current.st_dev, current.st_ino) != (metadata.st_dev, metadata.st_ino):
                    raise ValueError("El archivo del monitor cambió mientras se entregaban avisos.")
                events, closed = event_window(source, after=cursor, limit=PAGE_SIZE)
                if not events:
                    if closed:
                        break
                    time.sleep(POLL_SECONDS)
                    continue
                for event in events:
                    identifier = event["event_id"]
                    if identifier != cursor + 1:
                        raise ValueError("El historial del monitor perdió eventos antes del próximo aviso.")
                    request = make_request(endpoint, token, namespace, event)
                    attempts = deliver(request, opener, checkpoint)
                    metrics = latency(event)
                    with db:
                        db.execute("UPDATE subscriber SET cursor = ? WHERE id = 1", (identifier,))
                    cursor = identifier
                    count += 1
                    on_delivery({"event_id": identifier, "attempts": attempts, **metrics})
                    if count == limit:
                        break
            return count
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Registro SQLite del monitor HLS.")
    parser.add_argument("state", type=Path, help="Registro SQLite separado de entrega.")
    parser.add_argument("endpoint", help="Destino HTTPS explícitamente autorizado.")
    parser.add_argument("--authorized", action="store_true", required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    try:
        run_notifications(args.source, args.state, args.endpoint, authorized=args.authorized,
                          token=os.environ.get("CODEHUNTER_WEBHOOK_TOKEN"), limit=args.limit,
                          on_delivery=lambda event: print(json.dumps(event), flush=True))
    except KeyboardInterrupt:
        return
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
