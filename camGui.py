"""
cam_gui.py - Multi-Face CAM Recipe Builder with Centralized Toolbar & Confirmation Dialogs.
Run directly in PyCharm: python cam_gui.py
Configured for Port: 8084
"""
import copy, json, math #, os

import matplotlib.patches as patches
import matplotlib.pyplot as plt
import plotly.graph_objects as go  # type: ignore[import-untyped]
import tkinter as tk

from AlibreJson import (GET_PART, GET_FIXTURE, GET_CLAMPS, GET_CUSTOM_REF, PING_BRIDGE,
                        callAlibreDLL, camTest, jsonToInternal, setup,
                        jsonPretty, format_points_only)
from dataclasses import dataclass, field
from geometry import Arc, Line, Point
from json import JSONDecodeError
from math import hypot
from nicegui import events, run, ui
from pathlib import Path
from sys import stdout
from tkinter import filedialog
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from points import addPoints
MIN_D = .0001
# from typing import reveal_type

# ==============================================================================
# TABLE-DRIVEN CONSTANTS (CHEAT SHEET & TYPO PREVENTION)
# ==============================================================================

class OpType:
    POCKET      = "POCKET"
    CORNER_PEEL = "CORNER_PEEL"
    FINISH_WALL = "FINISH_WALL"

class FieldType:
    NUMBER = "number"
    SELECT = "select"
    TEXT   = "text"

class CardColor:
    POCKET      = "text-emerald-400"
    CORNER_PEEL = "text-amber-400"
    FINISH_WALL = "text-green-400"
    FIXTURE     = "text-red-400"

class InputWidth:
    COMPACT = "w-16"
    NORMAL  = "w-20"
    WIDE    = "w-32"

class CutMode:
    CLIMB  = "climb"
    ZIGZAG = "zigzag"

class RefOrigin:
    NONE        = "None"
    UPPER_LEFT  = "Upper Left"
    UPPER_RIGHT = "Upper Right"
    LOWER_LEFT  = "Lower Left"
    LOWER_RIGHT = "Lower Right"
    CENTER      = "Center"
    CUSTOM      = "Custom"

# ==============================================================================
# SCHEMA / TEMPLATE DEFINITIONS
# ==============================================================================

@dataclass
class FieldDef:
    name: str              # Attribute on child object (e.g. 'tool_radius')
    label: str             # UI display label (e.g. 'Tool R')
    field_type: str        # From FieldType
    default: Any           # Default fallback
    width: str = InputWidth.COMPACT
    options: Optional[List[str]] = None  # Populated if field_type == FieldType.SELECT
    show_stepper: bool = False

@dataclass
class ActionDef:
    action_id: str         # e.g. 'gen_gcode', 'use_picked_edge'
    label: str             # Button text
    color: str = "primary" # Quasar color (primary, positive, warning, etc.)
    icon: Optional[str] = None

@dataclass
class OpTemplate:
    op_type: str
    title: str
    color: str
    fields: List[FieldDef]                                       # Inputs on the card face
    advanced_fields: List[FieldDef] = field(default_factory=list)# Inputs inside the ⚙ dialog
    actions: List[ActionDef] = field(default_factory=list)       # Custom buttons on card face

# Reusable standard advanced field sets (can be shared or customized per op)
STANDARD_ROUGH_ADVANCED: List[FieldDef] = [
    FieldDef("spindle_rpm",    label="Spindle RPM",      field_type=FieldType.NUMBER, default=12000,  width=InputWidth.NORMAL, show_stepper=False),
    FieldDef("feed_rough",     label="Rough Feed",       field_type=FieldType.NUMBER, default=1200.0, width=InputWidth.NORMAL),
    FieldDef("feed_finish",    label="Finish Feed",      field_type=FieldType.NUMBER, default=800.0,  width=InputWidth.NORMAL),
    FieldDef("feed_plunge",    label="Plunge Feed",      field_type=FieldType.NUMBER, default=300.0,  width=InputWidth.NORMAL),
    FieldDef("z_stepdown",     label="Z Stepdown",       field_type=FieldType.NUMBER, default=3.0,    width=InputWidth.NORMAL),
    FieldDef("ramp_angle_deg", label="Helical Ramp (°)", field_type=FieldType.NUMBER, default=3.0,    width=InputWidth.NORMAL),
    FieldDef("z_safe",         label="Safe Z",           field_type=FieldType.NUMBER, default=5.0,    width=InputWidth.NORMAL),
]

POCKET_TEMPLATE = OpTemplate(
    op_type=OpType.POCKET,
    title="HSM Pocket",
    color=CardColor.POCKET,
    fields=[
        FieldDef("tool_radius",     label="Tool R",     field_type=FieldType.NUMBER, default=3.0,           width=InputWidth.COMPACT),
        FieldDef("stepover",        label="Step",       field_type=FieldType.NUMBER, default=1.5,           width=InputWidth.COMPACT),
        FieldDef("stock_allowance", label="F Allow",    field_type=FieldType.NUMBER, default=0.2,           width=InputWidth.COMPACT),
        FieldDef("cut_mode",        label="Mode",       field_type=FieldType.SELECT, default=CutMode.CLIMB, width=InputWidth.WIDE,
                 options=[CutMode.CLIMB, CutMode.ZIGZAG]),
    ],
    advanced_fields=STANDARD_ROUGH_ADVANCED,
    actions=[
        ActionDef("gen_gcode", label="G-Code", color="positive", icon="play_arrow"),
    ],
)

# ==============================================================================
# 1. DATA MODELS: Advanced Params & Child Operations
# ==============================================================================

@dataclass
class AdvancedMachiningParams:
    """Secondary cutting parameters configured in the modal dialog."""
    spindle_rpm: int = 12000
    feed_rough: float = 1200.0
    feed_finish: float = 800.0
    feed_plunge: float = 300.0
    ramp_angle_deg: float = 3.0
    z_stepdown: float = 3.0
    z_safe: float = 5.0
    micro_lift_z: float = 0.25

@dataclass
class FixtureChild:
    """Child 1: Tracks keep-out fixtures and clamps separately."""
    fixtures: List[List[Tuple[float, float]]] = field(default_factory=list)
    clamps: List[List[Tuple[float, float]]] = field(default_factory=list)
    keepout_margin: float = 1.0
    is_expanded: bool = True

    # Raw CAD data and geometric extents for the fixture face
    raw_fixture_data: Optional[Dict[str, Any]] = None
    min_x: float = 0.0
    min_y: float = 0.0
    max_x: float = 0.0
    max_y: float = 0.0
    z_top: float = 0.0

    # Raw CAD data and max Z for clamps
    raw_clamps_data: Optional[Dict[str, Any]] = None
    clamp_z_max: float = 0.0

    @property
    def polygons(self) -> List[List[Tuple[float, float]]]:
        """Combines all fixtures and clamps for collision detection and toolpath planning."""
        return self.fixtures + self.clamps

    @polygons.setter
    def polygons(self, value: List[List[Tuple[float, float]]]) -> None:
        """Backward-compatible setter: assigns incoming polygons to clamps."""
        self.clamps = value

    def to_command_string(self) -> str:
        return (
            f"  FIXTURE margin={self.keepout_margin:.2f} "
            f"fixtures={len(self.fixtures)} clamps={len(self.clamps)}"
        )

    def summary_text(self) -> str:
        return f"{len(self.fixtures)} Fixture(s), {len(self.clamps)} Clamp(s), Margin={self.keepout_margin:.1f}mm"

@dataclass
class PocketChild:
    """Machining Child: HSM Adaptive Pocket Clearing."""
    op_name: str = ""
    tool_radius: float = 3.0
    stock_allowance: float = 0.2
    stepover: float = 1.5
    cut_mode: str = "climb"
    is_expanded: bool = True
    advanced: AdvancedMachiningParams = field(default_factory=AdvancedMachiningParams)

    def to_command_string(self) -> str:
        return (
            f"  POCKET tool_r={self.tool_radius:.2f} allowance={self.stock_allowance:.2f} "
            f"stepover={self.stepover:.2f} mode={self.cut_mode} "
            f"RPM={self.advanced.spindle_rpm} F_ROUGH={self.advanced.feed_rough:.0f}"
        )

    def summary_text(self) -> str:
        return f"Tool R={self.tool_radius:.1f}mm, Step={self.stepover:.1f}mm, {self.cut_mode}"

@dataclass
class CornerPeelChild:
    """Machining Child: Constant-engagement edge/corner peeling."""
    op_name: str = ""
    target_edge_id: Optional[int] = None
    tool_radius: float = 3.0
    stock_allowance: float = 0.2
    stepover: float = 1.2
    cut_mode: str = "climb"
    is_expanded: bool = True
    advanced: AdvancedMachiningParams = field(default_factory=AdvancedMachiningParams)

    def to_command_string(self) -> str:
        edge_tag = f"E{self.target_edge_id}" if self.target_edge_id is not None else "NONE"
        return (
            f"  CORNER_PEEL edge={edge_tag} tool_r={self.tool_radius:.2f} "
            f"stepover={self.stepover:.2f} mode={self.cut_mode} "
            f"RPM={self.advanced.spindle_rpm} F_ROUGH={self.advanced.feed_rough:.0f}"
        )

    def summary_text(self) -> str:
        edge_tag = f"Edge #{self.target_edge_id}" if self.target_edge_id is not None else "No Edge"
        return f"{edge_tag}, R={self.tool_radius:.1f}mm, {self.cut_mode}"

@dataclass
class FinishWallChild:
    """Machining Child: Full-depth tangential arc finish profiling."""
    op_name: str = ""
    tool_radius: float = 3.0
    feed_finish: float = 800.0
    spindle_rpm: int = 12000
    is_expanded: bool = True

    def to_command_string(self) -> str:
        return f"  FINISH_WALL tool_r={self.tool_radius:.2f} RPM={self.spindle_rpm} F={self.feed_finish:.0f}"

    def summary_text(self) -> str:
        return f"Tool R={self.tool_radius:.1f}mm, F={self.feed_finish:.0f}"

MachiningChild = Union[PocketChild, CornerPeelChild, FinishWallChild]

# ==============================================================================
# 2. PARENT FACE SETUP MODEL
# ==============================================================================

@dataclass
class FaceSetupParent:
    """A complete CAD face setup holding its geometry and ordered child passes."""
    face_name: str = "Face #1"
    part_name: str = ""
    rotation_deg: int = 0
    z_top: float = 0.0
    z_bottom: float = -6.0
    min_x: float = 0.0
    min_y: float = 0.0
    max_x: float = 100.0
    max_y: float = 60.0
    outer_loop_count: int = 1
    island_loop_count: int = 2
    is_expanded: bool = True
    ref_origin: Union[str | None] = RefOrigin.NONE
    custom_ref_pt: tuple[float, float] = (0, 0)
    # Reference origin tracking placeholders
    origin_pt: Tuple[float, float] = (0.0, 0.0)      # Calculated zero point (X0, Y0)
    origin_offset: Tuple[float, float] = (0.0, 0.0)  # Translation delta (-X0, -Y0)

    # Reserved slots for Alibre CAD integration
    raw_cad_data: Optional[Dict[str, Any]] = None # List[Dict[str, Any]],
    rotated_cad_data: Optional[Dict[str, Any]] = None
    loopList: Union[list[dict[str, Any]], None] = None
    segments: List[Union[Line, Arc]] = field(default_factory=list)
    selected_edge_ref: Optional[str] = None

    fixture_child: FixtureChild = field(default_factory=FixtureChild)
    machining_children: List[MachiningChild] = field(default_factory=list)

    def to_command_string(self) -> str:
        header = (
            f"SETUP name=\"{self.face_name}\" z_top={self.z_top:.2f} z_bottom={self.z_bottom:.2f} "
            f"stock={self.min_x:.2f},{self.min_y:.2f},{self.max_x:.2f},{self.max_y:.2f}"
        )
        lines: List[str] = [header, self.fixture_child.to_command_string()]
        for child in self.machining_children:
            lines.append(child.to_command_string())
        return "\n".join(lines)

