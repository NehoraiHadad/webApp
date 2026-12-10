import heapq
import re
from collections import defaultdict
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Tuple


class InterfaceType(Enum):
    RJ = "RJ"
    MM = "MM"  # Multi-mode fiber
    SM = "SM"  # Single-mode fiber


class ClassificationType(Enum):
    RED = "RED"
    BLACK = "BLACK"


@dataclass
class Location:
    rack: str  # E.g., "A01-C02"
    u_position: str

    def __str__(self):
        return f"{self.rack}-{self.u_position}"

    def get_rack_identifier(self) -> str:
        """Returns the rack identifier without U position"""
        return f"{self.rack}"

    def get_spine_and_cabinet(self) -> Tuple[str, int]:
        """Extracts the spine (XX) and cabinet number (YY) from the rack name."""
        rack_parts = self.rack.split("-")
        if len(rack_parts) == 2:
            spine = rack_parts[0]
            cabinet = int(rack_parts[1][1:])
            return spine, cabinet
        return "", 0


@dataclass
class Panel:
    id: str
    room: str
    location: Location
    interface_type: InterfaceType
    status: bool
    how_many_ports_remain: int
    classification: ClassificationType
    destination: str
    revision: str = ""

    def is_available(self) -> bool:
        return self.how_many_ports_remain > 0 and self.status


class RouteConstraints:
    def __init__(
        self,
        interface_type: Optional[InterfaceType] = None,
        min_free_ports: int = 1,
        classification: Optional[ClassificationType] = None,
        max_hops: Optional[int] = None,
        preferred_rooms: Optional[List[str]] = None,
    ):
        self.interface_type = interface_type
        self.min_free_ports = min_free_ports
        self.classification = classification
        self.max_hops = max_hops
        self.preferred_rooms = set(preferred_rooms) if preferred_rooms else None


def neighbor_racks(destination):
    adjacent = [(destination, 0)]
    match = re.fullmatch(r"(.+?-C)(\d+)", destination, re.I)
    if match:
        prefix, digits = match.groups()
        for distance in range(1, 5):
            for sign in (-1, 1):
                number = int(digits) + sign * distance
                if number >= 0:
                    adjacent.append((f"{prefix}{number:0{len(digits)}d}", distance))
    return adjacent


class DataCenterMap:
    def __init__(self):
        self.panels = {}
        self.racks = defaultdict(list)

    def add_panel(self, panel):
        key = (panel.id, panel.destination)
        self.panels[key] = panel
        self.racks[panel.room, panel.location.rack].append(key)

    def neighbors(self, panel):
        for rack, distance in neighbor_racks(panel.destination):
            for neighbor in self.racks.get((panel.room, rack), ()):
                yield neighbor, distance

    def find_all_routes(self, start, end, constraints, start_room=None, end_room=None):
        starters = [
            p
            for p in self.panels.values()
            if p.location.rack == start and (start_room is None or p.room == start_room)
        ]
        if start_room is None and len({p.room for p in starters}) > 1:
            raise ValueError("Choose a room for the start rack")

        def eligible(p):
            return (
                p.status
                and p.interface_type == constraints.interface_type
                and p.how_many_ports_remain >= constraints.min_free_ports
                and (
                    not constraints.classification
                    or p.classification in (None, constraints.classification)
                )
            )

        def preference(p):
            return int(
                bool(constraints.preferred_rooms)
                and p.room not in constraints.preferred_rooms
            )

        queue = [
            (0, preference(p), ((p.id, p.destination),))
            for p in starters
            if eligible(p)
        ]
        heapq.heapify(queue)
        results = []
        examined = 0
        while queue and len(results) < 20 and examined < 10000:
            cost, penalty, path = heapq.heappop(queue)
            examined += 1
            last = self.panels[path[-1]]
            if last.destination == end and (end_room is None or end_room == last.room):
                results.append(path)
                continue
            if len(path) >= constraints.max_hops:
                continue
            physical_ids = {panel_id for panel_id, _ in path}
            classifications = {self.panels[node].classification for node in path} - {
                None
            }
            for key, distance in self.neighbors(last):
                p = self.panels[key]
                if (
                    p.id in physical_ids
                    or not eligible(p)
                    or (
                        classifications
                        and p.classification
                        and p.classification not in classifications
                    )
                ):
                    continue
                heapq.heappush(
                    queue, (cost + 1 + distance, penalty + preference(p), path + (key,))
                )
        return results
