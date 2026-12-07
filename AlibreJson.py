import json
from sys import stdout
from typing import Any, Dict, List, Union
import math
from geometry import Arc, CCW, CW, Line
import re
from typing import Any

_SHORT_NUM_ARRAY = re.compile(
    r"\[\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?:\s*,\s*-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?){1,3})\s*\]"
)
_NEWLINE_IN_ARRAY = re.compile(r",\r?\n\s+(?=-?\d)")

def jsonPretty(data: Any, indent: int = 2) -> str:
    """Formats a Python dict/list as indented JSON while keeping 2D/3D/4D coordinate arrays on one line."""
    raw = json.dumps(data, indent=indent)
    compact = _SHORT_NUM_ARRAY.sub(r"[\1]", raw)
    return _NEWLINE_IN_ARRAY.sub(", ", compact)

def jsonToInternal(source: Union[str, List[Dict[str, Any]]]) -> list[Line | Arc]:
    """
    Iterates through Alibre selection JSON (file path, JSON string, or parsed list)
    and populates your internal CAM geometry format.
    """
    l: list[Line | Arc] = []
    # 1. Load data from a file path, raw JSON string, or already-parsed list
    faces = None
    jsonDict = None
    if isinstance(source, list):
        faces = source
    elif source.lstrip().startswith("["):
        faces = json.loads(source)
    else:
        jsonDict = json.loads(source)
        faces = jsonDict["entities"]
        # with open(source, "r", encoding="utf-8") as f:
        #     faces = json.load(f)

    print(jsonPretty(jsonDict, indent=2))
    stdout.flush()

    # 2. Walk every selected FACE -> LOOP -> EDGE
    for face in faces:
        if face.get("type") != "FACE":
            continue

        face_label = face.get("ui_label", "")
        plane_origin = face.get("plane", {}).get("origin", [0.0, 0.0, 0.0])
        plane_normal = face.get("plane", {}).get("normal", [0.0, 0.0, 1.0])

        for loop in face.get("loops", []):
            loop_index = loop.get("loop_index", 0)
            is_outer = loop.get("is_outer", False)

            # Optional: Start a new contour / layer / loop in your internal structure
            # internal_loop = create_internal_loop(loop_index, is_outer)

            for edge in loop.get("edges", []):
                edge_type = edge.get("type", "").upper()
                edge_label = edge.get("ui_label", "")
                depth_tiers = edge.get("depth_tiers", [])
                max_depth_mm = max((t.get("max_depth_mm", 0.0) for t in depth_tiers), default=0.0)

                if edge_type == "LINE":
                    p1 = edge["p1"]  # [x, y, z] in mm
                    p2 = edge["p2"]  # [x, y, z] in mm

                    # TODO: Create LINE in your internal format
                    # add_internal_line(p1, p2, is_outer=is_outer, max_depth=max_depth_mm)
                    tmpLine = Line(p1[0:2], p2[0:2], e=edge_label)
                    l.append(tmpLine)

                    pass

                elif edge_type == "ARC":
                    p1 = edge["p1"]          # Start point [x, y, z] in mm
                    p2 = edge["p2"]          # End point [x, y, z] in mm
                    center = edge["c"]       # Arc center [x, y, z] in mm
                    radius = edge["radius"]  # Radius in mm
                    normal = edge.get("normal", [0.0, 0.0, 1.0])
                    is_reversed = edge.get("is_reversed", False)

                    # TODO: Create ARC in your internal format
                    # add_internal_arc(center, radius, p1, p2, normal=normal, is_reversed=is_reversed,
                    #                  is_outer=is_outer, max_depth=max_depth_mm)
                    tmpArc = Arc(center[0:2], radius, p1[0:2], p2[0:2], e=edge_label,
                                 direction=is_reversed)
                    l.append(tmpArc)
                    pass

                elif edge_type == "CIRCLE":
                    center = edge["center"]  # Circle center [x, y, z] in mm
                    radius = edge["radius"]  # Radius in mm
                    normal = edge.get("normal", [0.0, 0.0, 1.0])

                    # TODO: Create CIRCLE (or two 180-degree ARCs) in your internal format
                    # add_internal_circle(center, radius, normal=normal,
                    #                     is_outer=is_outer, max_depth=max_depth_mm)
                    circleArcs = splitArcIntoQuadrants(center, radius, True)
                    print(circleArcs)
                    try:
                        for arc in circleArcs:
                            a = Arc(arc["center"][0:2], arc["radius"], arc["p1"][0:2], arc["p2"][0:2],
                                    e=edge_label, direction=CCW if (arc["direction"] == "CCW") else CW)
                            l.append(a)
                    except Exception as e:
                        print(e)

        for x in l:
            x.prt()
    return l