# ==============================================================================
# 3. CAD REPRESENTATION & APPLICATION STATE
# ==============================================================================

@dataclass
class CadEdge:
    edge_id: int
    edge_type: str
    points: List[Tuple[float, float]]
    label: str
    info: str

class AppState:
    def __init__(self) -> None:
        self.parents: List[FaceSetupParent] = []
        self.active_parent_idx: int = 0
        self.cad_edges: List[CadEdge] = []
        self.selected_edge_id: Optional[int] = None
        self.status_message: str = "Ready. Query Alibre or adjust operations."

        self.load_mock_cad_face()

        # Seed initial face setup
        p1 = FaceSetupParent(face_name="Face #1 (Top Cavity)")
        clamp_polygon = [(68.0, 52.0), (75.5, 52.0), (75.5, 65.0), (68.0, 65.0)]
        p1.fixture_child.clamps = [clamp_polygon]
        p1.machining_children.append(PocketChild())
        p1.machining_children.append(CornerPeelChild(target_edge_id=2))
        self.parents.append(p1)

    @property
    def active_parent(self) -> FaceSetupParent:
        if 0 <= self.active_parent_idx < len(self.parents):
            return self.parents[self.active_parent_idx]
        if self.parents:
            return self.parents[0]
        fallback = FaceSetupParent()
        self.parents.append(fallback)
        return fallback

    def load_mock_cad_face(self) -> None:
        edges: List[CadEdge] = [
            CadEdge(0, "LINE", [(0.0, 0.0), (100.0, 0.0)], "Bottom Edge", "Length=100.0mm" ),
            CadEdge(1, "LINE", [(100.0, 0.0), (100.0, 40.0)], "Right Edge", "Length=40.0mm")]

        arc_pts: List[Tuple[float, float]] = []
        for deg in range(0, 91, 5):
            rad = math.radians(deg)
            x = 80.0 + 20.0 * math.cos(rad)
            y = 40.0 + 20.0 * math.sin(rad)
            arc_pts.append((x, y))
        edges.append(CadEdge(2, "ARC", arc_pts, "Top-Right Fillet", "R=20.0mm"))

        edges.append(CadEdge(3, "LINE", [(80.0, 60.0), (0.0, 60.0)], "Top Edge", "Length=80.0mm"))
        edges.append(CadEdge(4, "LINE", [(0.0, 60.0), (0.0, 0.0)], "Left Edge", "Length=60.0mm"))

        self.cad_edges = edges
        self.selected_edge_id = None

state = AppState()

def rotate_cad_payload(
    cad_json: Union[Dict[str, Any], List[Dict[str, Any]]],
    deg: int
) -> Dict[str, Any]:
    """Returns a rotated deep-copy of CAD entities without mutating the original raw data."""
    if isinstance(cad_json, list):
        payload = {"entities": copy.deepcopy(cad_json)}
    elif isinstance(cad_json, dict) and "entities" not in cad_json:
        payload = {"entities": [copy.deepcopy(cad_json)]}
    else:
        payload = copy.deepcopy(cad_json)

    if deg % 360 == 0:
        return payload

    rad = math.radians(deg)
    cos_a, sin_a = math.cos(rad), math.sin(rad)

    def rot_pt(pt: List[float]) -> List[float]:
        if not pt or len(pt) < 2:
            return pt
        x, y = float(pt[0]), float(pt[1])
        rx = round(x * cos_a - y * sin_a, 4)
        ry = round(x * sin_a + y * cos_a, 4)
        return [rx, ry] + list(pt[2:])

    point_keys = ("p1", "p2", "p_mid", "center", "c", "center_pt")

    for face in payload.get("entities", []):
        if not isinstance(face, dict):
            continue
        for loop in face.get("loops", []):
            for edge in loop.get("edges", []):
                for k in point_keys:
                    if k in edge and isinstance(edge[k], (list, tuple)):
                        edge[k] = rot_pt(list(edge[k]))

    return payload

# --- camGui.py: update derive_parent_geometry() ---

def derive_parent_geometry(parent: FaceSetupParent) -> None:
    """Derives active setup segments, loops, and extents at rotation_deg with origin translation."""
    if not parent.raw_cad_data:
        return

    print("derive_parent_geometry")
    # 1. Project rotated copy of pristine CAD data
    rotated_payload = rotate_cad_payload(parent.raw_cad_data, parent.rotation_deg)

    # 2. Calculate Reference Origin point and offset
    parent.origin_pt = get_setup_reference_point(parent, rotated_payload)
    parent.origin_offset = (-parent.origin_pt[0], -parent.origin_pt[1])

    # 3. Translate all part geometry so reference point sits at (0, 0)
    translated_payload = translate_cad_payload(rotated_payload, parent.origin_offset[0], parent.origin_offset[1])
    parent.rotated_cad_data = translated_payload

    try:
        grouped_segments, loopList = jsonToInternal(translated_payload)
        parent.loopList = loopList
        flat_segments: List[Union[Line, Arc]] = []
        for loop in grouped_segments:
            flat_segments.extend(loop)
        parent.segments = flat_segments
    except Exception as err:
        print(f"Error parsing Alibre geometry: {err}")
        parent.segments = []

    addPoints(translated_payload)
    print("\nrotated and translated cad data")
    print(jsonPretty(parent.rotated_cad_data))
    print("***")
    stdout.flush()

    # 4. Recalculate bounding extents in machine space
    if parent.segments:
        all_x: List[float] = []
        all_y: List[float] = []
        for seg in parent.segments:
            all_x.extend([seg.p0.x, seg.p1.x])
            all_y.extend([seg.p0.y, seg.p1.y])

        parent.min_x = round(min(all_x), 2)
        parent.max_x = round(max(all_x), 2)
        parent.min_y = round(min(all_y), 2)
        parent.max_y = round(max(all_y), 2)

    # 6. Tally loop counts
    faces_list = translated_payload.get("entities", [])
    outer_count = 0
    island_count = 0
    for face in faces_list:
        if isinstance(face, dict) and face.get("type") == "FACE":
            for lp in face.get("loops", []):
                if lp.get("is_outer", False):
                    outer_count += 1
                else:
                    island_count += 1

    parent.outer_loop_count = outer_count
    parent.island_loop_count = island_count

    # 7. Re-derive rotated and translated fixture and clamp geometries using the same offset
    if parent.fixture_child.raw_fixture_data:
        derive_fixture_geometry(parent)
    if parent.fixture_child.raw_clamps_data:
        derive_clamps_geometry(parent)

    # --- cam_gui.py: attach_cad_face_to_parent ---
def attach_cad_face_to_parent(
    parent: FaceSetupParent,
    cad_json: Union[Dict[str, Any], List[Dict[str, Any]]],
    part_name: Optional[str] = None,
) -> None:
    """Attaches single or multi-face Alibre CAD JSON to the active parent setup,
    flattens segments across all faces, and updates extents & loop counts.
    """
    # 1. Normalize to guaranteed Dict[str, Any] format
    if isinstance(cad_json, list):
        entities_payload: Dict[str, Any] = {"entities": cad_json}
    elif isinstance(cad_json, dict) and "entities" not in cad_json:
        entities_payload = {"entities": [cad_json]}
    else:
        entities_payload = cad_json

    print("\nattach_cad_face_to_parent")
    print(jsonPretty(entities_payload["entities"]))
    print("***")
    stdout.flush()
    # 2. Assign strictly typed dictionary
    parent.raw_cad_data = entities_payload
    if part_name is not None:
        parent.part_name = part_name

    # 3 Convert all faces/loops to internal Line/Arc entities
    # try:
    #     # +++ JsonToInternal adds "points" containing a list of points to each edge
    #     grouped_segments, loopList = jsonToInternal(entities_payload)
    #     #reveal_type(grouped_segments)
    #     #reveal_type(loopList)
    #     parent.loopList = loopList
    #     flat_segments: List[Union[Line, Arc]] = []
    #     for loop in grouped_segments:
    #         flat_segments.extend(loop)
    #     parent.segments = flat_segments
    # except Exception as err:
    #     print(f"Error parsing Alibre geometry: {err}")
    #     parent.segments = []

    # 4. Derive segments and loopList for active setup
    derive_parent_geometry(parent)

    # Calculate global bounding extents across all segments from all faces
    # Because arcs are pre-split at cardinal quadrants, extrema are strictly at endpoints
    if parent.segments:
        all_x: List[float] = []
        all_y: List[float] = []
        for seg in parent.segments:
            all_x.extend([seg.p0.x, seg.p1.x])
            all_y.extend([seg.p0.y, seg.p1.y])

        parent.min_x = round(min(all_x), 2)
        parent.max_x = round(max(all_x), 2)
        parent.min_y = round(min(all_y), 2)
        parent.max_y = round(max(all_y), 2)

    # Tally total outer perimeters and interior island loops across all attached faces
    faces_list = entities_payload.get("entities", [])
    outer_count = 0
    island_count = 0
    for face in faces_list:
        if isinstance(face, dict) and face.get("type") == "FACE":
            for lp in face.get("loops", []):
                if lp.get("is_outer", False):
                    outer_count += 1
                else:
                    island_count += 1

    parent.outer_loop_count = outer_count
    parent.island_loop_count = island_count

# --- camGui.py: right above derive_parent_geometry() ---

def get_payload_bounds(payload: Dict[str, Any]) -> Optional[Tuple[float, float, float, float]]:
    """Calculates (min_x, max_x, min_y, max_y) across all edge coordinates in a CAD payload."""
    xs: List[float] = []
    ys: List[float] = []
    point_keys = ("p1", "p2", "p_mid", "center", "c", "center_pt")

    for face in payload.get("entities", []):
        if not isinstance(face, dict):
            continue
        for loop in face.get("loops", []):
            for edge in loop.get("edges", []):
                for k in point_keys:
                    if k in edge and isinstance(edge[k], (list, tuple)) and len(edge[k]) >= 2:
                        xs.append(float(edge[k][0]))
                        ys.append(float(edge[k][1]))

    if not xs or not ys:
        return None
    return min(xs), max(xs), min(ys), max(ys)

