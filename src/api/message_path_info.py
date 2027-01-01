"""Adds hop count and sender distance to received chat messages."""

from __future__ import annotations

import logging
from typing import Any

from src.analytics.stats_reporter import (
    MAX_PLAUSIBLE_DISTANCE_MI,
    _haversine_mi,
    _is_real_position,
)
from src.config import AppConfig
from src.models.packet import Packet, Protocol
from src.storage.node_repository import NodeRepository
from src.storage.packet_repository import PacketRepository

logger = logging.getLogger(__name__)

_KM_PER_MI = 1.609344


def packet_hops(packet: Packet) -> int | None:
    """Hops taken, or None when the packet does not say."""
    if packet.protocol == Protocol.MESHCORE:
        hops = (packet.decoded_payload or {}).get("meshcore_hops")
        return hops if isinstance(hops, int) and 0 <= hops <= 63 else None
    if packet.hop_start > 0 and 0 <= packet.hop_limit <= packet.hop_start:
        return packet.hop_start - packet.hop_limit
    return None


class MessagePathInfo:
    def __init__(
        self,
        packet_repo: PacketRepository,
        node_repo: NodeRepository,
        config: AppConfig,
    ):
        self._packet_repo = packet_repo
        self._node_repo = node_repo
        self._config = config

    async def add_to(self, messages: list[dict[str, Any]]) -> None:
        """Set ``hops`` and ``distance_km`` in place where they are known.

        Distance uses the sender's last shared position, so it can be
        approximate or out of date. A failed lookup only loses these extras,
        never the message itself.
        """
        try:
            await self._add_to(messages)
        except Exception:
            logger.warning("Could not add hops and distance", exc_info=True)

    async def _add_to(self, messages: list[dict[str, Any]]) -> None:
        received = [
            m for m in messages
            if m.get("direction") != "sent" and m.get("packet_id")
        ]
        packets = await self._packet_repo.get_text_packets(
            [m["packet_id"] for m in received]
        )
        distances: dict[str, float | None] = {}
        for message in received:
            packet = packets.get((message["packet_id"], message.get("protocol")))
            if packet is None:
                continue
            hops = packet_hops(packet)
            if hops is not None:
                message["hops"] = hops
            sender = packet.source_id
            if sender not in distances:
                distances[sender] = await self._distance_km(sender)
            if distances[sender] is not None:
                message["distance_km"] = distances[sender]

    async def _distance_km(self, node_id: str) -> float | None:
        device = self._config.device
        if not node_id or device.latitude is None or device.longitude is None:
            return None
        node = await self._node_repo.get_by_id(node_id)
        if node is None or node.latitude is None or node.longitude is None:
            return None
        if not (
            _is_real_position(device.latitude, device.longitude)
            and _is_real_position(node.latitude, node.longitude)
        ):
            return None
        miles = _haversine_mi(
            device.latitude, device.longitude, node.latitude, node.longitude
        )
        if miles > MAX_PLAUSIBLE_DISTANCE_MI:
            return None
        return round(miles * _KM_PER_MI, 2)
