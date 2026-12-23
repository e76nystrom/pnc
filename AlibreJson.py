import json
from sys import stdout
from typing import Dict #  , List# , Union, Any

#from AlibrePanel import AlibreBridgeClient
# import math
from geometry import (Arc, CCW, Line, newPoint, orientation, oString,
                      Point, splitArcsNew) #, radians, CW
import re
from typing import Any
import copy
# import numpy as np
from hsmClearing1 import plan_hsm_pocket1, plot_hsm_pocket1
from shapely.geometry import Point as ShapelyPoint
import numpy as np

import math
from typing import List  # , Optional, Tuple
# import matplotlib.pyplot as plt
# from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point as ShapelyPoint, Polygon
from shapely.geometry import Point as ShapelyPoint, Polygon
# Revealed type is "nicegui.elements.pyplot.MatplotlibFigure"
import matplotlib.pyplot as plt

def toShapely(p: Point) -> ShapelyPoint:
    return ShapelyPoint(p.x, p.y)

from hsmClearing2 import hsmRun

def _format_inline(val: Any) -> str:
    """Renders primitives or small structures as compact single-line JSON."""
    return json.dumps(val, separators=(", ", ": "))

def _attach_closing(block: str, closer: str, max_len: int, fallback_pad: str) -> str:
    """Appends `closer` (e.g. ' }', ' ],') to the last line if it fits under max_len."""
    lines = block.split("\n")
    if len(lines[-1]) + len(closer) <= max_len:
        lines[-1] += closer
    else:
        lines.append(f"{fallback_pad}{closer.lstrip()}")
    return "\n".join(lines)

def jsonPretty(data: Any,
               max_len: int = 100,
               indent: int = 2,
               level: int = 0,
               indent_opening: bool = True,
               ) -> str:
    pad = " " * (indent * level)
    child_pad = " " * (indent * (level + 1))
    open_pad = pad if indent_opening else ""

    if isinstance(data, dict):
        if not data:
            return f"{open_pad}{{}}"

        lines: list[str] = []
        first_line_open = f"{open_pad}{{ "
        current_line = ""
        is_first_line = True

        def flush_current_line(add_trailing_comma: bool = False) -> None:
            nonlocal current_line, is_first_line
            if current_line:
                suffix = "," if add_trailing_comma else ""
                prefix = first_line_open if is_first_line else child_pad
                lines.append(f"{prefix}{current_line}{suffix}")
                current_line = ""
                is_first_line = False

        items = list(data.items())
        for idx, (k, v) in enumerate(items):
            is_last = idx == len(items) - 1
            key_prefix = f"{json.dumps(k)}: "
            extra_comma = 0 if is_last else 1
            active_pad = first_line_open if is_first_line else child_pad

            if isinstance(v, list):
                inline_arr = f"{key_prefix}{_format_inline(v)}"
                if not v or len(active_pad) + len(inline_arr) + extra_comma < max_len:
                    if not current_line:
                        current_line = inline_arr
                    elif len(active_pad) + len(current_line) + 2 + len(inline_arr) + extra_comma < max_len:
                        current_line += f", {inline_arr}"
                    else:
                        flush_current_line(add_trailing_comma=True)
                        current_line = inline_arr
                else:
                    flush_current_line(add_trailing_comma=True)
                    if is_first_line:
                        lines.append(f"{open_pad}{{")
                        is_first_line = False
                    arr_header = f"{child_pad}{key_prefix}["
                    arr_body = _format_array_elements(v, max_len, indent, level + 2)
                    combined = f"{arr_header}\n{arr_body}"
                    closing = " ]" if is_last else " ],"
                    lines.append(_attach_closing(combined, closing, max_len, child_pad))

            elif isinstance(v, dict):
                inline_dict = f"{key_prefix}{_format_inline(v)}"
                if not current_line and len(active_pad) + len(inline_dict) + extra_comma < max_len:
                    current_line = inline_dict
                elif current_line and len(active_pad) + len(current_line) + 2 + len(inline_dict) + extra_comma < max_len:
                    current_line += f", {inline_dict}"
                else:
                    flush_current_line(add_trailing_comma=True)
                    active_pad = first_line_open if is_first_line else child_pad
                    if len(active_pad) + len(inline_dict) + extra_comma < max_len:
                        current_line = inline_dict
                    else:
                        if is_first_line:
                            lines.append(f"{open_pad}{{")
                            is_first_line = False
                        nested = jsonPretty(
                            v, max_len=max_len, indent=indent, level=level + 1, indent_opening=False
                        )
                        combined = f"{child_pad}{key_prefix}{nested}"
                        lines.append(combined + ("" if is_last else ","))

            else:
                entry = f"{key_prefix}{_format_inline(v)}"
                if not current_line:
                    current_line = entry
                elif len(active_pad) + len(current_line) + 2 + len(entry) + extra_comma < max_len:
                    current_line += f", {entry}"
                else:
                    flush_current_line(add_trailing_comma=True)
                    current_line = entry

        flush_current_line(add_trailing_comma=False)
        if is_first_line:
            lines.append(f"{open_pad}{{}}")
        else:
            lines[-1] = _attach_closing(lines[-1], " }", max_len, pad)
        return "\n".join(lines)

    if isinstance(data, list):
        if not data:
            return f"{open_pad}[]"
        body = _format_array_elements(data, max_len, indent, level + 1)
        combined = f"{open_pad}[\n{body}"
        return _attach_closing(combined, " ]", max_len, pad)

    return f"{open_pad}{_format_inline(data)}"

