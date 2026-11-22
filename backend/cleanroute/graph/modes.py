"""Travel modes, access rules and the static speed model.

Everything here is an *assumption* about Hanoi traffic rules and speeds. It is
kept in one file so the team can review it line by line and so every change
shows up in one diff. Bump RULES_VERSION whenever behaviour changes; the value
is stored in the built graph metadata.

Sources of the defaults
-----------------------
* Access: OSM tagging conventions (wiki "OSM tags for routing/Access
  restrictions", Vietnam section) plus local rules: motorcycles, bicycles and
  pedestrians are not allowed on expressways (``highway=motorway``); elevated
  ring roads are normally tagged ``motorcycle=no`` in OSM and we rely on that
  tag rather than hard-coding road names.
* E-bike: an "xe dap dien" (electric bicycle) is treated like a bicycle for
  access and one-way exceptions. An ``electric_bicycle=*`` tag, if present,
  overrides the bicycle tag.
* Speeds: mean free-flow-in-the-city speeds, deliberately below speed limits.
  There is NO live traffic. These numbers should be calibrated (e.g. against
  GPS traces or a routing API sample) before any claim about travel time is
  made.
"""
from __future__ import annotations

from enum import IntEnum

RULES_VERSION = "2026.11-r1"


class Mode(IntEnum):
    MOTORCYCLE = 0
    EBIKE = 1
    BICYCLE = 2
    WALK = 3

    @property
    def key(self) -> str:
        return MODE_KEYS[self]

    @property
    def bit(self) -> int:
        return 1 << int(self)

    @property
    def is_vehicle(self) -> bool:
        return self != Mode.WALK

    @classmethod
    def parse(cls, value: str) -> "Mode":
        try:
            return MODE_BY_KEY[value.strip().lower().replace("-", "_")]
        except KeyError as exc:
            raise ValueError(f"unknown travel mode: {value!r}") from exc


MODE_KEYS = {Mode.MOTORCYCLE: "motorcycle", Mode.EBIKE: "ebike", Mode.BICYCLE: "bicycle", Mode.WALK: "walk"}
MODE_BY_KEY = {v: k for k, v in MODE_KEYS.items()}
MODE_BY_KEY.update({"e_bike": Mode.EBIKE, "walking": Mode.WALK, "foot": Mode.WALK, "motorbike": Mode.MOTORCYCLE})
ALL_MODES = tuple(Mode)

# ---------------------------------------------------------------------------
# Road classes
# ---------------------------------------------------------------------------
# Index in this tuple is stored per edge (uint8) in the built graph.
HIGHWAY_CLASSES = (
    "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified",
    "residential", "living_street", "service", "road", "track", "pedestrian",
    "footway", "path", "cycleway", "steps", "corridor", "bridleway",
)
HIGHWAY_INDEX = {name: i for i, name in enumerate(HIGHWAY_CLASSES)}

# Default access per class: (motorcycle, ebike, bicycle, walk)
_Y, _N = True, False
DEFAULT_ACCESS: dict[str, tuple[bool, bool, bool, bool]] = {
    "motorway": (_N, _N, _N, _N),
    "trunk": (_Y, _Y, _Y, _Y),
    "primary": (_Y, _Y, _Y, _Y),
    "secondary": (_Y, _Y, _Y, _Y),
    "tertiary": (_Y, _Y, _Y, _Y),
    "unclassified": (_Y, _Y, _Y, _Y),
    "residential": (_Y, _Y, _Y, _Y),
    "living_street": (_Y, _Y, _Y, _Y),
    "service": (_Y, _Y, _Y, _Y),
    "road": (_Y, _Y, _Y, _Y),
    "track": (_Y, _Y, _Y, _Y),
    "pedestrian": (_N, _N, _N, _Y),
    "footway": (_N, _N, _N, _Y),
    "path": (_N, _Y, _Y, _Y),
    "cycleway": (_N, _Y, _Y, _Y),
    "steps": (_N, _N, _N, _Y),
    "corridor": (_N, _N, _N, _Y),
    "bridleway": (_N, _N, _N, _Y),
}

