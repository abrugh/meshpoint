"""Tests for hop count and distance on chat messages."""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from src.api.message_path_info import MessagePathInfo, packet_hops
from src.config import AppConfig
from src.models.node import Node
from src.models.packet import Packet, PacketType, Protocol, SignalMetrics
from src.storage.database import DatabaseManager
from src.storage.node_repository import NodeRepository
from src.storage.packet_repository import PacketRepository


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _packet(rssi: float = -90, **overrides) -> Packet:
    values = dict(
        packet_id="abc", source_id="7d8b98a9", destination_id="ffffffff",
        protocol=Protocol.MESHTASTIC, packet_type=PacketType.TEXT,
        hop_limit=3, hop_start=5, decoded_payload={"text": "hi"},
        signal=SignalMetrics(906.875, 11, 250.0, rssi=rssi, snr=1.0),
    )
    return Packet(**{**values, **overrides})


class TestPacketHops(unittest.TestCase):
    def test_meshtastic(self):
        self.assertEqual(packet_hops(_packet()), 2)
        self.assertEqual(packet_hops(_packet(hop_limit=5)), 0)
        self.assertIsNone(packet_hops(_packet(hop_start=0, hop_limit=0)))
        self.assertIsNone(packet_hops(_packet(hop_start=3, hop_limit=7)))

    def test_meshcore(self):
        for payload, expected in (({"meshcore_hops": 4}, 4), ({}, None), (None, None),
                                  ({"meshcore_hops": 255}, None)):
            packet = _packet(protocol=Protocol.MESHCORE, decoded_payload=payload)
            self.assertEqual(packet_hops(packet), expected)


class TestMessagePathInfo(unittest.TestCase):
    def setUp(self) -> None:
        self.db = DatabaseManager(":memory:")
        _run(self.db.connect())
        self.nodes = NodeRepository(self.db)
        self.packets = PacketRepository(self.db)
        self.config = AppConfig()
        self.config.device.latitude = 40.0
        self.config.device.longitude = -105.0
        self.info = MessagePathInfo(self.packets, self.nodes, self.config)

    def tearDown(self) -> None:
        _run(self.db.disconnect())

    def _add(self, **overrides) -> dict:
        message = {"direction": "received", "packet_id": "abc",
                   "protocol": "meshtastic", **overrides}
        _run(self.info.add_to([message]))
        return message

    def _place(self, latitude: float, longitude: float) -> None:
        _run(self.nodes.upsert(Node(
            node_id="7d8b98a9", protocol="meshtastic",
            latitude=latitude, longitude=longitude)))

    def test_hops_follow_the_strongest_copy(self):
        _run(self.packets.insert(_packet(-110, hop_limit=0)))
        _run(self.packets.insert(_packet(-80, hop_limit=4)))
        self.assertEqual(self._add()["hops"], 1)

    def test_distance_in_km(self):
        _run(self.packets.insert(_packet()))
        self._place(41.0, -105.0)
        self.assertAlmostEqual(self._add()["distance_km"], 111.2, delta=0.5)

    def test_unusable_positions_have_no_distance(self):
        _run(self.packets.insert(_packet()))
        self.assertNotIn("distance_km", self._add())
        for position in ((0, 0), (-40.0, 75.0)):
            self._place(*position)
            self.assertNotIn("distance_km", self._add())
        self._place(41.0, -105.0)
        self.config.device.latitude = None
        self.assertNotIn("distance_km", self._add())

    def test_sent_missing_and_other_protocol_are_untouched(self):
        _run(self.packets.insert(_packet()))
        for overrides in ({"direction": "sent"}, {"packet_id": "gone"},
                          {"packet_id": ""}, {"protocol": "meshcore"}):
            self.assertNotIn("hops", self._add(**overrides))

    def test_failed_lookup_keeps_the_message(self):
        with patch.object(self.packets, "get_text_packets", side_effect=OSError), \
                self.assertLogs("src.api.message_path_info", "WARNING"):
            self.assertEqual(self._add()["packet_id"], "abc")

    def test_many_messages(self):
        _run(self.packets.insert(_packet()))
        messages = [{"direction": "received", "packet_id": str(i),
                     "protocol": "meshtastic"} for i in range(1200)]
        messages.append({**messages[0], "packet_id": "abc"})
        _run(self.info.add_to(messages))
        self.assertEqual([m["hops"] for m in messages if "hops" in m], [2])


if __name__ == "__main__":
    unittest.main()