def format_points_only(
    pretty_text: str,
    fmt: str = "%9.4f",
    per_line: int = 4,
    max_points: int | None = 6,
) -> str:
    # Matches only the "points": [ [x, y], ... ] block (single-line or multi-line)
    points_pattern = re.compile(
        r'("points"\s*:\s*)\[(?:\s*\[\s*-?\d+(?:\.\d+)?(?:e[+-]?\d+)?\s*,\s*-?\d+(?:\.\d+)?(?:e[+-]?\d+)?\s*]\s*,?)*\s*]',
        re.IGNORECASE,
    )

    pair_pattern = re.compile(
        r'\[\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*,\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*]',
        re.IGNORECASE,
    )

    def fmt_points_block(m: re.Match) -> str:
        prefix = m.group(1)
        line_start = pretty_text.rfind("\n", 0, m.start()) + 1
        base_indent = " " * (m.start() - line_start)
        inner_indent = base_indent + "  "

        pairs = pair_pattern.findall(m.group(0))
        if not pairs:
            return f"{prefix}[]"

        items = [f"[{fmt % float(x)}, {fmt % float(y)}]" for x, y in pairs]

        # Short arrays (like a 4-point rectangle) stay neatly on one line
        if len(items) <= per_line:
            return f"{prefix}[{', '.join(items)}]"

        if max_points is not None and len(items) > max_points and max_points >= 2:
            head_count = max_points - 1
            omitted = len(items) - max_points
            items = (
                items[:head_count]
                + [f"... ({omitted} more) ..."]
                + [items[-1]]
            )

        rows = [
            inner_indent + ", ".join(items[i : i + per_line])
            for i in range(0, len(items), per_line)
        ]
        return f"{prefix}[\n" + ",\n".join(rows) + f"\n{base_indent}]"

    return points_pattern.sub(fmt_points_block, pretty_text)

def _format_array_elements(
    items: list[Any],
    max_len: int,
    indent: int,
    level: int,
) -> str:
    elem_pad = " " * (indent * level)
    lines: list[str] = []
    current_line = ""

    def flush_line(add_trailing_comma: bool = False) -> None:
        nonlocal current_line
        if current_line:
            suffix = "," if add_trailing_comma else ""
            lines.append(f"{elem_pad}{current_line}{suffix}")
            current_line = ""

    for idx, item in enumerate(items):
        is_last = idx == len(items) - 1
        extra_comma = 0 if is_last else 1
        inline_item = _format_inline(item)

        if len(elem_pad) + len(inline_item) + extra_comma < max_len:
            if not current_line:
                current_line = inline_item
            elif len(elem_pad) + len(current_line) + 2 + len(inline_item) + extra_comma < max_len:
                current_line += f", {inline_item}"
            else:
                flush_line(add_trailing_comma=True)
                current_line = inline_item
        else:
            flush_line(add_trailing_comma=True)
            formatted_complex = jsonPretty(
                item, max_len=max_len, indent=indent, level=level, indent_opening=True
            )
            if not is_last:
                formatted_complex = _attach_closing(formatted_complex, ",", max_len, elem_pad)
            lines.append(formatted_complex)

    flush_line(add_trailing_comma=False)
    return "\n".join(lines)