# Mean speeds in km/h per class: (motorcycle, ebike, bicycle, walk).
# None = use the mode's generic speed for that class if access is granted by tag.
SPEED_KMH: dict[str, tuple[float, float, float, float]] = {
    "motorway": (0, 0, 0, 0),
    "trunk": (32, 22, 15, 4.8),
    "primary": (27, 21, 14, 4.8),
    "secondary": (25, 20, 14, 4.8),
    "tertiary": (22, 19, 13, 4.8),
    "unclassified": (20, 18, 13, 4.8),
    "residential": (18, 17, 12, 4.8),
    "living_street": (12, 12, 10, 4.8),
    "service": (12, 12, 10, 4.8),
    "road": (18, 17, 12, 4.8),
    "track": (10, 10, 9, 4.5),
    "pedestrian": (8, 8, 8, 4.8),
    "footway": (8, 8, 8, 4.8),
    "path": (8, 12, 11, 4.5),
    "cycleway": (8, 18, 15, 4.8),
    "steps": (0, 0, 0, 2.0),
    "corridor": (0, 0, 0, 4.5),
    "bridleway": (0, 0, 0, 4.5),
}
MODE_SPEED_CAP_KMH = {Mode.MOTORCYCLE: 40.0, Mode.EBIKE: 25.0, Mode.BICYCLE: 18.0, Mode.WALK: 5.0}
# A posted maxspeed is a limit, not a typical speed: use at most this share of it.
MAXSPEED_FACTOR = 0.75
# Delay added when passing a node tagged as traffic signals (seconds).
SIGNAL_DELAY_S = {Mode.MOTORCYCLE: 20.0, Mode.EBIKE: 20.0, Mode.BICYCLE: 20.0, Mode.WALK: 15.0}

YES_VALUES = {"yes", "designated", "permissive", "destination", "customers", "delivery", "official", "discouraged"}
NO_VALUES = {"no", "private", "agricultural", "forestry", "use_sidepath", "emergency"}

# Tag hierarchy per mode, most generic first. The last tag present wins.
ACCESS_HIERARCHY = {
    Mode.MOTORCYCLE: ("access", "vehicle", "motor_vehicle", "motorcycle"),
    Mode.EBIKE: ("access", "vehicle", "bicycle", "electric_bicycle"),
    Mode.BICYCLE: ("access", "vehicle", "bicycle"),
    Mode.WALK: ("access", "foot"),
}
ONEWAY_OVERRIDE_KEYS = {
    Mode.MOTORCYCLE: ("oneway:motorcycle", "oneway:motor_vehicle"),
    Mode.EBIKE: ("oneway:bicycle", "oneway:electric_bicycle"),
    Mode.BICYCLE: ("oneway:bicycle",),
    Mode.WALK: ("oneway:foot",),
}
RESTRICTION_EXCEPT_KEYS = {Mode.MOTORCYCLE: "motorcycle", Mode.EBIKE: "bicycle", Mode.BICYCLE: "bicycle", Mode.WALK: "foot"}

SKIP_HIGHWAY = {"proposed", "construction", "abandoned", "platform", "raceway", "bus_guideway", "elevator", "via_ferrata", "escape", "busway"}


def base_class(highway: str | None) -> str | None:
    if not highway or highway in SKIP_HIGHWAY:
        return None
    hw = highway[:-5] if highway.endswith("_link") else highway
    return hw if hw in HIGHWAY_INDEX else None


def _tag_access(tags: dict[str, str], mode: Mode, default: bool) -> bool:
    allowed = default
    for key in ACCESS_HIERARCHY[mode]:
        value = tags.get(key)
        if value is None:
            continue
        value = value.split(";")[0].strip()
        if value in YES_VALUES:
            allowed = True
        elif value in NO_VALUES:
            allowed = False
    return allowed


