from dataclasses import dataclass # , field
from enum import Enum, auto
import math
import matplotlib.pyplot as plt
from typing import List, Optional, Tuple # , NamedTuple
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPolygon,
    Point as ShapelyPoint,
    Polygon,
)
from shapely.geometry.base import BaseGeometry

from shapely.ops import linemerge, nearest_points, orient
from shapely.algorithms.polylabel import polylabel

from geometry import Point

class SegmentType(Enum):
    SPIRAL_ROUGH = auto()  # Helical entry + Archimedean spiral at Z_pass
    PEEL_ROUGH = auto()  # Advancing peel stroke at Z_pass
    MICRO_LIFT = auto()  # Collision-free XY reposition at Z_pass + micro_lift_z
    FINISH_WALL = auto()  # Tangential arc lead-in + finish wall pass + lead-out

@dataclass
class PathSegment:
    """Self-contained 2D toolpath segment recorded in exact execution order."""
    seg_type: SegmentType
    points: List[Point]
    helix_center: Optional[Point] = None  # Populated for SPIRAL_ROUGH
    helix_radius: float = 0.0  # Populated for SPIRAL_ROUGH
    needs_retract_after: bool = False  # True when next move is disconnected

@dataclass
class ToolMove:
    """Represents one continuous toolpath segment (cutting or micro-lift link)."""
    points: List[Point]
    is_rapid_link: bool = False  # True = micro-lift reposition (+Z), False = cutting at depth

def generate_archimedean_spiral(
        center: Tuple[float, float],
        max_radius: float,
        stepover: float,
        points_per_turn: int = 72,
) -> List[Point]:
    """Generates a true CCW Archimedean spiral from center out to max_radius."""
    cx, cy = center
    if max_radius <= 1e-6:
        return [Point(cx, cy)]

    b = stepover / (2.0 * math.pi)
    max_theta = max_radius / b
    total_steps = max(
        12, int(math.ceil((max_theta / (2.0 * math.pi)) * points_per_turn))
    )

    pts: List[Point] = []
    for i in range(total_steps + 1):
        theta = (i / total_steps) * max_theta
        r = b * theta
        pts.append(Point(cx + r * math.cos(theta), cy + r * math.sin(theta)))

    for i in range(1, points_per_turn + 1):
        theta = max_theta + (i / points_per_turn) * (2.0 * math.pi)
        pts.append(
            Point(cx + max_radius * math.cos(theta), cy + max_radius * math.sin(theta))
        )

    return pts

def extract_peel_arcs(
        cleared_centerline: BaseGeometry,
        poly_rough: BaseGeometry,
        stepover: float,
) -> List[List[Point]]:
    """Extracts clean cutting arcs stepping outward by `stepover` inside `poly_rough`."""
    expanded = cleared_centerline.buffer(stepover, join_style="round").intersection(
        poly_rough
    )
    new_frontier = expanded.boundary.difference(cleared_centerline.buffer(1e-5))

    if new_frontier.is_empty:
        return []

    raw_lines: List[LineString] = []
    if isinstance(new_frontier, LineString):
        raw_lines = [new_frontier]
    elif isinstance(new_frontier, (MultiLineString, GeometryCollection)):
        for geom in new_frontier.geoms:
            if isinstance(geom, LineString):
                raw_lines.append(geom)
            elif isinstance(geom, MultiLineString):
                raw_lines.extend(geom.geoms)

    if not raw_lines:
        return []

    if len(raw_lines) == 1:
        lines = raw_lines
    else:
        merged = linemerge(raw_lines)
        lines = (
            list(merged.geoms)
            if isinstance(merged, MultiLineString)
            else [merged]
        )

    return [
        [Point(x, y) for x, y in line.coords]
        for line in lines
        if line.length > 1e-3
    ]


def enforce_climb_direction(
        arc_pts: List[Point], cleared_zone: BaseGeometry
) -> List[Point]:
    """Ensures an arc runs counter-clockwise around the already-cleared void."""
    if len(arc_pts) < 2:
        return arc_pts

    mid_idx = len(arc_pts) // 2
    p_prev = arc_pts[max(0, mid_idx - 1)]
    p_next = arc_pts[min(len(arc_pts) - 1, mid_idx + 1)]

    tx = p_next.x - p_prev.x
    ty = p_next.y - p_prev.y

    mid_sp = ShapelyPoint(arc_pts[mid_idx].x, arc_pts[mid_idx].y)
    _, void_pt = nearest_points(mid_sp, cleared_zone)
    vx = void_pt.x - mid_sp.x
    vy = void_pt.y - mid_sp.y

    cross = tx * vy - ty * vx
    if cross < 0:
        return list(reversed(arc_pts))
    return arc_pts