def pprint_json(
    data: dict | list,
    fmt: str = "%7.2f",
    per_line: int = 4,
    max_points: int | None = 6,
) -> None:
    text = json.dumps(data, indent=2)

    # Collapse any 2D [x, y] or 3D [x, y, z] numeric list onto one aligned line
    coord_pattern = re.compile(
        r'\[\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*,\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)(?:\s*,\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?))?\s*]',
        re.IGNORECASE,
    )

    def fmt_coord(m: re.Match) -> str:
        vals = [fmt % float(g) for g in m.groups() if g is not None]
        return "[" + ", ".join(vals) + "]"

    text = coord_pattern.sub(fmt_coord, text)

    # Wrap and optionally truncate "points" arrays while keeping the final point
    points_pattern = re.compile(
        r'("points"\s*:\s*)\[(?:\s*\[[^]]+]\s*,?)*\s*]'
    )

    def fmt_points_block(m: re.Match) -> str:
        prefix = m.group(1)
        line_start = text.rfind("\n", 0, m.start()) + 1
        base_indent = " " * (m.start() - line_start)
        inner_indent = base_indent + "  "

        items = re.findall(r'\[[^]]+]', m.group(0))
        if not items:
            return f"{prefix}[]"

        if max_points is not None and len(items) > max_points and max_points >= 2:
            head_count = max_points - 1  # Keep at least the very last point
            omitted = len(items) - max_points
            items = (
                items[:head_count]
                + [f"... ({omitted} more) ..."]
                + [items[-1]]
            )

        rows = [
            inner_indent + ", ".join(items[i : i + per_line])
            for i in range(0, len(items), per_line)
        ]
        return f"{prefix}[\n" + ",\n".join(rows) + f"\n{base_indent}]"

    print(points_pattern.sub(fmt_points_block, text))

def dist_xy(a: list[float], b: list[float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])

def chain_loop(edges: list[dict], tol: float = 0.01) -> list[dict]:
    if not edges:
        return []

    remaining = [dict(e) for e in edges]
    ordered = [remaining.pop(0)]

    # If edge 0 doesn't connect at p2 to anything, flip edge 0 so traversal starts right
    if remaining and all(
        dist_xy(ordered[0]["p2"], e["p1"]) > tol and dist_xy(ordered[0]["p2"], e["p2"]) > tol
        for e in remaining
    ):
        ordered[0]["p1"], ordered[0]["p2"] = ordered[0]["p2"], ordered[0]["p1"]

    while remaining:
        cur_end = ordered[-1]["p2"]
        match_idx = None
        flip = False

        for i, cand in enumerate(remaining):
            if dist_xy(cur_end, cand["p1"]) <= tol:
                match_idx, flip = i, False
                break
            if dist_xy(cur_end, cand["p2"]) <= tol:
                match_idx, flip = i, True
                break

        if match_idx is None:
            raise ValueError(f"Open loop gap after {cur_end}")

        nxt = remaining.pop(match_idx)
        if flip:
            nxt["p1"], nxt["p2"] = nxt["p2"], nxt["p1"]
            # Do NOT touch nxt["p_mid"] — it is still the geometric midpoint
        ordered.append(nxt)

    return ordered

def fl(p) -> tuple[float, float]:
    return float(p[0]), float(p[1])

import ctypes
from pathlib import Path

GET_FIXTURE = "Get Fixture"
GET_PART = "Get Part"
PING_BRIDGE = "Ping Bridge"

