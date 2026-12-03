"""Tools exposed to the matching agent.

Every tool only sees the already hard-filtered candidate sets for this run, so
the model can never pull an arbitrary unit or leak a student's contact data.
"""

from __future__ import annotations

from typing import Any

from app.services.matching.schemas import (
    RoommateCandidate,
    StudentProfileView,
    UnitCandidate,
)
from app.services.matching.scoring import (
    normalize_amenity,
    rank_roommates,
    rank_units,
)

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_units",
            "description": (
                "Filter the candidate units for this student. Only returns units that "
                "already passed the hard filters. Results contain no agent contact data."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "max_rent_sen": {
                        "type": "integer",
                        "description": "Maximum monthly rent in sen",
                    },
                    "area": {"type": "string", "description": "Area name, case-insensitive"},
                    "amenities": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Amenities the unit must include",
                    },
                    "gender_policy": {
                        "type": "string",
                        "enum": ["any", "female", "male"],
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 8, "default": 5},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_roommates",
            "description": (
                "Filter candidate roommates for this student. Only safe lifestyle data is "
                "returned; never phone, email or other contact details."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "budget_max_sen": {
                        "type": "integer",
                        "description": "Maximum room budget in sen",
                    },
                    "sleep": {"type": "string", "description": "e.g. early, late, flexible"},
                    "smoking": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_unit",
            "description": "Get the full safe details of one candidate unit by id.",
            "parameters": {
                "type": "object",
                "properties": {"unit_id": {"type": "string"}},
                "required": ["unit_id"],
            },
        },
    },
]


class MatchTools:
    """Tools the LLM may call, scoped to this run's candidates."""
    def __init__(
        self,
        profile: StudentProfileView,
        units: list[UnitCandidate],
        roommates: list[RoommateCandidate],
    ) -> None:
        """Store the profile and candidate sets for tool calls."""
        self.profile = profile
        self.units = units
        self.roommates = roommates
        self._by_unit = {u.unit_id: u for u in units}

    def search_units(
        self,
        max_rent_sen: int | None = None,
        area: str | None = None,
        amenities: list[str] | None = None,
        gender_policy: str | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:
        """Search the run's candidate units with simple filters."""
        limit = max(1, min(limit, 8))
        wanted = {normalize_amenity(a) for a in (amenities or []) if a.strip()}
        rows = []
        for unit in self.units:
            if max_rent_sen is not None and unit.rent_sen > max_rent_sen:
                continue
            if area and area.strip().lower() not in unit.area.lower():
                continue
            if gender_policy and unit.gender_policy not in (gender_policy, "any"):
                continue
            have = {normalize_amenity(a) for a in unit.amenities}
            if wanted and not wanted.issubset(have):
                continue
            rows.append(unit)
        ranked = rank_units(self.profile, rows, limit)
        return {"count": len(ranked), "units": [u.public() for u in ranked]}

    def search_roommates(
        self,
        budget_max_sen: int | None = None,
        sleep: str | None = None,
        smoking: bool | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:
        """Search the run's candidate roommates with simple filters."""
        limit = max(1, min(limit, 10))
        rows = []
        for roommate in self.roommates:
            if budget_max_sen is not None and roommate.budget_min_sen > budget_max_sen:
                continue
            if sleep and (roommate.prefs.sleep or "").lower() != sleep.lower():
                continue
            if smoking is not None and roommate.prefs.smoking is not smoking:
                continue
            rows.append(roommate)
        ranked = rank_roommates(self.profile, rows, limit)
        return {"count": len(ranked), "roommates": [r.public() for r in ranked]}

    def get_unit(self, unit_id: str) -> dict[str, Any]:
        """Return one candidate unit by id."""
        unit = self._by_unit.get(unit_id)
        if unit is None:
            return {"error": "unknown unit_id"}
        return {"unit": unit.public()}

    def run(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a tool call by name."""
        if name == "search_units":
            return self.search_units(**arguments)
        if name == "search_roommates":
            return self.search_roommates(**arguments)
        if name == "get_unit":
            return self.get_unit(**arguments)
        return {"error": f"unknown tool: {name}"}