def get_setup_reference_point(
    parent: FaceSetupParent,
    rotated_part_payload: Optional[Dict[str, Any]] = None
) -> Tuple[float, float]:
    """Determines the (X, Y) origin point based on reference bounds, part bounds, or custom point."""
    # 1. When None is selected, do not shift any coordinates
    if parent.ref_origin == RefOrigin.NONE:
        return 0.0, 0.0

    # 2. Custom Point override
    if parent.ref_origin == RefOrigin.CUSTOM:
        return parent.custom_ref_pt

    # 3. Use fixture reference bounds if present, otherwise use rotated part bounds
    bounds: Optional[Tuple[float, float, float, float]] = None
    if parent.fixture_child.raw_fixture_data:
        rotated_fc = rotate_cad_payload(parent.fixture_child.raw_fixture_data, parent.rotation_deg)
        bounds = get_payload_bounds(rotated_fc)

    if bounds is None and rotated_part_payload:
        bounds = get_payload_bounds(rotated_part_payload)

    if bounds is None:
        bounds = (parent.min_x, parent.max_x, parent.min_y, parent.max_y)

    min_x, max_x, min_y, max_y = bounds

    # 4. Compute origin based on selected alignment
    if parent.ref_origin == RefOrigin.LOWER_LEFT:
        ref_x, ref_y = min_x, min_y
    elif parent.ref_origin == RefOrigin.LOWER_RIGHT:
        ref_x, ref_y = max_x, min_y
    elif parent.ref_origin == RefOrigin.UPPER_LEFT:
        ref_x, ref_y = min_x, max_y
    elif parent.ref_origin == RefOrigin.UPPER_RIGHT:
        ref_x, ref_y = max_x, max_y
    elif parent.ref_origin == RefOrigin.CENTER:
        ref_x = (min_x + max_x) * 0.5
        ref_y = (min_y + max_y) * 0.5
    else:
        ref_x, ref_y = min_x, min_y

    return round(ref_x, 4), round(ref_y, 4)

def translate_cad_payload(payload: Dict[str, Any], dx: float, dy: float) -> Dict[str, Any]:
    """Translates all 2D coordinates in a CAD payload by (dx, dy)."""
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return payload

    def shift_pt(pt: List[float]) -> List[float]:
        if not pt or len(pt) < 2:
            return pt
        return [round(pt[0] + dx, 4), round(pt[1] + dy, 4)] + list(pt[2:])

    point_keys = ("p1", "p2", "p_mid", "center", "c", "center_pt")

    for face in payload.get("entities", []):
        if not isinstance(face, dict):
            continue
        # plane = face.get("plane", {})
        # if "origin" in plane and len(plane["origin"]) >= 2:
        #     plane["origin"] = shift_pt(plane["origin"])

        for loop in face.get("loops", []):
            for edge in loop.get("edges", []):
                for k in point_keys:
                    if k in edge and isinstance(edge[k], (list, tuple)):
                        edge[k] = shift_pt(list(edge[k]))

    return payload

def derive_fixture_geometry(parent: FaceSetupParent) -> None:
    """Derives rotated and origin-translated fixture boundary, extents, and Z height."""
    fc = parent.fixture_child
    if not fc.raw_fixture_data:
        return

    print("derive_fixture_geometry")
    # 1. Project rotated copy
    rotated_fc = rotate_cad_payload(fc.raw_fixture_data, parent.rotation_deg)

    # 2. Translate by the active setup origin offset
    translated_fc = translate_cad_payload(rotated_fc, parent.origin_offset[0], parent.origin_offset[1])

    faces = [f for f in translated_fc.get("entities", []) if isinstance(f, dict) and f.get("type") == "FACE"]
    if not faces:
        return
    fixture_face = faces[0]

    # 3. Discretize loops into point coordinates
    addPoints({"entities": [fixture_face]})

    # 4. Extract outer boundary loop
    outer_pts: List[Tuple[float, float]] = []
    for loop in fixture_face.get("loops", []):
        if loop.get("is_outer", True):
            pts = loop.get("points", [])
            outer_pts = [(round(p.x, 4), round(p.y, 4)) for p in pts]
            break

    if not outer_pts and fixture_face.get("loops"):
        pts = fixture_face["loops"][0].get("points", [])
        outer_pts = [(round(p.x, 4), round(p.y, 4)) for p in pts]

    if outer_pts:
        xs = [p[0] for p in outer_pts]
        ys = [p[1] for p in outer_pts]
        fc.min_x = min(xs)
        fc.max_x = max(xs)
        fc.min_y = min(ys)
        fc.max_y = max(ys)
        fc.fixtures = [outer_pts]

    # 5. Extract Z height
    z_vals: List[float] = []
    plane = fixture_face.get("plane", {})
    if "origin" in plane and len(plane["origin"]) > 2:
        z_vals.append(float(plane["origin"][2]))

    for loop in fixture_face.get("loops", []):
        for edge in loop.get("edges", []):
            for k in ("p1", "p2", "center", "c"):
                if k in edge and len(edge[k]) > 2:
                    z_vals.append(float(edge[k][2]))

    fc.z_top = round(max(z_vals), 4) if z_vals else 0.0

def add_cad_to_fixture_child(
    parent: FaceSetupParent,
    cad_json: Union[Dict[str, Any], List[Dict[str, Any]]],
    part_name: Optional[str] = None,
) -> None:
    """Normalizes CAD JSON, stores pristine raw fixture data, and derives geometry."""
    if isinstance(cad_json, list):
        entities_payload: Dict[str, Any] = {"entities": cad_json}
    elif isinstance(cad_json, dict) and "entities" not in cad_json:
        entities_payload = {"entities": [cad_json]}
    else:
        entities_payload = cad_json

    print("\nadd_cad_to_fixture_child")
    jsonPretty(entities_payload)
    print("***")
    stdout.flush()
    # Store raw CAD dictionary
    parent.fixture_child.raw_fixture_data = entities_payload

    # Derive rotated polygon, extents, and Z
    derive_fixture_geometry(parent)

# --- camGui.py: update derive_clamps_geometry() ---
def derive_clamps_geometry(parent: FaceSetupParent) -> None:
    """Derives rotated and origin-translated clamp boundary polygons and max Z."""
    fc = parent.fixture_child
    if not fc.raw_clamps_data:
        return

    print("derive_clamps_geometry")
    # 1. Project rotated copy
    rotated_clamps = rotate_cad_payload(fc.raw_clamps_data, parent.rotation_deg)

    # 2. Translate by the active setup origin offset
    translated_clamps = translate_cad_payload(rotated_clamps, parent.origin_offset[0], parent.origin_offset[1])

    # 3. Discretize loops into point coordinates
    addPoints(translated_clamps)

    print(jsonPretty(translated_clamps))

    faces = [f for f in translated_clamps.get("entities", []) if isinstance(f, dict) and f.get("type") == "FACE"]
    if not faces:
        return

    clamp_polys: List[List[Tuple[float, float]]] = []
    z_vals: List[float] = []

    for face in faces:
        outer_pts: List[Tuple[float, float]] = []
        for loop in face.get("loops", []):
            if loop.get("is_outer", True):
                pts = loop.get("points", [])
                outer_pts = [(round(p.x, 4), round(p.y, 4)) for p in pts]
                break

        if not outer_pts and face.get("loops"):
            pts = face["loops"][0].get("points", [])
            outer_pts = [(round(p.x, 4), round(p.y, 4)) for p in pts]

        if outer_pts:
            clamp_polys.append(outer_pts)

        plane = face.get("plane", {})
        if "origin" in plane and len(plane["origin"]) > 2:
            z_vals.append(float(plane["origin"][2]))

        for loop in face.get("loops", []):
            for edge in loop.get("edges", []):
                for k in ("p1", "p2", "center", "c"):
                    if k in edge and len(edge[k]) > 2:
                        z_vals.append(float(edge[k][2]))

    fc.clamps = clamp_polys
    fc.clamp_z_max = round(max(z_vals), 4) if z_vals else 0.0

def add_clamps_to_fixture_child(
    parent: FaceSetupParent,
    cad_json: Union[Dict[str, Any], List[Dict[str, Any]]],
    part_name: Optional[str] = None,
) -> None:
    """Stores pristine raw clamp CAD data and derives rotated polygons and max Z."""
    if isinstance(cad_json, list):
        entities_payload: Dict[str, Any] = {"entities": cad_json}
    elif isinstance(cad_json, dict) and "entities" not in cad_json:
        entities_payload = {"entities": [cad_json]}
    else:
        entities_payload = cad_json

    print("\nadd_clamps_to_fixture_child")
    jsonPretty(entities_payload)
    print("***")
    stdout.flush()
    # Store raw CAD dictionary
    parent.fixture_child.raw_clamps_data = entities_payload

    # Derive rotated polygons and max Z
    derive_clamps_geometry(parent)

