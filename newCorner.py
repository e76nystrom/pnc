import math
from typing import List, Optional, Tuple # , NamedTuple
import matplotlib.pyplot as plt
from shapely.geometry import (
    #GeometryCollection,
    LineString,
    MultiLineString,
    MultiPolygon,
    #Point as ShapelyPoint,
    Polygon,
    box,
)
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge # , nearest_points

from geometry import Point
from hsmClearing import (build_safe_link, enforce_climb_direction, extract_peel_arcs,
                          generate_gcode, PathSegment, SegmentType, ToolMove)

def extend_open_line(line: LineString, extension: float) -> LineString:
    """Extends both ends of an open LineString tangentially by `extension`."""
    coords = list(line.coords)
    if len(coords) < 2 or extension <= 1e-6:
        return line

    # Extend start backward along initial tangent
    x0, y0 = coords[0]
    x1, y1 = coords[1]
    len_start = math.hypot(x1 - x0, y1 - y0)
    if len_start > 1e-8:
        ux, uy = (x1 - x0) / len_start, (y1 - y0) / len_start
        new_start = (x0 - ux * extension, y0 - uy * extension)
    else:
        new_start = (x0, y0)

    # Extend end forward along final tangent
    xn_1, yn_1 = coords[-2]
    xn, yn = coords[-1]
    len_end = math.hypot(xn - xn_1, yn - yn_1)
    if len_end > 1e-8:
        ux, uy = (xn - xn_1) / len_end, (yn - yn_1) / len_end
        new_end = (xn + ux * extension, yn + uy * extension)
    else:
        new_end = (xn, yn)

    return LineString([new_start] + coords + [new_end])