def build_safe_link(
        start_pt: Point,
        end_pt: Point,
        cleared_zone: BaseGeometry,
        stepover: float,
) -> List[Point]:
    """Builds a guaranteed collision-free micro-lift return path inside cleared_zone."""
    direct_line = LineString([(start_pt.x, start_pt.y), (end_pt.x, end_pt.y)])

    if direct_line.within(cleared_zone.buffer(1e-4)):
        return [start_pt, end_pt]

    boundary = cleared_zone.boundary
    best_ring: LineString
    if isinstance(boundary, MultiLineString):
        best_ring = min(
            boundary.geoms,
            key=lambda g: g.distance(ShapelyPoint(start_pt.x, start_pt.y))
                          + g.distance(ShapelyPoint(end_pt.x, end_pt.y)),
        )
    elif isinstance(boundary, LineString):
        best_ring = boundary
    else:
        return [start_pt, end_pt]

    d1 = float(best_ring.project(ShapelyPoint(start_pt.x, start_pt.y)))
    d2 = float(best_ring.project(ShapelyPoint(end_pt.x, end_pt.y)))
    total_len = best_ring.length

    forward_dist = (d2 - d1) % total_len
    backward_dist = (d1 - d2) % total_len

    num_steps = max(4, int(min(forward_dist, backward_dist) / max(stepover, 0.5)))
    link_pts: List[Point] = [start_pt]

    for i in range(1, num_steps):
        frac = i / num_steps
        if forward_dist <= backward_dist:
            dist = (d1 + frac * forward_dist) % total_len
        else:
            dist = (d1 - frac * backward_dist) % total_len
        pt = best_ring.interpolate(dist)
        link_pts.append(Point(pt.x, pt.y))

    link_pts.append(end_pt)
    return link_pts

