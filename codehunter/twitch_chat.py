"""Experimental read-only Twitch EventSub client for an authorized channel."""
import argparse
import asyncio
import json
import os
import re
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from datetime import datetime
from urllib.parse import urlsplit


SOCKET = "wss://eventsub.wss.twitch.tv/ws?keepalive_timeout_seconds=30"
VALIDATE = "https://id.twitch.tv/oauth2/validate"
SUBSCRIBE = "https://api.twitch.tv/helix/eventsub/subscriptions"
CHAT_TOPIC = "channel.chat.message"
MAX_MESSAGE = 64 * 1024
MAX_SEEN = 4096


class ChatError(ValueError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def twitch_json(url, token, *, client_id=None, payload=None):
    headers = {"Authorization": f"Bearer {token}"}
    if client_id is not None:
        headers.update({"Client-Id": client_id, "Content-Type": "application/json"})
    body = json.dumps(payload).encode() if payload is not None else None
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(urllib.request.Request(url, data=body, headers=headers), timeout=8) as response:
            data = response.read(MAX_MESSAGE + 1)
    except urllib.error.HTTPError as error:
        error.close()
        raise ChatError(f"Twitch rechazó la petición con HTTP {error.code}.") from None
    except OSError:
        raise ChatError("No se pudo completar la petición autenticada a Twitch.") from None
    return decode_event(data)


def decode_event(raw):
    try:
        if len(raw) > MAX_MESSAGE:
            raise ValueError
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, RecursionError):
        raise ChatError("EventSub devolvió datos que exceden el límite o no son válidos.") from None


def field(document, key):
    value = document.get(key)
    return value if isinstance(value, dict) else {}


def validate_identity(token, client_id, request):
    record = request(VALIDATE, token)
    user_id = record.get("user_id")
    scopes = record.get("scopes")
    if (record.get("client_id") != client_id or not isinstance(scopes, list) or "user:read:chat" not in scopes or
            not isinstance(user_id, str) or not re.fullmatch(r"[0-9]{1,20}", user_id)):
        raise ChatError("El token debe pertenecer al cliente elegido y autorizar user:read:chat.")
    return user_id


def event_session(document):
    if field(document, "metadata").get("message_type") != "session_welcome":
        raise ChatError("EventSub no abrió una sesión de recepción válida.")
    session = field(field(document, "payload"), "session")
    identity, keepalive = session.get("id"), session.get("keepalive_timeout_seconds")
    if not isinstance(identity, str) or not identity or type(keepalive) is not int or not 1 <= keepalive <= 600:
        raise ChatError("EventSub devolvió parámetros de sesión inválidos.")
    return identity, keepalive + 5


def reconnect_address(document):
    value = field(field(document, "payload"), "session").get("reconnect_url")
    parsed = urlsplit(value if isinstance(value, str) else "")
    if (parsed.scheme != "wss" or parsed.netloc != "eventsub.wss.twitch.tv" or parsed.path not in {"", "/", "/ws"} or
            parsed.fragment):
        raise ChatError("EventSub ofreció una dirección de reconexión no reconocida.")
    return value


def normalize_chat(document, broadcaster):
    metadata = field(document, "metadata")
    payload = field(document, "payload")
    subscription = field(payload, "subscription")
    event = field(payload, "event")
    if (metadata.get("subscription_type") != CHAT_TOPIC or subscription.get("type") != CHAT_TOPIC or
            event.get("broadcaster_user_id") != broadcaster):
        return None
    identity = event.get("message_id")
    timestamp = metadata.get("message_timestamp")
    text = field(event, "message").get("text")
    try:
        if (not isinstance(identity, str) or not 1 <= len(identity) <= 128 or not isinstance(text, str) or
                not 1 <= len(text) <= 2000 or not isinstance(timestamp, str) or len(timestamp) > 40 or
                datetime.fromisoformat(timestamp).utcoffset() is None):
            raise ValueError
    except ValueError:
        raise ChatError("EventSub devolvió un mensaje de chat incompleto.") from None
    return {"kind": "chat", "event_id": identity, "broadcaster_id": broadcaster,
            "eventsub_timestamp": timestamp, "text": text}