class bridgeClient:
    """Thin ctypes wrapper around AlibreBridge.dll."""

    def __init__(self, dll_path: Path):
        self.dll_path = Path(dll_path)
        self._lib = None
        self.actions = [
            (GET_FIXTURE, {"command": "extract_selection",
                             "depth_tiers": False,}),
            (GET_PART,    {"command": "extract_selection",
                             "depth_tiers": False,}),
            (PING_BRIDGE, {"command": "ping"}),
        ]

        self._ensure_loaded()

    def _ensure_loaded(self):
        if self._lib is None:
            if not self.dll_path.exists():
                raise FileNotFoundError(f"DLL not found: {self.dll_path}")
            lib = ctypes.CDLL(str(self.dll_path))
            lib.RunAlibreCommand.argtypes = [ctypes.c_char_p]
            lib.RunAlibreCommand.restype = ctypes.c_void_p
            lib.FreeAlibreString.argtypes = [ctypes.c_void_p]
            return lib
        return self._lib

    def run_command(self, action: str) -> str | None: # tuple[dict, list[list[Line | Arc]]] | None:
        lib = self._ensure_loaded()
        self._lib = lib
        if self._lib is None:
            return None
        command_dict = None
        for tag, value in self.actions:
            if action == tag:
                command_dict = value
        if command_dict is None:
            return None
        payload = json.dumps(command_dict).encode("utf-8")
        raw_ptr = lib.RunAlibreCommand(payload)
        if raw_ptr is None:
            # return {"status": "error", "message": "DLL returned a null pointer"}
            return None
        try:
            raw = ctypes.cast(raw_ptr, ctypes.c_char_p).value
            if raw is None:
                raise RuntimeError("DLL returned NULL string")
            text = raw.decode("utf-8")
            jsonDict = json.loads(text)
            # l = jsonToInternal(jsonDict)
            return jsonDict
        finally:
            self._lib.FreeAlibreString(raw_ptr)

def setup():
    pass

dll_path = (
    Path(__file__).resolve().parent.parent / "Pnc" / "Alibre" / "x64" / "ReleaseDLL" / "Alibre.dll"
)

client = bridgeClient(dll_path)

def callAlibreDLL(action):
    retVal = client.run_command(action)

    # result, seg = retVal
    #
    #status = result.get("status", "unknown")

    # Forward valid geometry to your CAM program if a callback was provided
    # if status == "ok":
    #     pass
    return retVal

