"""Adds hop count, last relay and sender distance to received chat messages."""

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


def _was_relayed(packet: Packet) -> bool:
    """Whether the packet names a radio relay other than its sender."""
    return bool(
        packet.protocol == Protocol.MESHTASTIC
        and packet.relay_node
        and packet_hops(packet)
        and not packet.via_mqtt
    )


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
        """Set ``hops``, ``via`` and ``distance_km`` in place where known.

        ``via`` names the last relay, only when a single node fits.

        Distance uses the sender's last shared position, so it can be
        approximate or out of date. A failed lookup only loses these extras,
        never the message itself.
        """
        try:
            await self._add_to(messages)
        except Exception:
            logger.warning("Could not add message path details", exc_info=True)

    async def _add_to(self, messages: list[dict[str, Any]]) -> None:
        received = [
            m for m in messages
            if m.get("direction") != "sent" and m.get("packet_id")
        ]
        packets = await self._packet_repo.get_text_packets(
            [m["packet_id"] for m in received]
        )
        distances: dict[str, float | None] = {}
        relays: dict[tuple[int, str], list[str]] = {}
        for message in received:
            packet = packets.get((message["packet_id"], message.get("protocol")))
            if packet is None:
                continue
            hops = packet_hops(packet)
            if hops is not None:
                message["hops"] = hops
            sender = packet.source_id
            if _was_relayed(packet):
                relay = (packet.relay_node, sender)
                if relay not in relays:
                    relays[relay] = await self.relay_names(packet)
                if len(relays[relay]) == 1:
                    message["via"] = relays[relay][0]
            if sender not in distances:
                distances[sender] = await self._distance_km(sender)
            if distances[sender] is not None:
                message["distance_km"] = distances[sender]

    async def relay_names(self, packet: Packet) -> list[str]:
        """Names of the nodes that could have relayed this copy to us last."""
        if not _was_relayed(packet):
            return []
        nodes = await self._node_repo.get_relay_candidates(
            packet.relay_node, packet.source_id
        )
        return [n.long_name or n.short_name or f"!{n.node_id}" for n in nodes]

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