async def capture(broadcaster, client_id, token, *, connect, emit, connection_errors, request=twitch_json):
    user = await asyncio.to_thread(validate_identity, token, client_id, request)
    next_validation = time.monotonic() + 3600
    seen = OrderedDict()
    failures = 0

    def deliver(document):
        kind = field(document, "metadata").get("message_type")
        if kind == "revocation":
            raise ChatError("Twitch revocó la suscripción de chat.")
        if kind == "notification" and (event := normalize_chat(document, broadcaster)):
            if event["event_id"] not in seen:
                seen[event["event_id"]] = None
                if len(seen) > MAX_SEEN:
                    seen.popitem(last=False)
                emit(event)
        return kind

    async def open_socket(address):
        socket = await connect(address, max_size=MAX_MESSAGE, max_queue=16, ping_interval=None, open_timeout=10)
        try:
            welcome = decode_event(await asyncio.wait_for(socket.recv(), 10))
            session, wait = event_session(welcome)
        except BaseException:
            await socket.close()
            raise
        return socket, session, wait

    async def handover(socket, address):
        incoming = asyncio.create_task(open_socket(address))
        adopted = False
        try:
            while not incoming.done():
                old_message = asyncio.create_task(socket.recv())
                try:
                    finished, _ = await asyncio.wait({old_message, incoming}, return_when=asyncio.FIRST_COMPLETED)
                    if old_message in finished:
                        deliver(decode_event(old_message.result()))
                except connection_errors:
                    break  # The replacement can still have a successful welcome.
                finally:
                    if not old_message.done():
                        old_message.cancel()
                        await asyncio.gather(old_message, return_exceptions=True)
            replacement = await incoming
            adopted = True
            return replacement
        finally:
            if not adopted:
                incoming.cancel()
                outcome, = await asyncio.gather(incoming, return_exceptions=True)
                if isinstance(outcome, tuple):
                    await outcome[0].close()

    while True:
        socket = None
        try:
            socket, identity, wait = await open_socket(SOCKET)
            body = {"type": CHAT_TOPIC, "version": "1",
                    "condition": {"broadcaster_user_id": broadcaster, "user_id": user},
                    "transport": {"method": "websocket", "session_id": identity}}
            await asyncio.to_thread(request, SUBSCRIBE, token, client_id=client_id, payload=body)
            while True:
                until_validation = next_validation - time.monotonic()
                if until_validation <= 0:
                    if await asyncio.to_thread(validate_identity, token, client_id, request) != user:
                        raise ChatError("La cuenta autorizada para recibir el chat cambió.")
                    next_validation = time.monotonic() + 3600
                    continue
                try:
                    raw = await asyncio.wait_for(socket.recv(), min(wait, until_validation))
                except TimeoutError:
                    if until_validation < wait:
                        continue
                    raise
                document = decode_event(raw)
                kind = deliver(document)
                if kind in {"notification", "session_keepalive"}:
                    failures = 0
                if kind == "session_reconnect":
                    incoming, _, incoming_wait = await handover(socket, reconnect_address(document))
                    previous = socket
                    socket, wait = incoming, incoming_wait
                    await previous.close()
        except (TimeoutError, *connection_errors):
            failures += 1
            if failures > 2:
                raise ChatError("EventSub se desconectó y agotó los reintentos.") from None
            emit({"kind": "gap", "reason": "connection_lost", "broadcaster_id": broadcaster})
        finally:
            if socket is not None:
                await socket.close()
        await asyncio.sleep(failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--broadcaster-id", required=True)
    parser.add_argument("--authorized", action="store_true", required=True)
    args = parser.parse_args()
    client_id, token = os.environ.get("TWITCH_CLIENT_ID"), os.environ.get("TWITCH_ACCESS_TOKEN")
    if (not client_id or not token or not re.fullmatch(r"[0-9]{1,20}", args.broadcaster_id)):
        parser.error("Configura un canal autorizado y las variables TWITCH_CLIENT_ID y TWITCH_ACCESS_TOKEN.")
    try:
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed, WebSocketException
    except ImportError:
        parser.error("Instala el complemento opcional con pip install '.[chat]'.")
    try:
        asyncio.run(capture(args.broadcaster_id, client_id, token, connect=connect,
                            emit=lambda event: print(json.dumps(event, ensure_ascii=False), flush=True),
                            connection_errors=(ConnectionClosed, WebSocketException, OSError)))
    except KeyboardInterrupt:
        return
    except ChatError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