def jsonToInternal(jDict: dict[str, Any]) -> tuple[list[list[Line | Arc]], list[dict[str, Any]]]:
    seg: list[list[Line | Arc]] = []
    faces =  jDict["entities"]

    print("faces from Alibre")
    print(jsonPretty(faces, indent=2))
    stdout.flush()

    loopList: list[dict[str, Any]] = []
    # 2. Walk every selected FACE -> LOOP -> EDGE
    for fNum, f in enumerate(faces):
        if f.get("type") != "FACE":
            continue

        p = f["plane"]
        print("plane origin", p["origin"], " normal ", p["normal"])
        stdout.flush()

        face = transform_face_data_to_xy(f)

        print("transformed faces")
        print(jsonPretty(face, indent=2))
        stdout.flush()

        face_label = face.get("ui_label", "")
        plane_origin = face.get("plane", {}).get("origin", [0.0, 0.0, 0.0])
        plane_normal = face.get("plane", {}).get("normal", [0.0, 0.0, 1.0])

        print()
        l: list[Line | Arc] = []
        for lNum, loop in enumerate(face.get("loops", [])):
            loop_index = loop.get("loop_index", 0)
            is_outer = loop.get("is_outer", False)

            edgesChained = chain_loop(loop.get("edges"), tol=0.01)

            # Optional: Start a new contour / layer / loop in your internal structure
            # internal_loop = create_internal_loop(loop_index, is_outer)
            pointList: list[Point] = []
            currentLoop = faces[fNum]["loops"][lNum]
            currentLoop["points"] = pointList
            print("loop id", id(loop))
            for eNum, edge in enumerate(edgesChained):
                n0 = lNum * 100 + eNum
                edge_type = edge.get("type", "").upper()
                edge_label = edge.get("ui_label", "")
                depth_tiers = edge.get("depth_tiers", [])
                max_depth_mm = max((t.get("max_depth_mm", 0.0) for t in depth_tiers), default=0.0)

                if edge_type == "LINE":
                    p1 : Point = newPoint(edge["p1"][0:2])  # [x, y, z] in mm
                    p2 : Point = newPoint(edge["p2"][0:2])  # [x, y, z] in mm

                    # add_internal_line(p1, p2, is_outer=is_outer, max_depth=max_depth_mm)
                    tmp = "LINE p1 (%6.1f, %6.1f) p2 (%6.1f, %6.1f)" % (fl(p1) + fl(p2))
                    print(tmp.ljust(90, ' '), end="")
                    stdout.flush()
                    tmpLine = Line(p1[0:2], p2[0:2], i=n0, e=edge_label)
                    l.append(tmpLine)
                    tmpLine.prt()
                    # shapely
                    pointList.append(p1)

                elif edge_type == "ARC":
                    p1 = newPoint(edge["p1"][0:2])     # Start point [x, y, z] in mm
                    p2 = newPoint(edge["p2"][0:2])     # End point [x, y, z] in mm
                    pMid = newPoint(edge["p_mid"][0:2])     # mid point [x, y, z] in mm
                    center = newPoint(edge["c"][0:2])       # Arc center [x, y, z] in mm
                    radius = edge["radius"]  # Radius in mm
                    normal = edge.get("normal", [0.0, 0.0, 1.0])
                    is_reversed = edge.get("is_reversed", False)
                    if lNum == 4:
                        pass
                    # add_internal_arc(center, radius, p1, p2, normal=normal, is_reversed=is_reversed,
                    #                  is_outer=is_outer, max_depth=max_depth_mm)
                    o = orientation(newPoint(p1), newPoint(pMid), newPoint(p2))
                    tmp = "ARC  p1 (%6.1f, %6.1f) p2 (%6.1f, %6.1f) pMid (%6.1f, %6.1f) c (%6.1f, %6.1f) " % \
                          (fl(p1) + fl(p2) + fl(pMid) + fl(center))
                    print(tmp.ljust(90, ' '), end="")
                    # print("direction ", oString[o])
                    stdout.flush()
                    tmpArc = Arc(center[0:2], radius, p1[0:2], p2[0:2], i=n0, e=edge_label,
                                 direction=o, swap=False)
                    # l.append(tmpArc)
                    tmpArc.prt()
                    arcs = splitArcsNew([tmpArc])
                    if len(arcs) <= 1:
                        l.append(tmpArc)
                        print(" " * 90, end="")
                        tmpArc.prt()
                    else:
                        for arc in arcs:
                            arc.e = edge_label
                            l.append(arc)
                            print(" " * 90, end="")
                            arc.prt()
                    # shapely
                    arcSeg = arc_to_segments(p1, p2, center, radius)
                    pointList.extend(arcSeg)

                elif edge_type == "CIRCLE":
                    center = edge["center"]  # Circle center [x, y, z] in mm
                    radius = edge["radius"]  # Radius in mm
                    normal = edge.get("normal", [0.0, 0.0, 1.0])

                    # add_internal_circle(center, radius, normal=normal,
                    #                     is_outer=is_outer, max_depth=max_depth_mm)
                    circleArcs = splitArcIntoQuadrants(center, radius, True)
                    try:
                        c = newPoint(center[0:2])
                        for arc in circleArcs:
                            p0 = newPoint(arc["p1"][0:2])
                            p1 = newPoint(arc["p2"][0:2])
                            a = Arc(c, radius, p0, p1, i=n0, e=edge_label, direction=CCW)
                            l.append(a)
                            a.prt()
                            arcSeg = arc_to_segments(p0, p1, c, radius)
                            pointList.extend(arcSeg)
                    except Exception as e:
                        print(e)

            if len(pointList) > 0:
                loopList.append(faces[fNum]["loops"][lNum])
            print("\ncheck orientation of loop")
            last = l[-1]
            print(" " * 52, end="")
            last.prt()
            prev0 = last.p0
            prev1 = last.p1

            # oPrev = None
            for segment in l:
                p0 = segment.p0
                p1 = segment.p1
                if abs(p0.x - prev1.x) > 0.01 or abs(p0.y - prev1.y) > 0.01:
                    print("break in loop")
                o = orientation(prev0, p0, p1)
                print("(%6.1f %6.1f) (%6.1f %6.1f) (%6.1f %6.1f) %3s" % \
                      (prev0.x, prev0.y, p0.x, p0.y, p1.x, p1.y,
                       oString[o]), end=" ")
                segment.prt()
                prev0 = p0
                prev1 = p1
                # if oPrev is not None:
                #     if o != oPrev:
                #         print("orientation error")
                # oPrev = o
            print()

            # if not is_outer:
            #     pointList = []
            #     for segment in l:
            #         segment.prt()
            #         stdout.flush()
            #         if isinstance(segment, Line):
            #             line = segment
            #             pointList.append(line.p0)
            #         elif isinstance(segment, Arc):
            #             arc = segment
            #             tmp = arc_to_segments(arc.p0, arc.p1, arc.c, arc.r)
            #             # tmp = arcToSegments(arc.p0, arc.p1,
            #             #                     arc.c, arc.r, arc.dir == CCW,
            #             #                     start_angle=radians(arc.a0),
            #             #                     end_angle=radians(arc.a1))
            #             print(tmp)
            #             stdout.flush()
            #             pointList.extend(tmp)
            #     print(pointList)

            seg.append(l)

            l = []
        # for x in l:
        #     x.prt()

    return seg, loopList