# ==============================================================================
# 4. PLOTLY CAD FIGURE
# ==============================================================================
# --- cam_gui.py: build_plotly_figure ---
# --- cam_gui.py: replace build_plotly_figure() ---
def build_plotly_figure() -> go.Figure:
    fig = go.Figure()
    parent = state.active_parent

    # 1a. Draw Fixtures (Orange Dashed)
    for f_idx, poly in enumerate(parent.fixture_child.fixtures):
        px = [pt[0] for pt in poly] + [poly[0][0]]
        py = [pt[1] for pt in poly] + [poly[0][1]]
        fig.add_trace(
            go.Scatter(
                x=px, y=py,
                fill="toself",
                fillcolor="rgba(249, 115, 22, 0.25)",
                line=dict(color="#f97316", width=2, dash="dash"),
                mode="lines",
                name=f"Fixture #{f_idx + 1}",
                hoverinfo="text",
                text=f"Fixture #{f_idx + 1}<br>Safety Margin={parent.fixture_child.keepout_margin:.1f}mm",
            )
        )

    # 1b. Draw Clamps (Red Dotted)
    for c_idx, poly in enumerate(parent.fixture_child.clamps):
        px = [pt[0] for pt in poly] + [poly[0][0]]
        py = [pt[1] for pt in poly] + [poly[0][1]]
        fig.add_trace(
            go.Scatter(
                x=px, y=py,
                fill="toself",
                fillcolor="rgba(239, 68, 68, 0.35)",
                line=dict(color="#ef4444", width=2, dash="dot"),
                mode="lines",
                name=f"Clamp #{c_idx + 1}",
                hoverinfo="text",
                text=f"Clamp #{c_idx + 1}<br>Safety Margin={parent.fixture_child.keepout_margin:.1f}mm",
            )
        )

    # 2. Draw CAD Geometry (from parent.segments if present, else fallback)
    if parent.segments:
        for seg in parent.segments:
            # Safe edge identifier lookup
            edge_ref = str(getattr(seg, "e", None) or getattr(seg, "i", "unknown"))
            is_selected = (parent.selected_edge_ref == edge_ref)

            color = "#facc15" if is_selected else "#94a3b8"
            width = 4.5 if is_selected else 2.5

            # Endpoints coordinates
            p0x = seg.p0.x if hasattr(seg.p0, "x") else seg.p0[0]
            p0y = seg.p0.y if hasattr(seg.p0, "y") else seg.p0[1]
            p1x = seg.p1.x if hasattr(seg.p1, "x") else seg.p1[0]
            p1y = seg.p1.y if hasattr(seg.p1, "y") else seg.p1[1]

            if isinstance(seg, Line):
                line_len = math.hypot(p1x - p0x, p1y - p0y)
                # Sample points along the line so Plotly can click anywhere, not just at endpoints
                num_pts = max(10, min(50, int(line_len / 2.0) if line_len > 0 else 10))
                xs = [p0x + (p1x - p0x) * (i / (num_pts - 1)) for i in range(num_pts)]
                ys = [p0y + (p1y - p0y) * (i / (num_pts - 1)) for i in range(num_pts)]

                info_text = f"<b>Line</b> [{edge_ref}]<br>Length={line_len:.2f}mm"
                # xs = [p0x, p1x]
                # ys = [p0y, p1y]
                # # Direct Euclidean length calculation avoids .length() / .length mismatch
                # line_len = math.hypot(p1x - p0x, p1y - p0y)
                # info_text = f"<b>Line</b> [{edge_ref}]<br>Length={line_len:.2f}mm"
                mode = "lines"
            else:  # Arc (<= 90 deg quadrant arc)
                cx = seg.c.x if hasattr(seg.c, "x") else seg.c[0]
                cy = seg.c.y if hasattr(seg.c, "y") else seg.c[1]
                radius = getattr(seg, "r", getattr(seg, "radius", 0.0))

                a0 = math.atan2(p0y - cy, p0x - cx)
                a1 = math.atan2(p1y - cy, p1x - cx)

                direction = getattr(seg, "direction", getattr(seg, "dir", 1))
                sweep = (a1 - a0) if direction == 1 else (a0 - a1)
                sweep = (sweep + 2 * math.pi) % (2 * math.pi)
                if direction != 1:
                    sweep = -sweep

                xs, ys = [], []
                for step in range(11):
                    theta = a0 + (step / 10.0) * sweep
                    xs.append(cx + radius * math.cos(theta))
                    ys.append(cy + radius * math.sin(theta))

                info_text = f"<b>Arc</b> [{edge_ref}]<br>Radius={radius:.2f}mm"
                mode = "lines+markers"

            fig.add_trace(go.Scatter(
                x=xs, y=ys,
                mode=mode,
                marker=dict(size=3) if mode == "lines+markers" else None,
                line=dict(color=color, width=width),
                hoverinfo="text",
                text=info_text,
                customdata=[edge_ref] * len(xs),
                showlegend=False,
            ))
    else:
        # Fallback to mock CAD edges
        for edge in state.cad_edges:
            xs = [p[0] for p in edge.points]
            ys = [p[1] for p in edge.points]
            is_selected = edge.edge_id == state.selected_edge_id
            fig.add_trace(go.Scatter(
                x=xs, y=ys,
                mode="lines+markers" if edge.edge_type == "ARC" else "lines",
                line=dict(color="#facc15" if is_selected else "#94a3b8", width=4.5 if is_selected else 2.5),
                hoverinfo="text",
                text=f"<b>{edge.label}</b> (ID #{edge.edge_id})<br>{edge.info}",
                customdata=[edge.edge_id] * len(xs),
                showlegend=False,
            ))

    # --- cam_gui.py: inside build_plotly_figure(), update fig.update_layout ---
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="#18181b",
        plot_bgcolor="#18181b",
        margin=dict(l=30, r=30, t=40, b=30),
        showlegend=False,
        dragmode="pan",
        uirevision="constant",
        # PRESERVES user zoom & pan position across selections!
        hoverdistance=20,  # Snaps hover/click to nearest curve within 20px
        xaxis=dict(
            scaleanchor="y",
            scaleratio=1,
            gridcolor="#27272a",
            zerolinecolor="#3f3f46"
        ),
        yaxis=dict(gridcolor="#27272a", zerolinecolor="#3f3f46"),
        title=dict(
            text=f"CAD Face & Fixtures — {parent.face_name}",
            font=dict(color="#f4f4f5", size=14)
        ),
    )
    return fig

def update_cam_plot(fig: plt.Figure) -> None:
    fig.clear()
    fig.patch.set_facecolor("#18181b")
    ax = fig.add_subplot(111)
    ax.set_facecolor("#18181b")

    parent = state.active_parent

    # 1. Stock Blank
    w = parent.max_x - parent.min_x
    h = parent.max_y - parent.min_y
    rect = plt.Rectangle(
        (parent.min_x, parent.min_y), w, h, fill=False,
        edgecolor="#71717a", linestyle="--", linewidth=1.5, label="Stock Blank"
    )
    ax.add_patch(rect)

    # 2. Fixtures & Clamps (Child 1)
    for poly in parent.fixture_child.polygons:
        poly_patch = patches.Polygon(
            poly, closed=True, facecolor="#ef4444", alpha=0.3,
            edgecolor="#ef4444", hatch="//", label="Keep-Out Clamp"
        )
        ax.add_patch(poly_patch)

    # 3. Machining Passes
    for child in parent.machining_children:
        if isinstance(child, PocketChild):
            circle = plt.Circle(
                (50.0, 30.0), 15.0, fill=True, color="#38bdf8", alpha=0.25,
                label=f"Pocket (R={child.tool_radius})"
            )
            ax.add_patch(circle)

        elif isinstance(child, CornerPeelChild):
            peel_arc = plt.Circle(
                (80.0, 40.0), 22.0, fill=False, edgecolor="#fb923c", linewidth=2.0, linestyle=":",
                label=f"Peel (Edge #{child.target_edge_id})"
            )
            ax.add_patch(peel_arc)

        elif isinstance(child, FinishWallChild):
            finish_box = plt.Rectangle(
                (parent.min_x + child.tool_radius, parent.min_y + child.tool_radius),
                w - 2.0 * child.tool_radius, h - 2.0 * child.tool_radius,
                fill=False, edgecolor="#4ade80", linestyle="-.", linewidth=1.5,
                label="Finish Wall Pass"
            )
            ax.add_patch(finish_box)

    ax.set_aspect("equal")
    ax.grid(True, linestyle=":", color="#3f3f46", alpha=0.7)
    ax.tick_params(colors="#a1a1aa")
    for spine in ax.spines.values():
        spine.set_color("#3f3f46")

    ax.autoscale()
    ax.legend(loc="upper right", facecolor="#27272a", edgecolor="#3f3f46", labelcolor="#f4f4f5")
    ax.set_title(f"CAM Toolpath Preview — {parent.face_name}", color="#f4f4f5")

# ==============================================================================
# 5. JOB SERIALIZATION & PERSISTENCE (SAVE / RESTORE)
# ==============================================================================

OP_CLASS_MAP: Dict[str, Any] = {
    OpType.POCKET: PocketChild,
    OpType.CORNER_PEEL: CornerPeelChild,
    OpType.FINISH_WALL: FinishWallChild,
}

def serialize_child(child: MachiningChild) -> Dict[str, Any]:
    """Converts any machining child into a clean dictionary."""
    if isinstance(child, PocketChild):
        op_type = OpType.POCKET
    elif isinstance(child, CornerPeelChild):
        op_type = OpType.CORNER_PEEL
    elif isinstance(child, FinishWallChild):
        op_type = OpType.FINISH_WALL
    else:
        # noinspection unreachable-code
        op_type = getattr(child, "op_type", "UNKNOWN")

    child_dict: Dict[str, Any] = {
        "op_type": op_type,
        "op_name": getattr(child, "op_name", ""),
        "is_expanded": getattr(child, "is_expanded", True),
        "params": {},
    }

    # Extract primary parameters
    for f in getattr(child, "__dataclass_fields__", {}):
        if f not in ("op_name", "is_expanded", "advanced"):
            child_dict["params"][f] = getattr(child, f)

    # Extract advanced parameters if present
    if hasattr(child, "advanced"):
        adv = getattr(child, "advanced")
        child_dict["advanced"] = {
            f: getattr(adv, f) for f in getattr(adv, "__dataclass_fields__", {})
        }

    return child_dict

def deserialize_child(data: Dict[str, Any]) -> Optional[MachiningChild]:
    """Reconstructs a child card using default values, applying only known keys."""
    op_type = data.get("op_type")
    if not isinstance(op_type, str):
        return None
    cls = OP_CLASS_MAP.get(op_type)
    if not cls:
        print(f"Warning: Unknown operation type '{op_type}' in save file. Skipping.")
        return None

    # 1. Instantiate with all defaults
    child = cls()
    child.op_name = data.get("op_name", getattr(child, "op_name", ""))
    child.is_expanded = data.get("is_expanded", True)

    # 2. Populate primary parameters safely (ignore removed/unknown keys)
    params = data.get("params", {})
    for k, v in params.items():
        if hasattr(child, k):
            setattr(child, k, v)

    # 3. Populate advanced parameters safely
    if hasattr(child, "advanced") and "advanced" in data:
        adv = getattr(child, "advanced")
        for k, v in data["advanced"].items():
            if hasattr(adv, k):
                setattr(adv, k, v)

    return child

def serialize_job(app_state: AppState) -> Dict[str, Any]:
    """Serializes the complete CAM recipe to a JSON-compatible dictionary."""
    parents_data: List[Dict[str, Any]] = []

    for p in app_state.parents:
        p_dict = {
            "face_name": p.face_name,
            "part_name": p.part_name,
            "rotation_deg": p.rotation_deg,
            "ref_origin": p.ref_origin,
            "custom_ref_pt": list(p.custom_ref_pt),
            "origin_pt": list(p.origin_pt),
            "origin_offset": list(p.origin_offset),
            "z_top": p.z_top,
            "z_bottom": p.z_bottom,
            "stock": [p.min_x, p.min_y, p.max_x, p.max_y],
            "loops": [p.outer_loop_count, p.island_loop_count],
            "is_expanded": p.is_expanded,
            "raw_cad_data": p.raw_cad_data,
            "fixture": {
                "fixtures": p.fixture_child.fixtures,
                "clamps": p.fixture_child.clamps,
                "keepout_margin": p.fixture_child.keepout_margin,
                "is_expanded": p.fixture_child.is_expanded,
                "raw_fixture_data": p.fixture_child.raw_fixture_data,
                "min_x": p.fixture_child.min_x,
                "max_x": p.fixture_child.max_x,
                "min_y": p.fixture_child.min_y,
                "max_y": p.fixture_child.max_y,
                "z_top": p.fixture_child.z_top,
                "raw_clamps_data": p.fixture_child.raw_clamps_data,
                "clamp_z_max": p.fixture_child.clamp_z_max,
            },
            "children": [serialize_child(c) for c in p.machining_children],
        }
        parents_data.append(p_dict)

    return {
        "version": 1.0,
        "active_parent_idx": app_state.active_parent_idx,
        "parents": parents_data,
    }

