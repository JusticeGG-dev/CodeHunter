import asyncio
import json
import unittest

from codehunter.twitch_chat import CHAT_TOPIC, SOCKET, SUBSCRIBE, VALIDATE, ChatError, capture, reconnect_address


def welcome(session):
    return {"metadata": {"message_type": "session_welcome"},
            "payload": {"session": {"id": session, "keepalive_timeout_seconds": 10}}}


def message(identifier, text):
    return {"metadata": {"message_type": "notification", "subscription_type": CHAT_TOPIC,
                         "message_timestamp": "2026-12-02T08:30:00.123456789Z"},
            "payload": {"subscription": {"type": CHAT_TOPIC}, "event": {"broadcaster_user_id": "12",
                        "message_id": identifier, "message": {"text": text}}}}


class Socket:
    def __init__(self, documents):
        self.documents = iter(documents)
        self.closed = False

    async def recv(self):
        document = next(self.documents, None)
        if document is None:
            await asyncio.Future()
        if isinstance(document, Exception):
            raise document
        return json.dumps(document)

    async def close(self):
        self.closed = True


class TestTwitchChat(unittest.IsolatedAsyncioTestCase):
    async def test_handover_keeps_old_messages_deduplicates_and_stops_on_revocation(self):
        address = "wss://eventsub.wss.twitch.tv?handover=fixture"
        reconnect = {"metadata": {"message_type": "session_reconnect"}, "payload": {"session": {"reconnect_url": address}}}
        retired = Socket([welcome("initial"), message("a", "First"), reconnect, message("b", "During handover")])
        replacement = Socket([welcome("replacement"), message("b", "During handover"), message("c", "Last"),
                              {"metadata": {"message_type": "revocation"}}])
        connections = []
        requests = []
        received = []

        def rest(url, token, **options):
            requests.append((url, options))
            if url == VALIDATE:
                return {"client_id": "fixture", "scopes": ["user:read:chat"], "user_id": "34"}
            return {"data": []}

        async def open_socket(url, **options):
            self.assertIsNone(options["ping_interval"])
            connections.append(url)
            if url == SOCKET:
                return retired
            await asyncio.sleep(0.01)
            self.assertFalse(retired.closed)
            return replacement

        with self.assertRaisesRegex(ChatError, "revocó"):
            await asyncio.wait_for(capture("12", "fixture", "opaque", connect=open_socket, emit=received.append,
                                           connection_errors=(ConnectionError,), request=rest), 2)
        self.assertEqual(connections, [SOCKET, address])
        self.assertEqual([url for url, _ in requests], [VALIDATE, SUBSCRIBE])
        self.assertEqual(requests[1][1]["payload"]["condition"], {"broadcaster_user_id": "12", "user_id": "34"})
        self.assertEqual([row["event_id"] for row in received], ["a", "b", "c"])
        self.assertTrue(all(row["eventsub_timestamp"].endswith("123456789Z") for row in received))
        self.assertTrue(retired.closed and replacement.closed)

    async def test_token_without_scope_cannot_open_a_socket(self):
        async def should_not_open(url, **options):
            self.fail("Connection opened without scope")

        request = lambda *args: {"client_id": "fixture", "scopes": ["user:write:chat"], "user_id": "34"}
        with self.assertRaisesRegex(ChatError, "user:read:chat"):
            await capture("12", "fixture", "opaque", connect=should_not_open, emit=lambda row: None,
                          connection_errors=(ConnectionError,), request=request)

    async def test_connection_loss_reports_a_gap_and_resubscribes(self):
        sockets = iter((Socket([welcome("one"), message("a", "First"), ConnectionError()]),
                        Socket([welcome("two"), message("a", "First"), message("b", "Second"),
                                {"metadata": {"message_type": "revocation"}}])))
        subscriptions = []
        received = []

        def rest(url, token, **options):
            if url == VALIDATE:
                return {"client_id": "fixture", "scopes": ["user:read:chat"], "user_id": "34"}
            subscriptions.append(options["payload"]["transport"]["session_id"])
            return {"data": []}

        async def open_socket(url, **options):
            self.assertEqual(url, SOCKET)
            return next(sockets)

        with self.assertRaisesRegex(ChatError, "revocó"):
            await asyncio.wait_for(capture("12", "fixture", "opaque", connect=open_socket, emit=received.append,
                                           connection_errors=(ConnectionError,), request=rest), 3)
        self.assertEqual(subscriptions, ["one", "two"])
        self.assertEqual([row.get("event_id", row["kind"]) for row in received], ["a", "gap", "b"])

    def test_reconnect_cannot_change_host(self):
        with self.assertRaises(ChatError):
            reconnect_address({"payload": {"session": {"reconnect_url": "wss://example.test/"}}})