def camTest(loopList, fig: plt.Figure):
    print("loops")
    for loop in loopList:
        print(format_points_only(jsonPretty(loop, indent=2)))

    pocketInfo = sortPockets(loopList)

    for pocketLoop, islandLoops in pocketInfo:
        print("\npocket loop\n", format_points_only(jsonPretty(pocketLoop, indent=2)))
        print("\nisland loop\n", format_points_only(jsonPretty(islandLoops, indent=2)))
        if True:
            # Assuming `pocket_points` is your List[Point] outer boundary from Alibre Design
            # and `island_points_list` is an optional List[List[Point]] for interior bosses (or None)
            tool_radius = 1  # e.g., 6mm endmill -> 3.0mm radius
            stock_allowance = 0.2  # Radial stock left on walls for the finish pass
            stepover = 1  # Radial engagement per slice (20% of 6mm tool diameter)
            cut_mode = "climb"  # Use "climb" for micro-lift returns or "zigzag" for continuous back-and-forth
            min_spiral_radius = 4.8  # Minimum open radius (as a multiple of stepover) to seed a circular spiral

            # 1. Plan the multi-spiral and linked corner/channel peeling paths
            # sPList = [ShapelyPoint(p.x, p.y) for p in pocketLoop["points"]]
            sPList = pocketLoop["points"]
            rawHoles = []
            for islandLoop in islandLoops:
                # holeList = [ShapelyPoint(p.x, p.y) for p in islandLoop["points"]]
                holeList = islandLoop["points"]
                rawHoles.append(holeList)

            if True:
                hsmRun(sPList, rawHoles, fig) # MatplotlibFigure
            # else:
            #     poly_finish, center_spirals, peel_moves, total_swept = plan_hsm_pocket1(
            #         raw_outer=sPList,
            #         raw_holes=rawHoles,
            #         tool_radius=tool_radius,
            #         stock_allowance=stock_allowance,
            #         stepover=stepover,
            #         cut_mode=cut_mode,
            #         min_spiral_radius=min_spiral_radius,
            #     )
            #
            #     # 2. Plot the walls, finish pass, spirals, peel strokes, micro-lift links, and coverage
            #     # print(pointList)
            #     # stdout.flush()
            #     cSpirals = [[Point(p.x, p.y) for p in spiral] for spiral in center_spirals]
            #     plot_hsm_pocket1(
            #         raw_outer=pocketLoop["points"],
            #         poly_finish=poly_finish,
            #         center_spirals=cSpirals,
            #         peel_moves=peel_moves,
            #         total_swept=total_swept,
            #         raw_holes=None,  # Must match raw_holes passed to plan_hsm_pocket
            #         cut_mode=cut_mode,
            #     )

    #print(jsonPretty(faces, indent=2))

# Point2D = Tuple[float, float]

def sortPockets(loopList):
    items = []
    for loop in loopList:
        points = loop["points"]
        poly = Polygon(points)
        items.append((poly.area, poly, loop))

    items.sort(key=lambda x: x[0], reverse=True)
    partOutline = items.pop(0)
    pockets = []
    while items:
        _, pocketPoly, loop = items.pop(0)
        directIslands = []
        remainingItems = []
        insidePocket = []
        for item in items:
            _, testPoly, testLoop = item
            if not testLoop["is_outer"]:
                continue
            if pocketPoly.contains(testPoly.representative_point()):
                insidePocket.append(item)
            else:
                remainingItems.append(item)

        # Keep only DIRECT islands (exclude sub-pockets nested inside an island)
        for idx, (_, islandPoly, islandLoop) in enumerate(insidePocket):
            isNestedDeeper = False
            islandCenter = islandPoly.representative_point()

            for j, (_, otherPoly, otherLoop) in enumerate(insidePocket):
                if j == idx:
                    continue
                if otherPoly.contains(islandCenter):
                    isNestedDeeper = True
                    break

            if isNestedDeeper:
                # Put sub-pockets back into the queue to be processed later
                remainingItems.append(insidePocket[idx])
            else:
                directIslands.append(islandLoop)

        pockets.append((loop, directIslands))
        items = remainingItems

    return pockets