def _oneway_value(tags: dict[str, str]) -> int:
    """+1 forward only, -1 backward only, 0 both directions."""
    v = (tags.get("oneway") or "").strip().lower()
    if v in {"yes", "true", "1"}:
        return 1
    if v in {"-1", "reverse"}:
        return -1
    if v == "no":
        return 0
    if tags.get("junction") in {"roundabout", "circular"}:
        return 1
    if tags.get("highway") in {"motorway", "motorway_link"}:
        return 1
    return 0


def directional_access(tags: dict[str, str]) -> dict[Mode, tuple[bool, bool]] | None:
    """Return {mode: (forward_allowed, backward_allowed)} for an OSM way.

    Returns None when the way is not part of the routable network at all.
    """
    cls = base_class(tags.get("highway"))
    if cls is None:
        return None
    if tags.get("area") == "yes" and cls not in {"pedestrian", "footway"}:
        return None
    defaults = DEFAULT_ACCESS[cls]
    motorroad = tags.get("motorroad") == "yes"
    oneway = _oneway_value(tags)
    contraflow_cycle = (tags.get("cycleway") or "").startswith("opposite") or tags.get("cycleway:left") == "opposite_lane"
    result: dict[Mode, tuple[bool, bool]] = {}
    for mode in ALL_MODES:
        default = defaults[int(mode)]
        if motorroad and mode != Mode.MOTORCYCLE:
            default = False
        allowed = _tag_access(tags, mode, default)
        if not allowed:
            result[mode] = (False, False)
            continue
        if mode == Mode.WALK:
            direction = 0  # pedestrians ignore one-way rules
        else:
            direction = oneway
        for key in ONEWAY_OVERRIDE_KEYS[mode]:
            ov = tags.get(key)
            if ov == "no":
                direction = 0
            elif ov in {"yes", "1"}:
                direction = 1
            elif ov == "-1":
                direction = -1
        if mode in (Mode.BICYCLE, Mode.EBIKE) and contraflow_cycle:
            direction = 0
        result[mode] = (direction >= 0, direction <= 0)
    return result


def parse_maxspeed(value: str | None) -> float | None:
    if not value:
        return None
    v = value.strip().lower()
    try:
        if v.endswith("mph"):
            return float(v[:-3].strip()) * 1.609
        return float(v.split()[0])
    except ValueError:
        return None


def speed_kmh(tags: dict[str, str], mode: Mode) -> float:
    cls = base_class(tags.get("highway")) or "road"
    s = SPEED_KMH[cls][int(mode)]
    if s <= 0:  # access granted by an explicit tag on an unusual class
        s = SPEED_KMH["living_street"][int(mode)]
    if tags.get("highway", "").endswith("_link"):
        s *= 0.9
    ms = parse_maxspeed(tags.get("maxspeed"))
    if ms and mode != Mode.WALK:
        s = min(s, ms * MAXSPEED_FACTOR)
    return max(1.0, min(s, MODE_SPEED_CAP_KMH[mode]))


def restriction_modes(rel_tags: dict[str, str]) -> tuple[str | None, int]:
    """Parse a turn restriction relation. Returns (kind, mode_bitmask).

    kind is "no" or "only" (None if not a supported restriction).
    Pedestrians are never bound by turn restrictions.
    """
    value = rel_tags.get("restriction")
    modes = [Mode.MOTORCYCLE, Mode.EBIKE, Mode.BICYCLE]
    if value is None:
        for mode, key in ((Mode.MOTORCYCLE, "motorcycle"), (Mode.BICYCLE, "bicycle")):
            mv = rel_tags.get(f"restriction:{key}")
            if mv:
                value = mv
                modes = [mode] if mode == Mode.MOTORCYCLE else [Mode.BICYCLE, Mode.EBIKE]
                break
    if value is None:
        return None, 0
    if value.startswith("no_"):
        kind = "no"
    elif value.startswith("only_"):
        kind = "only"
    else:
        return None, 0
    excepted = {e.strip() for e in (rel_tags.get("except") or "").split(";") if e.strip()}
    mask = 0
    for m in modes:
        if RESTRICTION_EXCEPT_KEYS[m] in excepted:
            continue
        mask |= m.bit
    return kind, mask
