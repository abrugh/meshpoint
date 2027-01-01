"""Tests for GET /api/messages/{id}/packet."""

from __future__ import annotations

import asyncio
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routes import messages as messages_module
from src.config import AppConfig
from src.models.node import Node
from src.models.packet import Packet, PacketType, Protocol, SignalMetrics
from src.storage.database import DatabaseManager
from src.storage.message_repository import MessageRepository
from src.storage.node_repository import NodeRepository
from src.storage.packet_repository import PacketRepository


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _packet(rssi: float, hop_limit: int, **overrides) -> Packet:
    values = dict(
        packet_id="abc", source_id="7d8b98a9", destination_id="ffffffff",
        protocol=Protocol.MESHTASTIC, packet_type=PacketType.TEXT,
        hop_limit=hop_limit, hop_start=5, decrypted=True,
        decoded_payload={"text": "hi"},
        signal=SignalMetrics(906.875, 11, 250.0, rssi=rssi, snr=1.0),
    )
    return Packet(**{**values, **overrides})


class TestMessagePacketRoute(unittest.TestCase):
    def setUp(self) -> None:
        self.db = DatabaseManager(":memory:")
        _run(self.db.connect())
        self.messages = MessageRepository(self.db)
        self.packets = PacketRepository(self.db)
        messages_module.init_routes(
            None, self.messages, NodeRepository(self.db),
            config=AppConfig(), packet_repo=self.packets
        )
        app = FastAPI()
        app.include_router(messages_module.router)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        messages_module.init_routes(None, None, None)
        _run(self.db.disconnect())

    def _receive(self) -> int:
        row_id, _ = _run(self.messages.save_received(
            text="hi", node_id="broadcast:meshtastic:0", node_name="Ann",
            protocol="meshtastic", packet_id="abc", rssi=-90,
        ))
        return row_id

    def test_returns_strongest_text_copy_for_the_same_protocol(self):
        _run(self.packets.insert(_packet(-110, 1)))
        _run(self.packets.insert(_packet(-90, 3)))
        _run(self.packets.insert(_packet(-50, 5, protocol=Protocol.MESHCORE)))
        _run(self.packets.insert(_packet(-40, 5, packet_type=PacketType.ROUTING)))
        res = self.client.get(f"/api/messages/{self._receive()}/packet")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["hop_count"], 2)
        self.assertEqual(res.json()["signal"]["rssi"], -90)

    def test_lists_nodes_that_could_be_the_last_relay(self):
        _run(NodeRepository(self.db).upsert(Node(
            node_id="7d8b9804", protocol="meshtastic", long_name="Roof")))
        _run(self.packets.insert(_packet(-90, 3, relay_node=4)))
        res = self.client.get(f"/api/messages/{self._receive()}/packet")
        self.assertEqual(res.json()["relay_names"], ["Roof"])

    def test_404_when_packet_was_cleaned_up(self):
        res = self.client.get(f"/api/messages/{self._receive()}/packet")
        self.assertEqual(res.status_code, 404)
        self.assertIn("no longer stored", res.json()["detail"])

    def test_404_for_sent_and_missing_messages(self):
        sent = _run(self.messages.save_sent(
            "hi", "7d8b98a9", "Ann", "meshtastic", packet_id="abc"))
        _run(self.packets.insert(_packet(-90, 3)))
        for row_id in (sent, 999):
            self.assertEqual(
                self.client.get(f"/api/messages/{row_id}/packet").status_code, 404)


if __name__ == "__main__":
    unittest.main()