def arc_to_segments(
    start_pt: Point,
    end_pt: Point,
    center: Point,
    radius: float,
    chord_tolerance: float = 0.005,
) -> list[Point]:
  """Discretizes a quadrant-split circular arc (<= 90 deg) into (x, y) tuples.

  Derives sweep direction directly from start_pt, end_pt, and center.
  """
  cx, cy = center
  v1x, v1y = start_pt[0] - cx, start_pt[1] - cy
  v2x, v2y = end_pt[0] - cx, end_pt[1] - cy

  # Verify both endpoints lie on the circle within tolerance
  if (
      abs(math.hypot(v1x, v1y) - radius) > 1e-3
      or abs(math.hypot(v2x, v2y) - radius) > 1e-3
  ):
    raise ValueError(
        f"Endpoints do not match radius {radius} around center {center}"
    )

  # Cross product determines direction for any arc strictly < 180 degrees
  # Positive = CCW, Negative = CW
  cross = v1x * v2y - v1y * v2x
  if abs(cross) < 1e-9:
    raise ValueError(
        "Start and end points are identical or 180 degrees apart (not a"
        " quadrant)."
    )

  clockwise = cross < 0

  a_start = math.atan2(v1y, v1x) % (2.0 * math.pi)
  a_end = math.atan2(v2y, v2x) % (2.0 * math.pi)

  if clockwise:
    sweep = (a_start - a_end) % (2.0 * math.pi)
    signed_sweep = -sweep
  else:
    sweep = (a_end - a_start) % (2.0 * math.pi)
    signed_sweep = sweep

  # Sanity check: ensure arc is <= 90 degrees (+ small floating point margin)
  if sweep > (math.pi / 2.0) + 1e-3:
    raise ValueError(
        f"Arc sweep ({math.degrees(sweep):.2f} deg) exceeds one quadrant."
    )

  if radius <= chord_tolerance:
    num_segments = 1
  else:
    max_step_angle = 2.0 * math.acos(1.0 - (chord_tolerance / radius))
    num_segments = max(1, math.ceil(sweep / max_step_angle))

  points: List[Point] = [Point(start_pt[0], start_pt[1])]

  for i in range(1, num_segments):
    theta = a_start + (i / num_segments) * signed_sweep
    points.append( Point(cx + radius * math.cos(theta), cy + radius * math.sin(theta)) )

  points.append( Point(end_pt[0], end_pt[1]) )
  return points

class SetupTransform:
    def __init__(
            self,
            setup_normal: list[float],
            setup_origin: list[float] | None = None,
            x_hint: list[float] | None = None,
    ) -> None:
        z_axis = np.asarray(setup_normal, dtype=float)
        z_axis = z_axis / np.linalg.norm(z_axis)

        if x_hint is not None:
            x_vec = np.asarray(x_hint, dtype=float)
            x_vec = x_vec - np.dot(x_vec, z_axis) * z_axis
        else:
            # Prefer +X projected onto the setup plane so an XY face keeps R = Identity
            x_vec = np.array([1.0, 0.0, 0.0]) - z_axis[0] * z_axis
            if np.linalg.norm(x_vec) < 1e-6:
                # Only if normal is along ±X, fall back to +Y
                x_vec = np.array([0.0, 1.0, 0.0]) - z_axis[1] * z_axis

        x_axis = x_vec / np.linalg.norm(x_vec)
        y_axis = np.cross(z_axis, x_axis)

        self.R = np.vstack([x_axis, y_axis, z_axis])
        self.origin = (
            np.asarray(setup_origin, dtype=float)
            if setup_origin is not None
            else np.zeros(3, dtype=float)
        )

    def transform_point(self, pt: list[float], decimals: int = 4) -> list[float]:
        p = np.asarray(pt, dtype=float)
        local_p = self.R @ (p - self.origin)
        return [round(float(v), decimals) + 0.0 for v in local_p]

    def transform_vector(self, vec: list[float], decimals: int = 6) -> list[float]:
        v = np.asarray(vec, dtype=float)
        local_v = self.R @ v
        return [round(float(c), decimals) + 0.0 for c in local_v]