def deserialize_job(app_state: AppState, job_data: Dict[str, Any]) -> None:
    """Restores the full CAM recipe into application state."""
    loaded_parents: List[FaceSetupParent] = []

    for p_data in job_data.get("parents", []):
        p = FaceSetupParent()
        p.face_name = p_data.get("face_name", p.face_name)
        p.part_name = p_data.get("part_name", p.part_name)
        p.rotation_deg = p_data.get("rotation_deg", p.rotation_deg)
        p.ref_origin = p_data.get("ref_origin", p.ref_origin)
        raw_pt =tuple(p_data.get("custom_ref_pt", [0.0, 0.0]))
        p.custom_ref_pt = (float(raw_pt[0]), float(raw_pt[1]))
        p.z_top = p_data.get("z_top", p.z_top)
        p.z_bottom = p_data.get("z_bottom", p.z_bottom)
        p.is_expanded = p_data.get("is_expanded", True)

        stock = p_data.get("stock", [0.0, 0.0, 100.0, 60.0])
        p.min_x, p.min_y, p.max_x, p.max_y = stock[0], stock[1], stock[2], stock[3]

        loops = p_data.get("loops", [1, 0])
        p.outer_loop_count, p.island_loop_count = loops[0], loops[1]

        # Restore CAD Geometry & reconstruct Line / Arc segments
        raw_cad = p_data.get("raw_cad_data")
        if raw_cad:
            attach_cad_face_to_parent(p, raw_cad, part_name=p.part_name)
            derive_parent_geometry(p)

        # Restore Fixtures & Clamps
        fc_data = p_data.get("fixture", {})
        p.fixture_child.fixtures = fc_data.get("fixtures", [])
        p.fixture_child.clamps = fc_data.get("clamps", [])
        p.fixture_child.keepout_margin = fc_data.get("keepout_margin", 1.0)
        p.fixture_child.is_expanded = fc_data.get("is_expanded", True)
        p.fixture_child.min_x = fc_data.get("min_x", 0.0)
        p.fixture_child.max_x = fc_data.get("max_x", 0.0)
        p.fixture_child.min_y = fc_data.get("min_y", 0.0)
        p.fixture_child.max_y = fc_data.get("max_y", 0.0)
        p.fixture_child.z_top = fc_data.get("z_top", 0.0)

        raw_fixture = fc_data.get("raw_fixture_data")
        if raw_fixture:
            p.fixture_child.raw_fixture_data = raw_fixture
            derive_fixture_geometry(p)

        raw_clamps = fc_data.get("raw_clamps_data")
        if raw_clamps:
            p.fixture_child.raw_clamps_data = raw_clamps
            derive_clamps_geometry(p)

        # Restore Child Machining Operations
        p.machining_children = []
        for c_data in p_data.get("children", []):
            child_obj = deserialize_child(c_data)
            if child_obj:
                p.machining_children.append(child_obj)

        p.ref_origin = p_data.get("ref_origin", p.ref_origin)
        raw_pt = tuple(p_data.get("custom_ref_pt", [0.0, 0.0]))

        p.custom_ref_pt = (float(raw_pt[0]), float(raw_pt[1]))
        orig_pt = tuple(p_data.get("origin_pt", [0.0, 0.0]))

        p.origin_pt = (float(orig_pt[0]), float(orig_pt[1]))
        orig_off = tuple(p_data.get("origin_offset", [0.0, 0.0]))
        p.origin_offset = (float(orig_off[0]), float(orig_off[1]))

        loaded_parents.append(p)

    if loaded_parents:
        app_state.parents = loaded_parents
        app_state.active_parent_idx = min(
            job_data.get("active_parent_idx", 0), len(loaded_parents) - 1
        )
# --- cam_gui.py: inside # 5. JOB SERIALIZATION & PERSISTENCE ---

def pick_save_file() -> Optional[str]:
    """Opens a native Windows Save As dialog brought to the front."""
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    file_path = filedialog.asksaveasfilename(
        title="Save CAM Recipe",
        defaultextension=".json",
        filetypes=[("CAM Recipe JSON", "*.json"), ("All Files", "*.*")],
    )
    root.destroy()
    return file_path if file_path else None

def pick_open_file() -> Optional[str]:
    """Opens a native Windows Open File dialog brought to the front."""
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    file_path = filedialog.askopenfilename(
        title="Open CAM Recipe",
        filetypes=[("CAM Recipe JSON", "*.json"), ("All Files", "*.*")],
    )
    root.destroy()
    return file_path if file_path else None

# ==============================================================================
# 6. MAIN GUI APPLICATION
# ==============================================================================