def detect_waste_side(curve_pts: List[Point]) -> str:
    """Determines whether the convex outside (waste) lies to the 'left' or 'right'

    of `curve_pts` as traversed from start to end.
    """
    if len(curve_pts) < 3:
        return "left"

    p_start = curve_pts[0]
    p_end = curve_pts[-1]
    p_mid = curve_pts[len(curve_pts) // 2]

    # Cross product (end - start) x (mid - start):
    # > 0 means midpoint bulges LEFT of chord -> part is on the RIGHT, waste is on the LEFT
    # < 0 means midpoint bulges RIGHT of chord -> part is on the LEFT, waste is on the RIGHT
    cross = (p_end.x - p_start.x) * (p_mid.y - p_start.y) - (
            p_end.y - p_start.y
    ) * (p_mid.x - p_start.x)
    return "left" if cross >= 0 else "right"

def plan_hsm_edge_peel(
    open_curve: List[Point],
    stock_bounds: Tuple[float, float, float, float],
    tool_radius: float = 3.0,
    stock_allowance: float = 0.2,
    stepover: float = 1.5,
    cut_mode: str = "climb",
    use_micro_lift: bool = False,
    keepout_polygons: Optional[List[List[Point]]] = None,
    keepout_margin: float = 1.0,
) -> Tuple[
    Polygon,
    LineString,
    List[ToolMove],
    BaseGeometry,
    List[PathSegment],
    List[Polygon],
]:
  """Plans constant-engagement arc peeling for convex corner/end rounding in machine coordinates.

  Parameters:
    open_curve: Ordered List[Point] along the finished convex edge/corner in G54 space.
    stock_bounds: (minx, miny, maxx, maxy) of the pre-sized rectangular blank in G54 space.
    keepout_polygons: Optional list of closed polygons (clamps, vises, fixtures) to avoid.
    keepout_margin: Extra radial safety clearance around keepout polygons (in addition to tool_radius).

  Returns:
    (stock_box, finish_line, peel_moves, total_swept, master_moves, keepout_polys)
  """
  if len(open_curve) < 2:
    raise ValueError("open_curve must contain at least 2 points.")

  raw_line = LineString([(p.x, p.y) for p in open_curve])
  minx, miny, maxx, maxy = stock_bounds
  stock_box = box(minx, miny, maxx, maxy)

  # 1. Detect waste side and compute Finish (R) and Roughing (R + allowance) offset curves
  waste_side = detect_waste_side(open_curve)
  lead_ext = tool_radius + 1.0

  fin_offset = raw_line.parallel_offset(
      tool_radius, side=waste_side, join_style="round"
  )
  rough_offset = raw_line.parallel_offset(
      tool_radius + stock_allowance, side=waste_side, join_style="round"
  )

  if isinstance(fin_offset, MultiLineString):
    merged_fin = linemerge(fin_offset)
    if not isinstance(merged_fin, LineString):
      raise ValueError("Finish offset split into disconnected segments.")
    fin_offset = merged_fin

  if isinstance(rough_offset, MultiLineString):
    merged_rough = linemerge(rough_offset)
    if not isinstance(merged_rough, LineString):
      raise ValueError("Rough offset split into disconnected segments.")
    rough_offset = merged_rough

  # Preserve start -> end traversal direction
  d_same = math.hypot(
      fin_offset.coords[0][0] - open_curve[0].x,
      fin_offset.coords[0][1] - open_curve[0].y,
  )
  d_flip = math.hypot(
      fin_offset.coords[-1][0] - open_curve[0].x,
      fin_offset.coords[-1][1] - open_curve[0].y,
  )
  if d_flip < d_same:
    fin_offset = LineString(list(fin_offset.coords)[::-1])
    rough_offset = LineString(list(rough_offset.coords)[::-1])

  finish_line = extend_open_line(fin_offset, lead_ext)
  rough_line = extend_open_line(rough_offset, lead_ext)

  # 2. Build raw and centerline-expanded keepout zones (clamps / vises)
  raw_keepouts: List[Polygon] = []
  expanded_keepouts: BaseGeometry = Polygon()

  for ko_pts in keepout_polygons or []:
    ko_poly = Polygon(ko_pts)
    if not ko_poly.is_valid:
      ko_poly = ko_poly.buffer(0)
    if not ko_poly.is_empty:
      raw_keepouts.append(ko_poly)
      ko_buffered = ko_poly.buffer(
          tool_radius + keepout_margin, join_style="round"
      )
      expanded_keepouts = expanded_keepouts.union(ko_buffered)

  # Verify the finish pass never collides with any keepout zone
  if not expanded_keepouts.is_empty and finish_line.intersects(
      expanded_keepouts
  ):
    raise ValueError(
        "Finish toolpath collides with a keepout zone (clamp/fixture)!"
    )

  # 3. Build the Open-Air Envelope & Machinable Stock Crescent (minus keepout zones)
  outer_air_pad = tool_radius + stepover * 2.0 + 3.0
  work_envelope: BaseGeometry = stock_box.buffer(
      outer_air_pad, join_style="mitre"
  )
  if not expanded_keepouts.is_empty:
    work_envelope = work_envelope.difference(expanded_keepouts)

  diag_span = math.hypot(maxx - minx, maxy - miny) + outer_air_pad * 2.0
  waste_zone: BaseGeometry = rough_line.buffer(
      diag_span,
      single_sided=(waste_side == "left"),
      join_style="round",
  )
  if waste_side == "right":
    left_zone = rough_line.buffer(
        diag_span,
        single_sided=True,
        join_style="round",
    )
    waste_zone = work_envelope.difference(left_zone)

  stock_centerline_limit = stock_box.buffer(tool_radius, join_style="round")
  machinable_crescent: BaseGeometry = stock_centerline_limit.intersection(
      waste_zone
  ).intersection(work_envelope)

  # 4. Peel inward from open air toward rough_line
  cleared_zone: BaseGeometry = work_envelope.difference(stock_centerline_limit)

  peel_slices: List[Tuple[List[List[Point]], BaseGeometry]] = []
  for _ in range(300):
    uncut = machinable_crescent.difference(cleared_zone)
    if uncut.is_empty or uncut.area < 1e-4:
      break

    arcs = extract_peel_arcs(cleared_zone, machinable_crescent, stepover)
    if not arcs:
      break

    next_cleared = cleared_zone.buffer(
        stepover, join_style="round"
    ).intersection(work_envelope)
    if next_cleared.area - cleared_zone.area < 1e-4:
      break

    peel_slices.append((arcs, cleared_zone))
    cleared_zone = next_cleared

  # 5. Orient strokes for Climb Milling (part on LEFT) & route links around stock and clamps
  ordered_arcs: List[List[Point]] = []
  for arcs_in_slice, air_snapshot in peel_slices:
    for raw_arc in arcs_in_slice:
      climb_arc = list(reversed(enforce_climb_direction(raw_arc, air_snapshot)))
      ordered_arcs.append(climb_arc)

  # Safe open-air region outside the part AND outside all clamps
  safe_air_zone: BaseGeometry = work_envelope.difference(
      stock_box.buffer(tool_radius * 0.95)
  )

  peel_moves: List[ToolMove] = []
  for i, arc in enumerate(ordered_arcs):
    active_arc = (
        list(reversed(arc)) if (cut_mode == "zigzag" and i % 2 == 1) else arc
    )

    if i > 0:
      prev_end = peel_moves[-1].points[-1]
      curr_start = active_arc[0]

      if cut_mode == "zigzag":
        # Only step directly if the chord stays inside safe open air (never crosses a clamp)
        chord = LineString([(prev_end.x, prev_end.y), (curr_start.x, curr_start.y)])
        if chord.within(safe_air_zone.buffer(1e-4)):
          peel_moves.append(
              ToolMove(points=[prev_end, curr_start], is_rapid_link=False)
          )
        else:
          detour = build_safe_link(
              prev_end, curr_start, safe_air_zone, stepover
          )
          peel_moves.append(ToolMove(points=detour, is_rapid_link=True))
      else:
        air_return = build_safe_link(
            prev_end, curr_start, safe_air_zone, stepover
        )
        peel_moves.append(
            ToolMove(points=air_return, is_rapid_link=use_micro_lift)
        )

    peel_moves.append(ToolMove(points=active_arc, is_rapid_link=False))

  # 6. Assemble Master Move List for G-code Export
  master_moves: List[PathSegment] = []
  for idx, pm in enumerate(peel_moves):
    if not pm.points:
      continue
    is_last = idx == len(peel_moves) - 1
    master_moves.append(
        PathSegment(
            seg_type=(
                SegmentType.MICRO_LIFT
                if pm.is_rapid_link
                else SegmentType.PEEL_ROUGH
            ),
            points=pm.points,
            needs_retract_after=is_last,
        )
    )

  fin_pts_raw = [Point(x, y) for x, y in finish_line.coords]
  fin_climb_pts = list(
      reversed(enforce_climb_direction(fin_pts_raw, safe_air_zone))
  )

  master_moves.append(
      PathSegment(
          seg_type=SegmentType.FINISH_WALL,
          points=fin_climb_pts,
          needs_retract_after=True,
      )
  )

  # 7. Calculate Swept Tool Coverage for Verification Plot
  cutting_paths = [
      m.points for m in peel_moves if not m.is_rapid_link and len(m.points) > 1
  ] + [fin_climb_pts]
  swept_geoms = [
      LineString(p).buffer(tool_radius) for p in cutting_paths if len(p) > 1
  ]
  total_swept: BaseGeometry = Polygon()
  for g in swept_geoms:
    total_swept = total_swept.union(g)

  return (
      stock_box,
      finish_line,
      peel_moves,
      total_swept,
      master_moves,
      raw_keepouts,
  )

def plot_hsm_edge_peel(
    open_curve: List[Point],
    stock_box: Polygon,
    finish_line: LineString,
    peel_moves: List[ToolMove],
    total_swept: BaseGeometry,
    keepout_polys: Optional[List[Polygon]] = None,
    cut_mode: str = "climb",
    show_legend: bool = True,
):
  fig, ax = plt.subplots(figsize=(9, 9))

  # 1. Pre-Sized Workpiece Bounds in Machine Space (Gray Dashed)
  bx, by = stock_box.exterior.xy
  ax.plot(bx, by, color="gray", linestyle="--", linewidth=1.5, label="Workpiece Bounds")

  # 2. Keep-Out Clamp / Fixture Zones (Red Hatched Polygons)
  for k_idx, kp in enumerate(keepout_polys or []):
    if not kp.is_empty:
      kx, ky = kp.exterior.xy
      lbl = "Keep-Out Zones (Clamps)" if k_idx == 0 else None
      ax.fill(kx, ky, color="#d62728", alpha=0.25, hatch="//", edgecolor="#d62728", linewidth=1.5, label=lbl)

  # 3. Target Finished Edge / Corner Curve (Black Solid)
  cx = [p.x for p in open_curve]
  cy = [p.y for p in open_curve]
  ax.plot(cx, cy, "k-", linewidth=2.2, label="Finished Part Edge")

  # 4. Finish Tool Centerline Pass (Green Dashed)
  fx, fy = finish_line.xy
  ax.plot(fx, fy, "g--", linewidth=1.5, label="Finish Pass Path")

  # 5. Peel Strokes (Orange) & Open-Air Return Links (Red Dotted)
  added_cut = False
  added_link = False
  for idx, move in enumerate(peel_moves):
    mx = [p.x for p in move.points]
    my = [p.y for p in move.points]
    if idx == 0:
      ax.plot(mx[0], my[0], "go", markersize=7, label="Open-Air Plunge Entry")

    if move.is_rapid_link:
      lbl = "Micro-Lift Links (+Z)" if not added_link else None
      ax.plot(mx, my, "r:", linewidth=1.1, label=lbl)
      added_link = True
    else:
      lbl = f"Edge Peel Strokes ({cut_mode})" if not added_cut else None
      ax.plot(mx, my, color="#ff7f0e", linewidth=1.3, label=lbl)
      added_cut = True

  # 6. Swept Tool Coverage (Light Blue Shading)
  swept_polys = (
      list(total_swept.geoms)
      if isinstance(total_swept, MultiPolygon)
      else [total_swept]
  )
  for idx, sp in enumerate(swept_polys):
    if isinstance(sp, Polygon) and not sp.is_empty:
      px, py = sp.exterior.xy
      lbl = "Swept Tool Coverage" if idx == 0 else None
      ax.fill(px, py, color="#1f77b4", alpha=0.15, label=lbl)

  ax.set_aspect("equal")
  ax.grid(True, linestyle=":", alpha=0.6)
  if show_legend:
    ax.legend(loc="best")
  ax.set_title(f"Machine-Space Corner/End Rounding ({cut_mode.upper()} Mode)")
  plt.show()

def test():
    # Workpiece: 100mm x 60mm pre-sized blank with bottom-left at (0, 0)
    part_bounds = (0.0, 0.0, 100.0, 60.0)

    # Top-right corner fillet of radius 20mm: from (80, 60) around to (100, 40)
    corner_pts = [
        Point(80.0 + 20.0 * math.cos(math.radians(a)), 40.0 + 20.0 * math.sin(math.radians(a)))
        for a in range(90, -1, -3)
    ]

    # Example toe clamp sitting on the top edge near X = 68..76 (close to the corner!)
    clamp_1 = [
        Point(68.0, 52.0),
        Point(75.5, 52.0),
        Point(75.5, 65.0),
        Point(68.0, 65.0),
    ]

    stock_box, finish_line, peel_moves, total_swept, master_moves, keepouts = plan_hsm_edge_peel(
        open_curve=corner_pts,
        stock_bounds=part_bounds,
        tool_radius=3.0,
        stock_allowance=0.2,
        stepover=1.2,
        cut_mode="climb",
        use_micro_lift=True,
        keepout_polygons=[clamp_1],
        keepout_margin=1.0,
    )

    plot_hsm_edge_peel(
        open_curve=corner_pts,
        stock_box=stock_box,
        finish_line=finish_line,
        peel_moves=peel_moves,
        total_swept=total_swept,
        keepout_polys=keepouts,
        cut_mode="climb",
        show_legend=True,
    )

    # Export directly using your existing G-code generator!
    gcode = generate_gcode(
        master_moves=master_moves,
        z_top=0.0,
        z_bottom=-6.0,
        z_stepdown=3.0,
        enable_arc_fitting=True,
        output_file="corner_round.nc",
    )