def transform_face_data_to_xy(
        face_data: dict,
        xform: SetupTransform | None = None,
        set_origin_to_face: bool = True,
) -> dict:
    out = copy.deepcopy(face_data)

    if xform is None:
        plane = out.get("plane", {})
        normal = plane.get("normal", [0.0, 0.0, 1.0])
        origin = plane.get("origin", [0.0, 0.0, 0.0]) if set_origin_to_face else [0.0, 0.0, 0.0]
        xform = SetupTransform(setup_normal=normal, setup_origin=origin)

    if "plane" in out:
        if "origin" in out["plane"]:
            out["plane"]["origin"] = xform.transform_point(out["plane"]["origin"])
        if "normal" in out["plane"]:
            out["plane"]["normal"] = xform.transform_vector(out["plane"]["normal"])

    # Include both "center" and "c" so whichever key your C++ DLL uses is transformed
    point_keys = ("p1", "p2", "p_mid", "center", "c", "center_pt")

    for loop in out.get("loops", []):
        for edge in loop.get("edges", []):
            for pt_key in point_keys:
                if pt_key in edge:
                    edge[pt_key] = xform.transform_point(edge[pt_key])
            if "normal" in edge:
                edge["normal"] = xform.transform_vector(edge["normal"])

    return out

def classify_slot_or_pocket_loop(chained_edges: list[dict],
                                 face_normal: list[float],
                                 ) -> tuple[str, list[dict]]:
    """
    Handles any closed planar loop including 180° slot ends and multi-arc circles.
    Uses `p_mid` if present in JSON; otherwise derives 180° arc direction from
    adjacent edge tangents and synthesizes `p_mid` automatically.
    """
    n = np.asarray(face_normal, dtype=float)
    n = n / np.linalg.norm(n)
    num_edges = len(chained_edges)

    resolved_edges: list[dict] = []
    poly_pts: list[np.ndarray] = []

    for idx, raw_e in enumerate(chained_edges):
        e = dict(raw_e)
        p1 = np.asarray(e["p1"], dtype=float)
        p2 = np.asarray(e["p2"], dtype=float)
        poly_pts.append(p1)

        if e.get("type") == "ARC":
            c = np.asarray(e["center"], dtype=float)
            r1 = p1 - c
            r2 = p2 - c

            if "p_mid" in e:
                pm = np.asarray(e["p_mid"], dtype=float)
                s_arc = float(np.dot(np.cross(pm - p1, p2 - pm), n))
            else:
                cross_r = float(np.dot(np.cross(r1, r2), n))
                if abs(cross_r) > 1e-6 * (np.linalg.norm(r1) * np.linalg.norm(r2)):
                    # Non-180° arc: minor arc cross product is decisive
                    s_arc = cross_r
                    mid_dir = r1 + r2
                    mid_dir = mid_dir / np.linalg.norm(mid_dir)
                    if s_arc < 0:
                        pass
                    pm = c + mid_dir * np.linalg.norm(r1)
                else:
                    # Exact 180° slot end: use incoming or outgoing neighbor edge tangent
                    prev_e = chained_edges[(idx - 1) % num_edges]
                    next_e = chained_edges[(idx + 1) % num_edges]
                    t_in = p1 - np.asarray(prev_e["p1"], dtype=float)
                    if np.linalg.norm(t_in) > 1e-6:
                        s_arc = float(np.dot(np.cross(r1, t_in), n))
                    else:
                        t_out = np.asarray(next_e["p2"], dtype=float) - p2
                        s_arc = float(np.dot(np.cross(r2, t_out), n))

                    # Synthesize exact 90°-rotated midpoint on the 180° semicircle
                    sign = 1.0 if s_arc >= 0 else -1.0
                    pm = c + sign * np.cross(n, r1)

            e["winding"] = "CCW" if s_arc >= 0 else "CW"
            poly_pts.append(pm)

        resolved_edges.append(e)

    # Compute overall loop winding from closed polygon (lines + arc midpoints)
    area_vec = np.zeros(3, dtype=float)
    for i in range(len(poly_pts)):
        area_vec += np.cross(poly_pts[i], poly_pts[(i + 1) % len(poly_pts)])
    loop_winding = "CCW" if float(np.dot(area_vec, n)) >= 0 else "CW"

    return loop_winding, resolved_edges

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

def getFixture(fixtures: list[dict[Any, Any]], seg: list): # -> list[dict]:
    pass

def getPart(part: list[dict[Any, Any]], seg: list): # -> dict:
    pass