@ui.page("/")
def main_page() -> None:
    ui.dark_mode().enable()

    ui.add_head_html("""
    <style>
        .no-stepper input::-webkit-outer-spin-button,
        .no-stepper input::-webkit-inner-spin-button {
            -webkit-appearance: none !important;
            margin: 0 !important;
        }
        .no-stepper input[type=number] {
            -moz-appearance: textfield !important;
        }
    </style>
    """)

    # Title Bar
    with ui.row().classes("w-full items-center justify-between q-px-md q-py-xs bg-zinc-900 border-b border-zinc-800"):
        with ui.row().classes("items-center gap-2"):
            ui.icon("layers", color="primary").classes("text-2xl")
            ui.label("CAM Recipe Builder").classes("text-h6 font-bold text-zinc-100")
        status_label = ui.label(state.status_message).classes("text-caption text-zinc-400 font-mono")

    # Main Two-Column View
    with ui.row().classes("w-full h-[calc(100vh-65px)] no-wrap gap-4 q-pa-md"):

        # ======================================================================
        # LEFT COLUMN: Pinned Header + Scrollable Job Recipe
        # ======================================================================
        with ui.column().classes("w-5/12 h-full flex flex-col no-wrap bg-zinc-900/60 p-3 rounded-lg border border-zinc-800"):

            # Asynchronous Windows File Dialog Handlers
            async def on_save_clicked() -> None:
                file_path = await run.io_bound(pick_save_file)
                if not file_path:
                    return
                try:
                    job_dict = serialize_job(state)
                    with open(file_path, "w", encoding="utf-8") as f:
                        tmp = format_points_only(jsonPretty(job_dict), max_points=None)
                        f.write(tmp)
                    filename = Path(file_path).name
                    ui.notify(f"Saved: {filename}", color="positive", position="top")
                except Exception as err:
                    ui.notify(f"Save failed: {err}", color="negative", position="top")

            async def on_load_clicked() -> None:
                file_path = await run.io_bound(pick_open_file)
                if not file_path:
                    return
                try:
                    with open(file_path, "r", encoding="utf-8") as f:
                        job_dict = json.load(f)
                    deserialize_job(state, job_dict)
                    refresh_ui()
                    filename = Path(file_path).name
                    ui.notify(f"Loaded: {filename}", color="info", position="top")
                except Exception as err:
                    ui.notify(f"Load failed: {err}", color="negative", position="top")

            # Title Bar (Save & Open Horizontally on Top)
            with ui.row().classes("w-full items-center justify-between q-px-md q-py-xs bg-zinc-900 border-b border-zinc-800"):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("layers", color="primary").classes("text-xl")
                    ui.label("CAM Recipe Builder").classes("text-h6 font-bold text-zinc-100")
                    ui.separator().props("vertical").classes("q-mx-sm h-6")

                    # Top-Line File Buttons
                    ui.button("Save As...", icon="save", on_click=on_save_clicked).props("dense outline color=positive size=sm")
                    ui.button("Open...", icon="folder_open", on_click=on_load_clicked).props("dense outline color=secondary size=sm")

            status_label = ui.label(state.status_message).classes("text-caption text-zinc-400 font-mono")

            # Pinned Controls
            with ui.column().classes("w-full gap-2 shrink-0 q-pb-sm border-b border-zinc-800"):
                ui.label("Alibre Design Actions").classes("text-subtitle2 font-bold text-zinc-300")

                with ui.row().classes("w-full items-center gap-2 no-wrap"):
                    query_select = ui.select(
                        options=[GET_PART, GET_FIXTURE, GET_CLAMPS, GET_CUSTOM_REF, PING_BRIDGE],
                        value=GET_PART,
                    ).classes("grow").props("dense outlined dark")

                    ui.button("Execute", on_click=lambda: execute_alibre_action(query_select.value)).props(
                        "dense unelevated color=primary icon=play_arrow"
                    )

                # Centralized Creation Toolbar
                with ui.row().classes("w-full items-center justify-between q-mt-xs"):
                    active_target_label = ui.label(f"Targeting: PARENT #{state.active_parent_idx + 1} ({state.active_parent.face_name})").classes(
                        "text-xs font-bold text-indigo-400 font-mono truncate"
                    )
                    with ui.row().classes("gap-1 shrink-0"):
                        ui.button("Expand All", on_click=lambda: set_all_expanded(True)).props("dense flat size=xs text-color=zinc-400")
                        ui.button("Collapse All", on_click=lambda: set_all_expanded(False)).props("dense flat size=xs text-color=zinc-400")

                with ui.row().classes("w-full gap-2 items-center bg-zinc-950/80 q-pa-xs rounded border border-zinc-800"):
                    ui.button("+ Face Setup", on_click=lambda: add_parent_face()).props("dense outline size=sm color=primary icon=add")

                    with ui.dropdown_button("+ Add Pass", icon="playlist_add").props("dense outline size=sm color=secondary"):
                        ui.item("HSM Pocket", on_click=lambda: add_pass_to_active(PocketChild()))
                        ui.item("Corner Peel", on_click=lambda: add_pass_to_active(CornerPeelChild(target_edge_id=state.selected_edge_id)))
                        ui.item("Finish Wall", on_click=lambda: add_pass_to_active(FinishWallChild()))

            # Scrolling Container for Parents & Children Cards
            with ui.scroll_area().classes("w-full grow q-mt-sm pr-2"):
                recipe_container = ui.column().classes("w-full gap-3")

        # ======================================================================
        # RIGHT COLUMN: Tabbed Output (Plotly CAD, Matplotlib CAM, Script)
        # ======================================================================
        with ui.column().classes("w-7/12 h-full flex flex-col no-wrap bg-zinc-900/60 p-3 rounded-lg border border-zinc-800"):

            with ui.tabs().classes("w-full shrink-0") as tabs:
                tab_cad = ui.tab("CAD & Fixtures (Plotly)", icon="draw")
                tab_cam = ui.tab("CAM Verification", icon="route")
                tab_code = ui.tab("Command File & G-Code", icon="code")

            with ui.tab_panels(tabs, value=tab_cad).classes("w-full grow bg-transparent p-0"):

                # TAB 1: Plotly Interactive CAD
                with ui.tab_panel(tab_cad).classes("w-full h-full p-0 flex flex-col"):
                    plotly_dict = build_plotly_figure().to_plotly_json()
                    plotly_dict['config'] = {
                        'scrollZoom': True,
                        'displayModeBar': True,
                        'displaylogo': False,
                        'modeBarButtonsToRemove': ['lasso2d', 'select2d'],
                    }
                    cad_plot = ui.plotly(plotly_dict).classes(
                        "w-full grow min-h-[400px]"
                    )

                    cad_plot.on("plotly_click", lambda e: on_edge_clicked(e))

                    with ui.row().classes(
                            "w-full justify-between items-center q-px-sm q-py-xs bg-zinc-950/70 border-t border-zinc-800"
                    ):
                        selection_info = ui.label("No edge selected").classes(
                            "text-caption text-zinc-300 font-mono"
                        )
                        ui.button(
                            "Clear Selection",
                            on_click=lambda: clear_selection()
                        ).props("dense flat color=grey")

                # TAB 2: Matplotlib Verification
                with ui.tab_panel(tab_cam).classes("w-full h-full p-0 flex flex-col"):
                    cam_plot = ui.matplotlib(figsize=(6, 4)).classes("w-full grow shadow-sm rounded-borders")
                    cam_fig_internal = cam_plot.figure

                # TAB 3: Script Output
                with ui.tab_panel(tab_code).classes("w-full h-full p-0 flex flex-col gap-2"):
                    ui.label("Control File Script (cmd arg1 ...):").classes("text-caption text-zinc-300 font-bold")
                    script_area = ui.textarea().classes("w-full grow font-mono text-xs bg-zinc-950").props("readonly outlined dark")

    # ==========================================================================
    # 7. CONTROLLER HELPERS
    # ==========================================================================

        # --- cam_gui.py: inside main_page() -> 7. CONTROLLER HELPERS ---
        def update_cad_plot() -> None:
            """Updates Plotly CAD figure preserving config, scrollZoom, and camera view."""
            fig_dict = build_plotly_figure().to_plotly_json()
            fig_dict['config'] = {
                'scrollZoom': True,
                'displayModeBar': True,
                'displaylogo': False,
                'modeBarButtonsToRemove': ['lasso2d', 'select2d'],
            }
            cad_plot.figure = fig_dict
            cad_plot.update()

        def refresh_ui() -> None:
            script_lines: List[str] = []
            for p in state.parents:
                script_lines.append(p.to_command_string())
            script_area.value = "\n\n".join(script_lines)

            active_target_label.text = f"Targeting: PARENT #{state.active_parent_idx + 1} ({state.active_parent.face_name})"

            update_cam_plot(cam_fig_internal)
            cam_plot.update()

            # Update CAD Plotly figure cleanly
            update_cad_plot()

            recipe_container.clear()
            with recipe_container:
                for p_idx, p in enumerate(state.parents):
                    render_parent_face_card(p_idx, p)

        def on_edge_clicked(e: events.GenericEventArguments) -> None:
            if not e.args or "points" not in e.args or not e.args["points"]:
                return

            pt_data = e.args["points"][0]
            if "customdata" in pt_data:
                picked_ref = str(pt_data["customdata"])
                state.active_parent.selected_edge_ref = picked_ref
                selection_info.text = f"Selected: Alibre Edge [{picked_ref}]"

                # Re-render with active edge highlighted while keeping zoom & config intact
                update_cad_plot()

        def clear_selection() -> None:
            state.active_parent.selected_edge_ref = None
            state.selected_edge_id = None
            selection_info.text = "No edge selected"

            # Re-render cleanly
            update_cad_plot()

    def set_all_expanded(expanded: bool) -> None:
        for p in state.parents:
            p.is_expanded = expanded
            p.fixture_child.is_expanded = expanded
            for c in p.machining_children:
                c.is_expanded = expanded
        refresh_ui()

    def toggle_parent_expanded(p: FaceSetupParent, idx: int) -> None:
        p.is_expanded = not p.is_expanded
        state.active_parent_idx = idx
        refresh_ui()

    def toggle_fixture_expanded(fc: FixtureChild) -> None:
        fc.is_expanded = not fc.is_expanded
        refresh_ui()

    def toggle_child_expanded(child: MachiningChild) -> None:
        child.is_expanded = not child.is_expanded
        refresh_ui()

    def select_active_parent(idx: int) -> None:
        state.active_parent_idx = idx
        refresh_ui()

    def add_parent_face() -> None:
        new_num = len(state.parents) + 1
        new_parent = FaceSetupParent(face_name=f"Face #{new_num}")
        state.parents.append(new_parent)
        state.active_parent_idx = len(state.parents) - 1
        refresh_ui()

    def add_pass_to_active(new_child: MachiningChild) -> None:
        target_p = state.active_parent
        target_p.is_expanded = True
        target_p.machining_children.append(new_child)
        refresh_ui()

    def move_parent(idx: int, direction: int) -> None:
        new_idx = idx + direction
        if 0 <= new_idx < len(state.parents):
            item = state.parents.pop(idx)
            state.parents.insert(new_idx, item)
            state.active_parent_idx = new_idx
            refresh_ui()

    # --------------------------------------------------------------------------
    # REUSABLE "ARE YOU SURE?" CONFIRMATION DIALOG
    # --------------------------------------------------------------------------
    def confirm_delete(prompt_text: str, on_confirmed: Callable[[], None]) -> None:
        with ui.dialog() as dialog, ui.card().classes("w-80 bg-zinc-900 border border-zinc-700 p-4"):
            ui.label("Confirm Delete").classes("text-subtitle1 font-bold text-red-400")
            ui.label(prompt_text).classes("text-sm text-zinc-300 q-my-sm")

            def do_confirm() -> None:
                dialog.close()
                on_confirmed()

            with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                ui.button("Cancel", on_click=dialog.close).props("dense flat color=grey")
                ui.button("Delete", on_click=do_confirm).props("dense color=negative")

        dialog.open()

    def request_delete_parent(idx: int) -> None:
        if len(state.parents) <= 1:
            ui.notify("Cannot delete the only remaining face setup!", color="warning")
            return
        p_name = state.parents[idx].face_name
        confirm_delete(
            f"Are you sure you want to delete PARENT #{idx + 1} ({p_name}) and all its passes?",
            lambda: execute_delete_parent(idx),
        )

    def execute_delete_parent(idx: int) -> None:
        state.parents.pop(idx)
        state.active_parent_idx = max(0, idx - 1)
        refresh_ui()

    def request_delete_child(parent: FaceSetupParent, idx: int) -> None:
        child_num = idx + 2
        confirm_delete(
            f"Are you sure you want to delete CHILD #{child_num}?",
            lambda: execute_delete_child(parent, idx),
        )

    def execute_delete_child(parent: FaceSetupParent, idx: int) -> None:
        parent.machining_children.pop(idx)
        refresh_ui()

    def update_parent_param(p: FaceSetupParent, attr: str, val: float) -> None:
        setattr(p, attr, val)
        refresh_ui()

    def update_stock_dimension(p: FaceSetupParent, dim: str, val: float) -> None:
        if dim == "width":
            p.max_x = p.min_x + val
        elif dim == "height":
            p.max_y = p.min_y + val
        refresh_ui()

    def update_fixture_margin(fc: FixtureChild, margin_val: float) -> None:
        fc.keepout_margin = margin_val
        refresh_ui()

    def on_child_param_change(child_obj: MachiningChild, attr: str, val: Any) -> None:
        setattr(child_obj, attr, val)
        refresh_ui()

    def move_child(p: FaceSetupParent, idx: int, direction: int) -> None:
        children = p.machining_children
        new_idx = idx + direction
        if 0 <= new_idx < len(children):
            item = children.pop(idx)
            children.insert(new_idx, item)
            refresh_ui()

    def assign_edge_to_child(child: CornerPeelChild) -> None:
        if state.selected_edge_id is None:
            ui.notify("Please click an edge in the CAD view first!", color="warning", position="top")
            return
        child.target_edge_id = state.selected_edge_id
        refresh_ui()

    def execute_alibre_action(action: str) -> None:
        resp = callAlibreDLL(action)
        if resp is None:
            return
        # result, segData = resp
        status = resp.get("status", "unknown")
        if status != "ok":
            return
        jsonData = resp.get("entities", None)
        part_name = resp.get("part", None)
        print("part", part_name)
        # --- cam_gui.py: inside execute_alibre_action (main_page) ---
        cad_data = None
        if isinstance(jsonData, str):
            try:
                cad_data = json.loads(jsonData)
            except JSONDecodeError as e:
                print("JSONDecodeError", e)
            except TypeError as e:
                print("TypeError", e)
        elif isinstance(jsonData, (dict, list)):
            cad_data = resp
        print("\nexecute_alibre_action")
        print(jsonPretty(cad_data))
        print("***")
        stdout.flush()
        # +++
        p = state.active_parent
        if action == GET_PART:
            if cad_data:
                # target_parent = p

                # ==============================================================
                # >>> INITIAL ROTATION CHECK <<<
                # If target_parent.rotation_deg != 0:
                #     cad_data = my_rotate_json(cad_data, target_parent.rotation_deg)
                # ==============================================================

                attach_cad_face_to_parent(p, cad_data, part_name)
                seg_count = len(p.segments)
                state.status_message = (
                    f"Alibre: Loaded {seg_count} segments across "
                    f"{p.outer_loop_count} outer / "
                    f"{p.island_loop_count} island loops."
                )
            else:
                state.load_mock_cad_face()
                state.status_message = "Alibre: Connected (Loaded fallback geometry)."

        elif action == GET_FIXTURE:
            if cad_data:
                add_cad_to_fixture_child(p, cad_data, part_name)
            else:
                # Load static or vise fixture boundaries into fixtures list
                vise_poly = [(0.0, -15.0), (100.0, -15.0), (100.0, 0.0), (0.0, 0.0)]
                p.fixture_child.fixtures = [vise_poly]
                state.status_message = "Alibre: Fixture geometry loaded."

        elif action == GET_CLAMPS:
            if cad_data:
                add_clamps_to_fixture_child(p, cad_data)
                count = len(p.fixture_child.clamps)
                z_max = p.fixture_child.clamp_z_max
                state.status_message = f"Alibre: Loaded {count} clamp(s) [Max Z={z_max:.2f}]."
            else:
                # Dedicated action to populate clamps list
                clamp_poly = [(68.0, 52.0), (75.5, 52.0), (75.5, 65.0), (68.0, 65.0)]
                p.fixture_child.clamps = [clamp_poly]
                state.status_message = "Alibre: 1 Clamp polygon loaded."

        elif action == GET_CUSTOM_REF:
            if cad_data:
                lines : list = []
                center: Point | None = None
                ref: Point | None = None
                for val in cad_data["entities"]:
                    t = val["type"]
                    if  t == "LINE":
                        p0 = val["p1"][0:2]
                        p1 = val["p2"][0:2]
                        if p0[0] - p1[0] < MIN_D and p0[1] - p1[1] < MIN_D:
                            ref = Point(p0[0], p0[1])
                            break
                        lines.append((Line(p0, p1)))
                    elif t == "CIRCLE":
                        center = Point(val["center"][0], val["center"][1])
                if len(lines) == 2:
                    l0 = lines[0]
                    l1 = lines[1]
                    if hypot(l0.p0.x - l1.p1.x, l0.p0.y - l1.p1.y) < MIN_D:
                        ref = l0.p0
                    elif hypot(l1.p0.x - l0.p1.x, l1.p0.y - l0.p1.y) < MIN_D:
                        ref = l1.p1
                elif center is not None:
                    ref = center
                if ref is not None:
                    p.custom_ref_pt = (ref.x, ref.y)
                    p.ref_origin = RefOrigin.CUSTOM
                    p.custom_ref_pt = (round(float(ref.x), 3), round(float(ref.y), 3))
                    derive_parent_geometry(p)
                    state.status_message = f"Alibre: Reference point ({ref.x:.2f}, {ref.x:.2f}) set."
                else:
                    state.status_message = "Alibre: Reference point not found."
            else:
                # Query custom reference origin from selected vertex/point in Alibre
                ref_x, ref_y = resp.get("x", 0.0), resp.get("y", 0.0)
                p.ref_origin = RefOrigin.CUSTOM
                p.custom_ref_pt = (round(float(ref_x), 3), round(float(ref_y), 3))
                state.status_message = f"Alibre: Set custom reference position to ({ref_x:.2f}, {ref_y:.2f})."

        elif action == PING_BRIDGE:
            state.status_message = f"Alibre Bridge: {resp if resp else 'Pong (Connected)'}."

        status_label.text = state.status_message
        ui.notify(state.status_message, color="positive", position="top-right")
        refresh_ui()

    # --------------------------------------------------------------------------
    # MODAL DIALOG: Advanced Machining Settings
    # --------------------------------------------------------------------------
    def open_advanced_dialog(child: Union[PocketChild, CornerPeelChild], idx: int) -> None:
        adv = child.advanced
        with ui.dialog() as dialog, ui.card().classes("w-96 bg-zinc-900 border border-zinc-700 p-4"):
            ui.label(f"Advanced Machining: Child #{idx + 2}").classes("text-subtitle1 font-bold text-zinc-100")

            def update_adv_float(attr: str, val: float) -> None:
                setattr(adv, attr, val)

            def update_adv_int(attr: str, val: int) -> None:
                setattr(adv, attr, val)

            with ui.column().classes("w-full gap-2 q-my-sm"):
                ui.label("Speeds & Feeds").classes("text-caption font-bold text-zinc-400")
                ui.number("Spindle RPM", value=adv.spindle_rpm, on_change=lambda e: update_adv_int("spindle_rpm", int(e.value or 0))).props("dense outlined dark")
                ui.number("Rough Feed (mm/min)", value=adv.feed_rough, on_change=lambda e: update_adv_float("feed_rough", float(e.value or 0.0))).props("dense outlined dark")
                ui.number("Finish Feed (mm/min)", value=adv.feed_finish, on_change=lambda e: update_adv_float("feed_finish", float(e.value or 0.0))).props("dense outlined dark")
                ui.number("Plunge Feed (mm/min)", value=adv.feed_plunge, on_change=lambda e: update_adv_float("feed_plunge", float(e.value or 0.0))).props("dense outlined dark")

                ui.separator().classes("bg-zinc-800 q-my-xs")
                ui.label("Depths & Clearance").classes("text-caption font-bold text-zinc-400")
                ui.number("Z Stepdown (mm)", value=adv.z_stepdown, on_change=lambda e: update_adv_float("z_stepdown", float(e.value or 0.0))).props("dense outlined dark")
                ui.number("Helical Ramp (deg)", value=adv.ramp_angle_deg, on_change=lambda e: update_adv_float("ramp_angle_deg", float(e.value or 0.0))).props("dense outlined dark")
                ui.number("Safe Z Clearance (mm)", value=adv.z_safe, on_change=lambda e: update_adv_float("z_safe", float(e.value or 0.0))).props("dense outlined dark")

            def on_dialog_done() -> None:
                dialog.close()
                refresh_ui()

            with ui.row().classes("w-full justify-end q-mt-md"):
                ui.button("Done", on_click=on_dialog_done).props("dense color=primary")

        dialog.open()

    # --------------------------------------------------------------------------
    # RENDER PARENT FACE SETUP & NESTED CHILDREN
    # --------------------------------------------------------------------------
    def render_parent_face_card(p_idx: int, p: FaceSetupParent) -> None:
        is_active = p_idx == state.active_parent_idx
        border_color = "border-indigo-500 shadow-indigo-500/10 shadow-lg" if is_active else "border-zinc-800"

        with ui.card().classes(f"w-full bg-zinc-950 border-2 {border_color} rounded-lg q-pa-sm shadow-md"):

            # PARENT HEADER ROW
            with ui.row().classes(
                    "w-full items-center justify-between no-wrap q-px-xs"
            ):
                with ui.row().classes("items-center gap-1 cursor-pointer grow").on(
                        'click',
                        lambda p_obj=p, i=p_idx: toggle_parent_expanded(p_obj, i)
                ):
                    ui.icon(
                        "expand_more" if p.is_expanded else "chevron_right",
                        color="primary"
                    ).classes("text-md")

                    # Display Parent #, Face Name, and Part Name once loaded
                    part_badge = f" [{p.part_name}]" if p.part_name else ""
                    ui.label(f"PARENT #{p_idx + 1}: {p.face_name}{part_badge}").classes(
                        "text-xs font-bold text-indigo-400"
                    )
                    if is_active:
                        ui.badge("ACTIVE", color="indigo").props(
                            "text-color=white size=xs"
                        )
                    if not p.is_expanded:
                        pass_count = len(p.machining_children)
                        ui.label(
                            f"({pass_count} passes) — Z:[{p.z_top} to {p.z_bottom}]"
                        ).classes("text-xs text-zinc-400 truncate")

                # Move Parent & Delete Parent (With Confirmation)
                with ui.row().classes("items-center gap-1 shrink-0"):
                    if not is_active:
                        ui.button("Select", on_click=lambda i=p_idx: select_active_parent(i)).props("dense flat size=xs color=primary")
                    ui.button("▲", on_click=lambda i=p_idx: move_parent(i, -1)).props("dense flat round size=xs")
                    ui.button("▼", on_click=lambda i=p_idx: move_parent(i, 1)).props("dense flat round size=xs")
                    ui.button("✕", on_click=lambda i=p_idx: request_delete_parent(i)).props("dense flat round size=xs color=red")

            # PARENT BODY
            if p.is_expanded:
                with ui.column().classes("w-full q-mt-xs q-px-xs gap-2 border-t border-zinc-900 q-pt-xs"):
                    with ui.row().classes("w-full gap-2 items-center"):
                        ui.number("Z Top", value=p.z_top, on_change=lambda e, p_obj=p: update_parent_param(p_obj, "z_top", float(e.value or 0.0))).classes("w-16 no-stepper").props("dense outlined dark")
                        ui.number("Z Floor", value=p.z_bottom, on_change=lambda e, p_obj=p: update_parent_param(p_obj, "z_bottom", float(e.value or 0.0))).classes("w-16 no-stepper").props("dense outlined dark")
                        ui.number("Stock W", value=p.max_x - p.min_x, on_change=lambda e, p_obj=p: update_stock_dimension(p_obj, "width", float(e.value or 0.0))).classes("w-20 no-stepper").props("dense outlined dark")
                        ui.number("Stock H", value=p.max_y - p.min_y, on_change=lambda e, p_obj=p: update_stock_dimension(p_obj, "height", float(e.value or 0.0))).classes("w-20 no-stepper").props("dense outlined dark")

                        # Reference Origin Dropdown
                        ref_options = [
                            RefOrigin.NONE,
                            RefOrigin.LOWER_LEFT,
                            RefOrigin.LOWER_RIGHT,
                            RefOrigin.UPPER_LEFT,
                            RefOrigin.UPPER_RIGHT,
                            RefOrigin.CENTER,
                            RefOrigin.CUSTOM,
                        ]
                        if p.ref_origin is None or p.ref_origin not in ref_options:
                            p.ref_origin = RefOrigin.NONE

                        # Safe fallback: guarantee value exists in ref_options
                        # if p.ref_origin not in ref_options:
                        #     p.ref_origin = RefOrigin.LOWER_LEFT

                        def on_ref_origin_change( e: events.ValueChangeEventArguments) -> None:
                            #lambda e, p_obj=p: (
                            p.ref_origin = str(e.value)
                            # Re-derive part, fixtures, and clamps translated to the new origin
                            derive_parent_geometry(p)
                            refresh_ui()

                        ui.select(
                            ref_options,
                            value=p.ref_origin,
                            label="Origin Ref",
                            on_change=on_ref_origin_change
                        ).classes("w-32").props("dense outlined dark")

                        # Display custom coords if CUSTOM is selected
                        if p.ref_origin == RefOrigin.CUSTOM:
                            ui.label(f"Ref: ({p.custom_ref_pt[0]:.2f}, {p.custom_ref_pt[1]:.2f})").classes("text-xs font-mono text-cyan-400 font-bold")
                        elif p.ref_origin != RefOrigin.NONE:
                            ui.label(f"Shift: ({p.origin_offset[0]:.2f}, {p.origin_offset[1]:.2f})").classes("text-xs font-mono text-zinc-400")

                        def on_rotation_change(e: events.ValueChangeEventArguments) -> None:
                            new_angle = int(e.value)
                            p.rotation_deg = new_angle

                            # Re-derive all setup geometry non-destructively from raw_cad_data
                            derive_parent_geometry(p)

                            ui.notify(f"Part rotated to {new_angle}°", color="info")
                            refresh_ui()

                        # Rotation Selector (0, 90, 180, 270)
                        rot_options = [0, 90, 180, 270]
                        if p.rotation_deg not in rot_options:
                            p.rotation_deg = 0

                        ui.select(
                            rot_options,
                            value=p.rotation_deg,
                            label="Rot (°)",
                            on_change=on_rotation_change
                        ).classes("w-24").props("dense outlined dark")

                # CHILDREN CONTAINER
                with ui.column().classes("w-full gap-2 q-mt-xs pl-3 border-l-2 border-indigo-500/30"):
                    render_fixture_child_card(p.fixture_child)
                    for m_idx, child in enumerate(p.machining_children):
                        # render_machining_child_card(p, m_idx, child)
                        if isinstance(child, PocketChild):
                            # Test the new table-driven generator!
                            render_generic_child_card(p, m_idx, child, POCKET_TEMPLATE)
                        else:
                            # Keep the old generator untouched for everything else
                            render_machining_child_card(p, m_idx, child)

    def render_fixture_child_card(fc: FixtureChild) -> None:
        with ui.card().classes("w-full bg-zinc-900 border border-red-500/50 rounded q-pa-xs"):
            with ui.row().classes("w-full items-center justify-between no-wrap q-px-xs"):
                with ui.row().classes("items-center gap-1 cursor-pointer grow").on(
                    'click', lambda fc_obj=fc: toggle_fixture_expanded(fc_obj)
                ):
                    ui.icon("expand_more" if fc.is_expanded else "chevron_right", color="red").classes("text-xs")
                    ui.label("CHILD 1: Fixtures & Clamps (Keep-Outs)").classes("text-xs font-bold text-red-400")
                    if not fc.is_expanded:
                        ui.label(f"— {fc.summary_text()}").classes("text-xs text-zinc-400 truncate")

            if fc.is_expanded:
                with ui.row().classes("w-full gap-2 items-center q-px-xs q-py-xs border-t border-zinc-800"):
                    ui.number(
                        "Safety Margin (mm)", value=fc.keepout_margin,
                        on_change=lambda e, fc_obj=fc: update_fixture_margin(fc_obj, float(e.value or 0.0))
                    ).classes("w-32 no-stepper").props("dense outlined dark")
                    ui.label(f"{len(fc.polygons)} clamp polygon(s) active").classes("text-xs text-zinc-400 italic")

                    ui.label(f"Fixtures: {len(fc.fixtures)}").classes("text-xs text-orange-400 font-mono")
                    ui.label(f"Clamps: {len(fc.clamps)}").classes("text-xs text-red-400 font-mono")