def splitArcIntoQuadrants(center: List[float],
                          radius: float,
                          is_ccw: bool,
                          p1: List[float] | None = None,
                          p2: List[float] | None = None,
                          ) -> List[Dict[str, Any]]:
    """
    Splits a full CIRCLE (p1/p2=None) or partial ARC into sub-arcs that never cross
    a cardinal axis (0, 90, 180, 270 deg). Each returned dict has:
    {"p1": [x, y, z], "p2": [x, y, z], "center": [cx, cy, cz], "radius": r, "direction": "CCW"|"CW"}
    """
    cx, cy, cz = center[0], center[1], center[2]
    direction = "CCW" if is_ccw else "CW"
    eps = 1e-7

    # Cardinal angles in radians [0, pi/2, pi, 3*pi/2]
    cardinals = [0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi]

    def pt_at(theta: float) -> List[float]:
        return [
            round(cx + radius * math.cos(theta), 6),
            round(cy + radius * math.sin(theta), 6),
            round(cz, 6),
        ]

    # Full 360-degree CIRCLE -> 4 exact quadrant arcs
    if p1 is None or p2 is None:
        angles = [0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi, 2.0 * math.pi]
        if not is_ccw:
            angles.reverse()
        return [
            {
                "p1": pt_at(angles[i]),
                "p2": pt_at(angles[i + 1]),
                "center": [cx, cy, cz],
                "radius": radius,
                "direction": direction,
            }
            for i in range(4)
        ]

    # Partial ARC -> find start/end angles in [0, 2*pi)
    a1 = math.atan2(p1[1] - cy, p1[0] - cx) % (2.0 * math.pi)
    a2 = math.atan2(p2[1] - cy, p2[0] - cx) % (2.0 * math.pi)

    if is_ccw:
        sweep = (a2 - a1) % (2.0 * math.pi)
        if sweep < eps:
            sweep = 2.0 * math.pi
        splits = [a1]
        for c in cardinals:
            delta = (c - a1) % (2.0 * math.pi)
            if eps < delta < sweep - eps:
                splits.append(c)
        splits.append(a1 + sweep)
    else:
        sweep = (a1 - a2) % (2.0 * math.pi)
        if sweep < eps:
            sweep = 2.0 * math.pi
        splits = [a1]
        for c in cardinals:
            delta = (a1 - c) % (2.0 * math.pi)
            if eps < delta < sweep - eps:
                splits.append(c)
        splits.append(a1 - sweep)

    # Sort intermediate split angles along the sweep direction
    if is_ccw:
        splits = [splits[0]] + sorted(splits[1:-1], key=lambda a: (a - a1) % (2.0 * math.pi)) + [splits[-1]]
    else:
        splits = [splits[0]] + sorted(splits[1:-1], key=lambda a: (a1 - a) % (2.0 * math.pi)) + [splits[-1]]

    sub_arcs = []
    for i in range(len(splits) - 1):
        start_pt = p1 if i == 0 else pt_at(splits[i])
        end_pt = p2 if i == len(splits) - 2 else pt_at(splits[i + 1])
        sub_arcs.append({
            "p1": start_pt,
            "p2": end_pt,
            "center": [cx, cy, cz],
            "radius": radius,
            "direction": direction,
        })
    return sub_arcs