def group_and_link_peels(
    peel_slices: List[Tuple[List[List[Point]], BaseGeometry]],
    stepover: float,
    cut_mode: str = "climb",
    retract_between_trains: bool = False,
) -> List[ToolMove]:
  """Groups peel slices into continuous channel/corner trains and links them.

  If `retract_between_trains` is False, transitions between separate trains stay
  low at `micro_lift_z` using `build_safe_link` instead of jumping to `Z_safe`.
  """
  if cut_mode not in ("climb", "zigzag"):
    raise ValueError("cut_mode must be 'climb' or 'zigzag'")

  trains: List[Tuple[List[List[Point]], List[BaseGeometry]]] = []

  for arcs_in_slice, cleared_snapshot in peel_slices:
    for raw_arc in arcs_in_slice:
      climb_arc = enforce_climb_direction(raw_arc, cleared_snapshot)
      mid = climb_arc[len(climb_arc) // 2]

      best_train_idx = None
      best_dist = stepover * 2.2

      for idx, (train_arcs, _) in enumerate(trains):
        last_arc = train_arcs[-1]
        last_mid = last_arc[len(last_arc) // 2]
        dist = math.hypot(mid.x - last_mid.x, mid.y - last_mid.y)
        if dist < best_dist:
          best_dist = dist
          best_train_idx = idx

      if best_train_idx is not None:
        trains[best_train_idx][0].append(climb_arc)
        trains[best_train_idx][1].append(cleared_snapshot)
      else:
        trains.append(([climb_arc], [cleared_snapshot]))

  moves: List[ToolMove] = []
  for t_idx, (train_arcs, train_zones) in enumerate(trains):
    # Link across disconnected trains at micro_lift_z when retract_between_trains is False
    if t_idx > 0 and not retract_between_trains and moves:
      prev_end = moves[-1].points[-1]
      first_arc = train_arcs[0]
      safe_jump = build_safe_link(
          prev_end, first_arc[0], train_zones[0], stepover
      )
      moves.append(ToolMove(points=safe_jump, is_rapid_link=True))

    for i, arc in enumerate(train_arcs):
      active_arc = (
          list(reversed(arc))
          if (cut_mode == "zigzag" and i % 2 == 1)
          else arc
      )

      if i > 0:
        prev_end = moves[-1].points[-1]
        curr_start = active_arc[0]

        if cut_mode == "climb":
          safe_path = build_safe_link(
              prev_end, curr_start, train_zones[i], stepover
          )
          moves.append(ToolMove(points=safe_path, is_rapid_link=True))
        else:
          moves.append(
              ToolMove(points=[prev_end, curr_start], is_rapid_link=False)
          )

      moves.append(ToolMove(points=active_arc, is_rapid_link=False))

  return moves

def build_tangential_finish_2d(
        ring: LineString,
        lead_radius: float,
        arc_steps: int = 12,
) -> List[Point]:
    """Wraps a closed finish ring with a 90-deg tangential arc lead-in and lead-out."""
    coords = list(ring.coords)
    if len(coords) < 3 or lead_radius <= 1e-4:
        return [Point(x, y) for x, y in coords]

    # Place lead-in/out at the midpoint of the longest straight edge
    best_idx = 0
    best_len = -1.0
    for i in range(len(coords) - 1):
        seg_len = math.hypot(
            coords[i + 1][0] - coords[i][0], coords[i + 1][1] - coords[i][1]
        )
        if seg_len > best_len:
            best_len = seg_len
            best_idx = i

    p_a = coords[best_idx]
    p_b = coords[best_idx + 1]
    mid = ((p_a[0] + p_b[0]) * 0.5, (p_a[1] + p_b[1]) * 0.5)
    rotated = [mid] + coords[best_idx + 1: -1] + coords[: best_idx + 1] + [mid]

    edge_len = max(best_len, 1e-6)
    tx = (p_b[0] - p_a[0]) / edge_len
    ty = (p_b[1] - p_a[1]) / edge_len
    nx, ny = -ty, tx  # Left normal always points into the cleared pocket void

    arc_cx = mid[0] + nx * lead_radius
    arc_cy = mid[1] + ny * lead_radius
    contact_angle = math.atan2(mid[1] - arc_cy, mid[0] - arc_cx)

    lead_in = [
        Point(
            arc_cx + lead_radius * math.cos(
                (contact_angle - math.pi * 0.5) + (i / arc_steps) * (math.pi * 0.5)
            ),
            arc_cy + lead_radius * math.sin(
                (contact_angle - math.pi * 0.5) + (i / arc_steps) * (math.pi * 0.5)
            ),
        )
        for i in range(arc_steps + 1)
    ]

    perimeter = [Point(x, y) for x, y in rotated[1:]]

    lead_out = [
        Point(
            arc_cx + lead_radius * math.cos(
                contact_angle + (i / arc_steps) * (math.pi * 0.5)
            ),
            arc_cy + lead_radius * math.sin(
                contact_angle + (i / arc_steps) * (math.pi * 0.5)
            ),
        )
        for i in range(1, arc_steps + 1)
    ]

    return lead_in + perimeter + lead_out

def plan_hsm_pocket(
        raw_outer: List[Point],
        raw_holes: Optional[List[List[Point]]] = None,
        tool_radius: float = 3.0,
        stock_allowance: float = 0.2,
        stepover: float = 1.5,
        cut_mode: str = "climb",
        min_spiral_radius: Optional[float] = None,
        retract_between_trains: bool = False,        
) -> Tuple[
    Polygon,
    List[List[Point]],
    List[ToolMove],
    BaseGeometry,
    List[PathSegment],
]:
    """
    Plans HSM pocket clearing and returns:
      (poly_finish, center_spirals, peel_moves, total_swept, master_moves)
    """
    if min_spiral_radius is None:
        min_spiral_radius = 2.0 * tool_radius

    # 1. Construct raw, finish, and roughing boundaries
    outer_poly = Polygon(raw_outer)
    if not outer_poly.is_valid:
        outer_poly = outer_poly.buffer(0)

    poly_raw: BaseGeometry = outer_poly
    for hole_pts in raw_holes or []:
        hole_poly = Polygon(hole_pts)
        if not hole_poly.is_valid:
            hole_poly = hole_poly.buffer(0)
        poly_raw = poly_raw.difference(hole_poly)
    poly_raw = orient(poly_raw, sign=1.0)

    poly_finish = orient(
        poly_raw.buffer(-tool_radius, join_style="round"), sign=1.0
    )
    poly_rough = orient(
        poly_finish.buffer(-stock_allowance, join_style="round"), sign=1.0
    )

    if poly_rough.is_empty:
        raise ValueError("Tool radius + stock allowance exceeds pocket or slot width.")

    cleared_centerline: BaseGeometry = Polygon()
    center_spirals: List[List[Point]] = []
    master_moves: List[PathSegment] = []

    # 2. Seed circular spirals in wide open rooms
    while True:
        uncut = poly_rough.difference(cleared_centerline)
        if uncut.is_empty or uncut.area < 1e-4:
            break

        candidates = (
            list(uncut.geoms)
            if isinstance(uncut, (MultiPolygon, GeometryCollection))
            else [uncut]
        )
        best_pole = None
        best_radius = 0.0

        for geom in candidates:
            if not isinstance(geom, Polygon) or geom.area < 1e-4:
                continue
            pole = polylabel(geom, tolerance=0.01)
            r = geom.exterior.distance(pole)
            if geom.interiors:
                r = float(min(r, min(hole.distance(pole) for hole in geom.interiors)))
            if r > best_radius:
                best_radius = r
                best_pole = pole

        if best_pole is None or best_radius < min_spiral_radius:
            break

        spiral = generate_archimedean_spiral(
            center=(best_pole.x, best_pole.y),
            max_radius=best_radius,
            stepover=stepover,
        )
        center_spirals.append(spiral)

        # Record directly into master_moves in chronological order
        master_moves.append(
            PathSegment(
                seg_type=SegmentType.SPIRAL_ROUGH,
                points=spiral,
                helix_center=Point(best_pole.x, best_pole.y),
                helix_radius=min(0.75 * tool_radius, best_radius * 0.8),
                needs_retract_after=True,
            )
        )

        cleared_centerline = cleared_centerline.union(
            ShapelyPoint(best_pole.x, best_pole.y).buffer(best_radius)
        )

    # 3. Seed any completely disconnected narrow pockets or slots
    uncut = poly_rough.difference(cleared_centerline)
    if not uncut.is_empty:
        pieces = (
            list(uncut.geoms)
            if isinstance(uncut, (MultiPolygon, GeometryCollection))
            else [uncut]
        )
        for geom in pieces:
            if not isinstance(geom, Polygon) or geom.area < 1e-4:
                continue
            if not cleared_centerline.is_empty and geom.buffer(1e-3).intersects(
                    cleared_centerline
            ):
                continue

            pole = polylabel(geom, tolerance=0.01)
            r = float(geom.exterior.distance(pole))
            if geom.interiors:
                r = float(min(r, min(hole.distance(pole) for hole in geom.interiors)))
            spiral = generate_archimedean_spiral(
                center=(pole.x, pole.y),
                max_radius=max(r, 1e-3),
                stepover=stepover,
            )
            center_spirals.append(spiral)

            master_moves.append(
                PathSegment(
                    seg_type=SegmentType.SPIRAL_ROUGH,
                    points=spiral,
                    helix_center=Point(pole.x, pole.y),
                    helix_radius=min(0.75 * tool_radius, max(r, 1e-3) * 0.8),
                    needs_retract_after=True,
                )
            )

            cleared_centerline = cleared_centerline.union(
                ShapelyPoint(pole.x, pole.y).buffer(max(r, 1e-3))
            )

    # 4. Peel corners & channels outward monotonically
    peel_slices: List[Tuple[List[List[Point]], BaseGeometry]] = []
    for _ in range(400):
        uncut = poly_rough.difference(cleared_centerline)
        if uncut.is_empty or uncut.area < 1e-4:
            break

        arcs = extract_peel_arcs(cleared_centerline, poly_rough, stepover)
        if not arcs:
            break

        next_cleared = cleared_centerline.buffer(
            stepover, join_style="round"
        ).intersection(poly_rough)
        if next_cleared.area - cleared_centerline.area < 1e-4:
            break

        peel_slices.append((arcs, cleared_centerline))
        cleared_centerline = next_cleared

    peel_moves = group_and_link_peels(
        peel_slices,
        stepover, cut_mode=cut_mode,
        retract_between_trains=retract_between_trains,        
    )

    # Append peel strokes & micro-lift links into master_moves
    for idx, pm in enumerate(peel_moves):
        if not pm.points:
            continue
        is_last = idx == len(peel_moves) - 1
        next_is_disconnected = (
                not is_last
                and not peel_moves[idx + 1].is_rapid_link
                and math.hypot(
            peel_moves[idx + 1].points[0].x - pm.points[-1].x,
            peel_moves[idx + 1].points[0].y - pm.points[-1].y,
        )
                > 1e-4
        )
        master_moves.append(
            PathSegment(
                seg_type=(
                    SegmentType.MICRO_LIFT
                    if pm.is_rapid_link
                    else SegmentType.PEEL_ROUGH
                ),
                points=pm.points,
                needs_retract_after=(is_last or next_is_disconnected),
            )
        )

    # 5. Build tangential finish passes (outer wall + islands) and append to master_moves
    lead_r = min(0.5 * tool_radius, 1.5)
    finish_polys = (
        list(poly_finish.geoms)
        if isinstance(poly_finish, MultiPolygon)
        else [poly_finish]
    )
    for fp in finish_polys:
        rings = [fp.exterior] + list(fp.interiors)
        for ring in rings:
            fin_pts = build_tangential_finish_2d(ring, lead_r)
            master_moves.append(
                PathSegment(
                    seg_type=SegmentType.FINISH_WALL,
                    points=fin_pts,
                    needs_retract_after=True,
                )
            )

    # 6. Calculate total swept cutter coverage for plotting
    cutting_paths = center_spirals + [
        m.points for m in peel_moves if not m.is_rapid_link and len(m.points) > 1
    ]
    swept_geoms = [
        LineString(p).buffer(tool_radius) for p in cutting_paths if len(p) > 1
    ]
    total_swept: BaseGeometry = Polygon()
    for g in swept_geoms:
        total_swept = total_swept.union(g)

    return poly_finish, center_spirals, peel_moves, total_swept, master_moves

def _emit_2d_path(
    lines: List[str],
    pts: List[Point],
    enable_arc_fitting: bool,
    arc_tolerance: float,
):
  """Helper to emit either fitted G2/G3 + G1 moves or raw G1 segments."""
  if not pts:
    return

  if not enable_arc_fitting:
    for pt in pts:
      lines.append(f"G1 X{pt.x:.4f} Y{pt.y:.4f}")
    return

  fitted = fit_arcs_to_points(pts, tolerance=arc_tolerance)
  for m in fitted:
    if m.code == "G1" or m.center_offset is None:
      lines.append(f"G1 X{m.end_pt.x:.4f} Y{m.end_pt.y:.4f}")
    else:
      ioff, joff = m.center_offset
      lines.append(
          f"{m.code} X{m.end_pt.x:.4f} Y{m.end_pt.y:.4f}"
          f" I{ioff:.4f} J{joff:.4f}"
      )

def generate_gcode(
    master_moves: List[PathSegment],
    z_top: float = 0.0,
    z_bottom: float = -6.0,
    z_stepdown: float = 3.0,
    z_safe: float = 5.0,
    micro_lift_z: float = 0.25,
    ramp_angle_deg: float = 3.0,
    feed_rough: float = 1200.0,
    feed_finish: float = 800.0,
    feed_plunge: float = 300.0,
    spindle_rpm: int = 12000,
    units_mm: bool = True,
    enable_arc_fitting: bool = False,
    arc_tolerance: float = 0.005,
    output_file: Optional[str] = None,
) -> str:
  """Translates `master_moves` into multi-pass G-code with optional G2/G3 arc fitting."""
  lines: List[str] = [
      "%",
      "(HSM ADAPTIVE POCKET CLEARING)",
      "G90 G94 G17",
      "G21" if units_mm else "G20",
      f"G0 Z{z_safe:.4f}",
      f"S{spindle_rpm} M3",
      "M8",
  ]

  z_levels: List[float] = []
  curr_z = z_top
  while curr_z > z_bottom + 1e-6:
    curr_z = max(z_bottom, curr_z - z_stepdown)
    z_levels.append(curr_z)

  prev_floor_z = z_top
  tool_is_down = False

  for level_idx, z_pass in enumerate(z_levels):
    lines.append(f"(--- Z-LEVEL {level_idx + 1}: Z={z_pass:.4f} ---)")
    ramp_start_z = min(z_top + 0.5, prev_floor_z + 0.5)

    for seg in master_moves:
      if not seg.points:
        continue

      # --- 1. SPIRAL ROUGHING ---
      if seg.seg_type == SegmentType.SPIRAL_ROUGH:
        cx, cy = (
            (seg.helix_center.x, seg.helix_center.y)
            if seg.helix_center
            else (seg.points[0].x, seg.points[0].y)
        )
        hr = seg.helix_radius
        dz = ramp_start_z - z_pass

        if hr > 1e-4 and dz > 1e-6:
          hx0, hy0 = cx + hr, cy
          lines.append(f"G0 Z{z_safe:.4f}")
          lines.append(f"G0 X{hx0:.4f} Y{hy0:.4f}")
          lines.append(f"G0 Z{ramp_start_z:.4f}")

          circ = 2.0 * math.pi * hr
          drop_per_turn = circ * math.tan(math.radians(ramp_angle_deg))
          turns = max(1.0, dz / drop_per_turn)
          steps = int(math.ceil(turns * 36))

          lines.append(f"F{feed_plunge:.1f}")
          for s in range(1, steps + 1):
            frac = s / steps
            theta = frac * turns * 2.0 * math.pi
            hz = ramp_start_z - frac * dz
            lines.append(
                f"G1 X{cx + hr * math.cos(theta):.4f}"
                f" Y{cy + hr * math.sin(theta):.4f} Z{hz:.4f}"
            )
          for s in range(1, 37):
            theta = (turns * 2.0 * math.pi) + (s / 36.0) * (2.0 * math.pi)
            lines.append(
                f"G1 X{cx + hr * math.cos(theta):.4f}"
                f" Y{cy + hr * math.sin(theta):.4f}"
            )
        else:
          p0 = seg.points[0]
          lines.append(f"G0 Z{z_safe:.4f}")
          lines.append(f"G0 X{p0.x:.4f} Y{p0.y:.4f}")
          lines.append(f"G1 Z{z_pass:.4f} F{feed_plunge:.1f}")

        lines.append(f"F{feed_rough:.1f}")
        # Connect helix end into spiral start cleanly, then emit spiral
        lines.append(f"G1 X{seg.points[0].x:.4f} Y{seg.points[0].y:.4f}")
        _emit_2d_path(lines, seg.points, enable_arc_fitting, arc_tolerance)
        tool_is_down = True

      # --- 2. PEEL ROUGHING STROKE ---
      elif seg.seg_type == SegmentType.PEEL_ROUGH:
        p0 = seg.points[0]
        if not tool_is_down:
          lines.append(f"G0 Z{z_safe:.4f}")
          lines.append(f"G0 X{p0.x:.4f} Y{p0.y:.4f}")
          lines.append(f"G0 Z{z_pass + 0.5:.4f}")
          lines.append(f"G1 Z{z_pass:.4f} F{feed_plunge:.1f}")

        lines.append(f"F{feed_rough:.1f}")
        path_slice = seg.points if tool_is_down else seg.points
        _emit_2d_path(lines, path_slice, enable_arc_fitting, arc_tolerance)
        tool_is_down = True

      # --- 3. MICRO-LIFT REPOSITION LINK ---
      elif seg.seg_type == SegmentType.MICRO_LIFT:
        lift_z = z_pass + micro_lift_z
        lines.append(f"G0 Z{lift_z:.4f}")
        for pt in seg.points[1:]:
          lines.append(f"G0 X{pt.x:.4f} Y{pt.y:.4f}")
        lines.append(f"G1 Z{z_pass:.4f} F{feed_plunge:.1f}")
        tool_is_down = True

      # --- 4. FINISH WALL PASS ---
      elif seg.seg_type == SegmentType.FINISH_WALL:
        p0 = seg.points[0]
        lines.append(f"G0 Z{z_safe:.4f}")
        lines.append(f"G0 X{p0.x:.4f} Y{p0.y:.4f}")
        lines.append(f"G0 Z{z_pass + 0.5:.4f}")
        lines.append(f"G1 Z{z_pass:.4f} F{feed_plunge:.1f}")

        lines.append(f"F{feed_finish:.1f}")
        _emit_2d_path(lines, seg.points, enable_arc_fitting, arc_tolerance)
        tool_is_down = True

      if seg.needs_retract_after and tool_is_down:
        lines.append(f"G0 Z{z_safe:.4f}")
        tool_is_down = False

    prev_floor_z = z_pass

  lines.extend([
      f"G0 Z{z_safe:.4f}",
      "M9",
      "M5",
      "M30",
      "%",
  ])

  gcode_text = "\n".join(lines)
  if output_file:
    with open(output_file, "w", encoding="utf-8") as f:
      f.write(gcode_text + "\n")

  return gcode_text

# def hsmRun(pocket_points, direct_islands, fig: Optional[plt.Figure] = None):
#
#     poly_finish, center_spirals, peel_moves, total_swept, master_moves = \
#         plan_hsm_pocket(
#             raw_outer=pocket_points,
#             raw_holes=direct_islands,
#             tool_radius=1.0,
#             stock_allowance=0.2,
#             stepover=0.5,
#             cut_mode="climb",
#             min_spiral_radius=2.5,
#             retract_between_trains=False,  # False = stay low at micro_lift_z; True = jump to Z_safe
#         )
#
#     # 2. Verify visually in Matplotlib
#     plot_hsm_pocket(
#         raw_outer=pocket_points,
#         poly_finish=poly_finish,
#         center_spirals=center_spirals,
#         peel_moves=peel_moves,
#         total_swept=total_swept,
#         raw_holes=direct_islands,
#         cut_mode="climb",
#         show_legend=False,
#         fig=fig,
#     )
#
#     # 3. Export G-code from master_moves
#     gcode = generate_gcode(
#         master_moves=master_moves,
#         z_top=0.0,
#         z_bottom=-4.0,
#         z_stepdown=2.0,
#         z_safe=5.0,
#         feed_rough=1000.0,
#         feed_finish=600.0,
#         feed_plunge=250.0,
#         spindle_rpm=12000,
#         enable_arc_fitting=True,       # True = emit G2/G3 arcs; False = emit raw G1 segments
#         arc_tolerance=0.005,
#         output_file="pocket_test.nc",
#     )
#     print(f"Generated {len(gcode.splitlines())} lines of G-code.")

def plot_hsm_pocket(
        raw_outer: List[Point],
        poly_finish: BaseGeometry,
        center_spirals: List[List[Point]],
        peel_moves: List[ToolMove],
        total_swept: BaseGeometry,
        raw_holes: Optional[List[List[Point]]] = None,
        cut_mode: str = "climb",
        show_legend: bool = False,
        fig: plt.Figure | None = None,  # <-- 1. Accept NiceGUI's figure
        clear_fig: bool = True,
):
    # fig, ax = plt.subplots(figsize=(9, 9))

    # Use NiceGUI's embedded figure if provided, else create standalone
    if fig is not None:
        xFig = fig
        if clear_fig:
            xFig.clear()
            xFig.patch.set_facecolor("#18181b")
            ax = xFig.add_subplot(111)
            ax.set_facecolor("#18181b")
        else:
            ax = xFig.gca()
    else:
        xFig, ax = plt.subplots(figsize=(9, 9))

    # --- ALL YOUR EXISTING PLOT CODE (ax.plot, ax.fill, ax.set_title, etc.) ---
    # [Unchanged plot logic...]

    # Format dark mode styling for the embedded canvas
    ax.tick_params(colors="#a1a1aa")
    for spine in ax.spines.values():
        spine.set_color("#3f3f46")
    ax.title.set_color("#f4f4f5")

    # Only call plt.show() if running in standalone debug mode
    if fig is None:
        plt.show()

    # # 1. Raw Pocket Outer Wall & Island Walls (Black)
    # closed_outer = list(raw_outer) + [raw_outer[0]]
    # rx, ry = zip(*closed_outer)
    # ax.plot(rx, ry, "k-", linewidth=2.0, label="Raw Pocket Wall")

    for hole in raw_holes or []:
        closed_hole = list(hole) + [hole[0]]
        hx, hy = zip(*closed_hole)
        ax.plot(hx, hy, "k-", linewidth=2.0)

    # 2. Finish Pass Paths (Green Dashed)
    finish_polys: List[Polygon] = (
        [p for p in poly_finish.geoms if isinstance(p, Polygon)]
        if isinstance(poly_finish, (MultiPolygon, GeometryCollection))
        else [poly_finish] if isinstance(poly_finish, Polygon)
        else []
    )
    for p_idx, fp in enumerate(finish_polys):
        fx, fy = fp.exterior.xy
        lbl = "Finish Pass Path" if p_idx == 0 else None
        ax.plot(fx, fy, "g--", linewidth=1.5, label=lbl)
        for interior in fp.interiors:
            ix, iy = interior.xy
            ax.plot(ix, iy, "g--", linewidth=1.5)
    # finish_polys = (
    #     list(poly_finish.geoms)
    #     if isinstance(poly_finish, MultiPolygon)
    #     else [poly_finish]
    # )
    # for p_idx, fp in enumerate(finish_polys):
    #     fx, fy = fp.exterior.xy
    #     lbl = "Finish Pass Path" if p_idx == 0 else None
    #     ax.plot(fx, fy, "g--", linewidth=1.5, label=lbl)
    #     for interior in fp.interiors:
    #         ix, iy = interior.xy
    #         ax.plot(ix, iy, "g--", linewidth=1.5)

    # 3. Circular Center Spirals (Blue)
    for idx, spiral in enumerate(center_spirals):
        sx = [p.x for p in spiral]
        sy = [p.y for p in spiral]
        lbl_s = "Circular Spirals" if idx == 0 else None
        lbl_e = "Helical Entries" if idx == 0 else None
        ax.plot(sx, sy, color="#1f77b4", linewidth=1.3, label=lbl_s)
        ax.plot(sx[0], sy[0], "go", markersize=7, label=lbl_e)

    # 4. Peel Cutting Strokes (Orange) & Micro-Lift Rapid Links (Red Dotted)
    added_cut_lbl = False
    added_link_lbl = False
    for move in peel_moves:
        mx = [p.x for p in move.points]
        my = [p.y for p in move.points]
        if move.is_rapid_link:
            lbl = "Micro-Lift Links (+Z)" if not added_link_lbl else None
            ax.plot(mx, my, "r:", linewidth=1.0, alpha=0.8, label=lbl)
            added_link_lbl = True
        else:
            lbl = f"Peel Strokes ({cut_mode})" if not added_cut_lbl else None
            ax.plot(mx, my, color="#ff7f0e", linewidth=1.3, label=lbl)
            added_cut_lbl = True

    # 5. Total Swept Tool Area (Shaded, leaving islands white)
    swept_polys: List[Polygon] = (
        [p for p in total_swept.geoms if isinstance(p, Polygon)]
        if isinstance(total_swept, (MultiPolygon, GeometryCollection))
        else [total_swept] if isinstance(total_swept, Polygon)
        else []
    )
    for idx, sp in enumerate(swept_polys):
        if not sp.is_empty:
            px, py = sp.exterior.xy
            lbl = "Swept Tool Coverage" if idx == 0 else None
            ax.fill(px, py, color="#1f77b4", alpha=0.15, label=lbl)
            for interior in sp.interiors:
                ix, iy = interior.xy
                ax.fill(ix, iy, color="white", alpha=1.0)
    # swept_polys = (
    #     list(total_swept.geoms)
    #     if isinstance(total_swept, MultiPolygon)
    #     else [total_swept]
    # )
    # for idx, sp in enumerate(swept_polys):
    #     if not sp.is_empty:
    #         px, py = sp.exterior.xy
    #         lbl = "Swept Tool Coverage" if idx == 0 else None
    #         ax.fill(px, py, color="#1f77b4", alpha=0.15, label=lbl)
    #         for interior in sp.interiors:
    #             ix, iy = interior.xy
    #             ax.fill(ix, iy, color="white", alpha=1.0)

    ax.set_aspect("equal")
    ax.grid(True, linestyle=":", alpha=0.6)
    if show_legend:
        ax.legend(loc="upper right")
    ax.set_title(f"Adaptive-Style Pocket & Slot Clearing ({cut_mode.upper()} Mode)")
    if fig is None:
        plt.show()

@dataclass
class FittedMotion:
  """Represents either a linear G1 move or a circular G2/G3 arc move."""
  code: str  # "G1", "G2", or "G3"
  end_pt: Point
  center_offset: Optional[Tuple[float, float]] = None  # (I, J) relative to start

def _circle_from_3_points(
    p1: Point, p2: Point, p3: Point
) -> Optional[Tuple[float, float, float, bool]]:
  """Computes (cx, cy, radius, clockwise) through 3 points, or None if collinear."""
  d = 2.0 * (
      p1.x * (p2.y - p3.y) + p2.x * (p3.y - p1.y) + p3.x * (p1.y - p2.y)
  )
  if abs(d) < 1e-8:
    return None

  p1_sq = p1.x * p1.x + p1.y * p1.y
  p2_sq = p2.x * p2.x + p2.y * p2.y
  p3_sq = p3.x * p3.x + p3.y * p3.y

  cx = (p1_sq * (p2.y - p3.y) + p2_sq * (p3.y - p1.y) + p3_sq * (p1.y - p2.y)) / d
  cy = (p1_sq * (p3.x - p2.x) + p2_sq * (p1.x - p3.x) + p3_sq * (p2.x - p1.x)) / d
  radius = math.hypot(p1.x - cx, p1.y - cy)

  # Cross product (p2 - p1) x (p3 - p2) > 0 => CCW (G3), < 0 => CW (G2)
  cross = (p2.x - p1.x) * (p3.y - p2.y) - (p2.y - p1.y) * (p3.x - p2.x)
  clockwise = cross < 0
  return cx, cy, radius, clockwise

def fit_arcs_to_points(
    points: List[Point],
    tolerance: float = 0.005,
    min_radius: float = 0.05,
    max_radius: float = 250.0,
) -> List[FittedMotion]:
  """Compresses a dense 2D polyline into G1 lines and G2/G3 arcs within `tolerance`.

  Includes chord-length and max_radius guards to prevent 360-degree controller wraparounds.
  """
  # 1. Strip consecutive duplicate points so p_start == p_end never happens
  clean_pts: List[Point] = []
  for pt in points:
    if not clean_pts or math.hypot(pt.x - clean_pts[-1].x, pt.y - clean_pts[-1].y) > 1e-5:
      clean_pts.append(pt)

  n = len(clean_pts)
  if n < 2:
    return []
  if n == 2:
    return [FittedMotion(code="G1", end_pt=clean_pts[1])]

  motions: List[FittedMotion] = []
  i = 0

  while i < n - 1:
    if i + 2 >= n:
      motions.append(FittedMotion(code="G1", end_pt=clean_pts[i + 1]))
      i += 1
      continue

    best_j = i + 1
    best_arc: Optional[Tuple[float, float, float, bool]] = None

    for j in range(i + 2, n):
      mid_idx = (i + j) // 2
      circ = _circle_from_3_points(clean_pts[i], clean_pts[mid_idx], clean_pts[j])
      if circ is None:
        break

      cx, cy, r, cw = circ
      if r < min_radius or r > max_radius:
        break

      # Guard: require chord length to be at least 1% of radius (prevents %.4f rounding flips)
      chord_len = math.hypot(
          clean_pts[j].x - clean_pts[i].x, clean_pts[j].y - clean_pts[i].y
      )
      if chord_len < max(0.05, 0.01 * r):
        break

      # Prevent any single arc from exceeding 170 degrees
      a_start = math.atan2(clean_pts[i].y - cy, clean_pts[i].x - cx)
      a_end = math.atan2(clean_pts[j].y - cy, clean_pts[j].x - cx)
      if cw:
        sweep = (a_start - a_end) % (2.0 * math.pi)
      else:
        sweep = (a_end - a_start) % (2.0 * math.pi)
      if sweep > math.radians(170.0):
        break

      valid = True
      for k in range(i + 1, j):
        radial_err = abs(math.hypot(clean_pts[k].x - cx, clean_pts[k].y - cy) - r)
        if radial_err > tolerance:
          valid = False
          break

      if valid:
        best_j = j
        best_arc = circ
      else:
        break

    if best_arc is not None and best_j >= i + 2:
      cx, cy, _, cw = best_arc
      p_start = clean_pts[i]
      p_end = clean_pts[best_j]
      motions.append(
          FittedMotion(
              code="G2" if cw else "G3",
              end_pt=p_end,
              center_offset=(cx - p_start.x, cy - p_start.y),
          )
      )
      i = best_j
    else:
      motions.append(FittedMotion(code="G1", end_pt=clean_pts[i + 1]))
      i += 1

  return motions