# --- cam_gui.py: inside render_generic_child_card ---

    def render_generic_child_card(
        parent: FaceSetupParent,
        idx: int,
        child: MachiningChild,
        template: OpTemplate
    ) -> None:
        """Table-driven card renderer that builds any operation card from its OpTemplate."""
        child_num = idx + 2

        # Default operation name to child number if empty
        if not getattr(child, "op_name", ""):
            child.op_name = f"Op #{child_num}"

        with ui.card().classes("w-full bg-zinc-950 border border-zinc-800 rounded q-pa-xs"):

            # HEADER ROW (Expansion, Title, Arrows, Delete)
            with ui.row().classes("w-full items-center justify-between no-wrap q-px-xs"):
                with ui.row().classes("items-center gap-1 cursor-pointer grow").on(
                        'click', lambda c=child: toggle_child_expanded(c)
                ):
                    ui.icon("expand_more" if child.is_expanded else "chevron_right", color="grey").classes("text-xs")

                    # 1. FIXED: Show the editable operation name alongside the template title!
                    header_title = ui.label(f"{child.op_name} ({template.title})").classes(f"text-xs font-bold {template.color}")

                    if not child.is_expanded:
                        ui.label(f"— {child.summary_text()}").classes("text-xs text-zinc-400 truncate")

                with ui.row().classes("items-center gap-1 shrink-0"):
                    ui.button("▲", on_click=lambda p_obj=parent, i=idx: move_child(p_obj, i, -1)).props("dense flat round size=xs")
                    ui.button("▼", on_click=lambda p_obj=parent, i=idx: move_child(p_obj, i, 1)).props("dense flat round size=xs")
                    ui.button("✕", on_click=lambda p_obj=parent, i=idx: request_delete_child(p_obj, i)).props("dense flat round size=xs color=red")

            # BODY ROW (Generated dynamically from template)
            if child.is_expanded:
                with ui.row().classes("w-full gap-2 items-center q-px-xs q-py-xs border-t border-zinc-900 flex-wrap"):

                    # 2. FIXED: Update header title live as you type without losing input focus
                    def on_name_input(e: events.ValueChangeEventArguments) -> None:
                        child.op_name = str(e.value)
                        header_title.text = f"{child.op_name} ({template.title})"

                    ui.input(
                        "Op Name",
                        value=child.op_name,
                        on_change=on_name_input
                    ).classes("w-28").props("dense outlined dark")

                    # 3. Inputs on Face
                    for f_def in template.fields:
                        cur_val = getattr(child, f_def.name, f_def.default)

                        if f_def.field_type == FieldType.NUMBER:
                            stepper_class = "" if f_def.show_stepper else "no-stepper"
                            ui.number(
                                f_def.label, value=cur_val,
                                on_change=lambda e, c=child, attr=f_def.name: on_child_param_change(c, attr, float(e.value or 0.0))
                            ).classes(f"{f_def.width} {stepper_class}").props("dense outlined dark")

                        elif f_def.field_type == FieldType.SELECT:
                            ui.select(
                                f_def.options or [], value=cur_val, label=f_def.label,
                                on_change=lambda e, c=child, attr=f_def.name: on_child_param_change(c, attr, str(e.value))
                            ).classes(f_def.width).props("dense outlined dark")

                    # 4. Custom Action Buttons
                    for action in template.actions:
                        ui.button(
                            action.label,
                            on_click=lambda c=child, a_id=action.action_id: handle_child_action(parent, c, a_id)
                        ).props(f"dense outline size=xs color={action.color} icon={action.icon or ''}")

                    # 5. Advanced Settings Button
                    if template.advanced_fields:
                        ui.button(
                            "⚙ Advanced",
                            on_click=lambda c=child, i=idx, t=template: open_generic_advanced_dialog(c, t) # i,
                        ).props("dense outline size=xs color=primary")

        def open_generic_advanced_dialog(
            gChild: MachiningChild,
            # i: int,
            gTemplate: OpTemplate
        ) -> None:
            """Dynamically renders the Advanced modal dialog from template.advanced_fields."""
            adv_obj = getattr(gChild, "advanced", None)
            if adv_obj is None:
                return

            with ui.dialog() as dialog, ui.card().classes(
                    "w-96 bg-zinc-900 border border-zinc-700 p-4"
            ):
                ui.label(f"{gTemplate.title} — Advanced Settings").classes(
                    "text-subtitle1 font-bold text-zinc-100"
                )

                with ui.column().classes("w-full gap-2 q-my-sm"):
                    for fDef in gTemplate.advanced_fields:
                        curVal = getattr(adv_obj, fDef.name, fDef.default)

                        if fDef.field_type == FieldType.NUMBER:
                            ui.number(fDef.label, value=curVal, on_change=lambda e, attr=fDef.name: setattr(adv_obj, attr, float(e.value or 0.0))).classes("w-full").props("dense outlined dark")

                        elif fDef.field_type == FieldType.SELECT:
                            ui.select(fDef.options or [], value=curVal, label=fDef.label, on_change=lambda e, attr=fDef.name: setattr(adv_obj, attr, str(e.value or 0.0))).classes("w-full").props("dense outlined dark")

                def on_dialog_done() -> None:
                    dialog.close()
                    refresh_ui()

                with ui.row().classes("w-full justify-end q-mt-md"):
                    ui.button("Done", on_click=on_dialog_done).props(
                        "dense color=primary"
                    )

            dialog.open()

        # --- cam_gui.py: inside main_page() -> 7. CONTROLLER HELPERS ---

        def handle_child_action(
            rParent: FaceSetupParent,
            rChile: MachiningChild,
            action_id: str
        ) -> None:
            """Centralized action router for template action buttons."""
            if action_id == "gen_gcode":
                # Hook into your G-code generator here!
                # +++
                # reveal_type(cam_fig_internal)
                # camTest(parent.loopList, cam_fig_internal)
                ui.notify(
                    f"Generating G-Code for {rChile.__class__.__name__}...",
                    color="positive"
                )
                # Example: pass parent & child to your generator
                # nc_text = generate_gcode(...)
                # script_area.value = nc_text
                # tabs.set_value(tab_code) # switches to code tab to show result
                # refresh_ui()

                # 1. Draw your CAM toolpath directly onto the figure
                if rParent.rotated_cad_data is not None:
                    rParent.loopList = addPoints(rParent.rotated_cad_data)
                else:
                    rParent.loopList = addPoints(rParent.raw_cad_data)
                camTest(rParent.loopList, cam_fig_internal)

                # 2. Tell the Matplotlib element to redraw in browser
                cam_plot.update()

                # 3. Automatically switch to the "CAM Verification" tab
                tabs.set_value(tab_cam)

            elif action_id == "use_picked_edge":
                if state.active_parent.selected_edge_ref is None:
                    ui.notify(
                        "Please click an edge in the CAD view first!",
                        color="warning"
                    )
                    return
                if hasattr(rChile, "target_edge_id"):
                    rChile.target_edge_id = int(state.active_parent.selected_edge_ref)
                    ui.notify(
                        f"Assigned edge [{state.active_parent.selected_edge_ref}] to operation.",
                        color="info"
                    )
                    refresh_ui()

    def render_machining_child_card(parent: FaceSetupParent, idx: int, child: MachiningChild) -> None:
        child_num = idx + 2
        with ui.card().classes("w-full bg-zinc-950 border border-zinc-800 rounded q-pa-xs"):

            with ui.row().classes("w-full items-center justify-between no-wrap q-px-xs"):
                with ui.row().classes("items-center gap-1 cursor-pointer grow").on(
                    'click', lambda c=child: toggle_child_expanded(c)
                ):
                    ui.icon("expand_more" if child.is_expanded else "chevron_right", color="grey").classes("text-xs")

                    if isinstance(child, PocketChild):
                        label = f"CHILD {child_num}: HSM Pocket"
                        color = "text-emerald-400"
                    elif isinstance(child, CornerPeelChild):
                        label = f"CHILD {child_num}: Corner Peel"
                        color = "text-amber-400"
                    elif isinstance(child, FinishWallChild):
                        label = f"CHILD {child_num}: Finish Wall"
                        color = "text-green-400"

                    ui.label(label).classes(f"text-xs font-bold {color}")
                    if not child.is_expanded:
                        ui.label(f"— {child.summary_text()}").classes("text-xs text-zinc-400 truncate")

                # Move Child & Delete Child (With Confirmation)
                with ui.row().classes("items-center gap-1 shrink-0"):
                    ui.button("▲", on_click=lambda p_obj=parent, i=idx: move_child(p_obj, i, -1)).props("dense flat round size=xs")
                    ui.button("▼", on_click=lambda p_obj=parent, i=idx: move_child(p_obj, i, 1)).props("dense flat round size=xs")
                    ui.button("✕", on_click=lambda p_obj=parent, i=idx: request_delete_child(p_obj, i)).props("dense flat round size=xs color=red")

            if child.is_expanded:
                with ui.row().classes("w-full gap-2 items-center q-px-xs q-py-xs border-t border-zinc-900"):
                    if isinstance(child, PocketChild):
                        ui.number("Tool R", value=child.tool_radius, on_change=lambda e, c=child: on_child_param_change(c, "tool_radius", float(e.value or 0.0))).classes("w-16").props("dense outlined dark")
                        ui.number("Stepover", value=child.stepover, on_change=lambda e, c=child: on_child_param_change(c, "stepover", float(e.value or 0.0))).classes("w-16").props("dense outlined dark")
                        ui.number("Wall Stock", value=child.stock_allowance, on_change=lambda e, c=child: on_child_param_change(c, "stock_allowance", float(e.value or 0.0))).classes("w-16").props("dense outlined dark")
                        ui.select(["climb", "zigzag"], value=child.cut_mode, label="Mode", on_change=lambda e, c=child: on_child_param_change(c, "cut_mode", str(e.value))).classes("w-20").props("dense outlined dark")
                        ui.button("⚙ Advanced", on_click=lambda c=child, i=idx: open_advanced_dialog(c, i)).props("dense outline size=xs color=primary")

                    elif isinstance(child, CornerPeelChild):
                        ui.number("Tool R", value=child.tool_radius, on_change=lambda e, c=child: on_child_param_change(c, "tool_radius", float(e.value or 0.0))).classes("w-16").props("dense outlined dark")
                        ui.number("Stepover", value=child.stepover, on_change=lambda e, c=child: on_child_param_change(c, "stepover", float(e.value or 0.0))).classes("w-16").props("dense outlined dark")
                        ui.select(["climb", "zigzag"], value=child.cut_mode, label="Mode", on_change=lambda e, c=child: on_child_param_change(c, "cut_mode", str(e.value))).classes("w-20").props("dense outlined dark")
                        ui.button("Use Picked Edge", on_click=lambda c=child: assign_edge_to_child(c)).props("dense outline size=xs color=warning icon=touch_app")
                        ui.button("⚙ Advanced", on_click=lambda c=child, i=idx: open_advanced_dialog(c, i)).props("dense outline size=xs color=primary")

                    elif isinstance(child, FinishWallChild):
                        ui.number("Tool R", value=child.tool_radius, on_change=lambda e, c=child: on_child_param_change(c, "tool_radius", float(e.value or 0.0))).classes("w-20").props("dense outlined dark")
                        ui.number("Feed", value=child.feed_finish, on_change=lambda e, c=child: on_child_param_change(c, "feed_finish", float(e.value or 0.0))).classes("w-20").props("dense outlined dark")
                        ui.number("RPM", value=child.spindle_rpm, on_change=lambda e, c=child: on_child_param_change(c, "spindle_rpm", int(e.value or 0.0))).classes("w-20").props("dense outlined dark")

    # Initial Render
    refresh_ui()

# Server runs on Port 8084
setup()
ui.run(title="CAM Recipe Builder", reload=False, port=8084)
