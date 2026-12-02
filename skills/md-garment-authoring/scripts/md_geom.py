"""Pure-Python pattern geometry for MD drafting (no MD needed; unit-testable).

A Panel outline is a counter-clockwise list of named edges. Each edge is
    (name, 'line', [start])                 straight to the next edge's start, or
    (name, 'curve', [start, c1, c2])        cubic Bezier with control points c1, c2
    (name, 'curve', [start, c])             quadratic (stored, emitted as an exact cubic)
MD point type 3 is a true Bezier control point (measured: GetLineLength matches a cubic to
0.01 %). Type 2 is an interpolating spline *through* the points and its length is not the
Bezier length — never mix them up, or every computed seam length is wrong.

Drafting style this module supports:
  1. draft whole blocks (bodice front/back, sleeve) with real measurements,
  2. cut them into colour/style panels with `cut_x` / `cut_y` (seam edges named for you),
  3. split partner edges at matching arc lengths with `split_edge`,
  4. solve shape parameters for a target length with `solve`.
"""

import math

CURVE_TYPE = 3  # MD Bezier control point
KAPPA = 0.5523  # circle quarter handle ratio


# ---------------------------------------------------------------- cubic segments
class Seg:
    """One outline edge as a cubic (lines carry thirds as controls but stay 'line')."""

    def __init__(self, name, kind, p0, p3, c1=None, c2=None):
        self.name, self.kind, self.p0, self.p3 = name, kind, tuple(p0), tuple(p3)
        if kind == 'line':
            c1 = lerp(p0, p3, 1 / 3)
            c2 = lerp(p0, p3, 2 / 3)
        self.c1, self.c2 = tuple(c1), tuple(c2)

    @classmethod
    def from_edge(cls, edge, end):
        name, kind, pts = edge
        if kind == 'line':
            return cls(name, 'line', pts[0], end)
        if len(pts) == 2:  # quadratic -> exact cubic
            p0, q = pts
            return cls(name, 'curve', p0, end, lerp(p0, q, 2 / 3), lerp(end, q, 2 / 3))
        if len(pts) == 3:
            return cls(name, 'curve', pts[0], end, pts[1], pts[2])
        raise ValueError(f'edge {name}: a curve takes 1 or 2 control points (MD type-3 Bezier)')

    def edge(self, name=None):
        if self.kind == 'line':
            return (name or self.name, 'line', [self.p0])
        return (name or self.name, 'curve', [self.p0, self.c1, self.c2])

    def point(self, t):
        u = 1 - t
        return tuple(
            u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d
            for a, b, c, d in zip(self.p0, self.c1, self.c2, self.p3)
        )

    def samples(self, n=64):
        return [self.point(i / n) for i in range(n + 1)]

    def length(self, t0=0.0, t1=1.0, n=96):
        pts = [self.point(t0 + (t1 - t0) * i / n) for i in range(n + 1)]
        return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))

    def t_at(self, s):
        """Parameter at arc length s from the start."""
        total = self.length()
        if s <= 0:
            return 0.0
        if s >= total:
            return 1.0
        lo, hi = 0.0, 1.0
        for _ in range(50):
            mid = (lo + hi) / 2
            if self.length(0, mid, 48) < s:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2

    def split(self, t, names=None):
        """de Casteljau split -> (first, second)."""
        a, b = names or (self.name, self.name)
        if self.kind == 'line':
            m = lerp(self.p0, self.p3, t)
            return Seg(a, 'line', self.p0, m), Seg(b, 'line', m, self.p3)
        p01, p12, p23 = (
            lerp(self.p0, self.c1, t),
            lerp(self.c1, self.c2, t),
            lerp(self.c2, self.p3, t),
        )
        p012, p123 = lerp(p01, p12, t), lerp(p12, p23, t)
        m = lerp(p012, p123, t)
        return Seg(a, 'curve', self.p0, m, p01, p012), Seg(b, 'curve', m, self.p3, p123, p23)

    def intersections(self, axis, value):
        """Isolate all line/cubic roots, distinguishing crossing, touch and overlap.

        Derivative roots partition a cubic into monotone intervals. Unlike uniform
        sampling this finds exact internal zeros, tangencies and narrow paired
        crossings above numerical tolerance. Classification is topological.
        """
        if axis not in (0, 1) or type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError('cut axis/value must be finite x or y')
        v = [p[axis] - value for p in (self.p0, self.c1, self.c2, self.p3)]
        if not all(math.isfinite(x) for x in v):
            raise ValueError('segment coordinates must be finite')
        scale = max(1.0, *(abs(x) for x in v))
        eps = max(1e-10, scale * 1e-12)
        if max(abs(x) for x in v) <= eps:
            return [{'kind': 'overlap', 'interval': [0.0, 1.0]}]
        if self.kind == 'line':
            delta = v[3] - v[0]
            if abs(delta) <= eps:
                return []
            t = -v[0] / delta
            return [{'kind': 'crossing', 't': max(0.0, min(1.0, t))}] if 0 <= t <= 1 else []
        d, c = v[0], 3 * (v[1] - v[0])
        b, a = 3 * (v[2] - 2 * v[1] + v[0]), v[3] - 3 * v[2] + 3 * v[1] - v[0]

        def f(t):
            return ((a * t + b) * t + c) * t + d

        critical = []
        if abs(a) <= eps:
            if abs(b) > eps:
                critical = [-c / (2 * b)]
        else:
            discriminant = 4 * b * b - 12 * a * c
            if discriminant >= -eps * max(1.0, abs(b), abs(c)):
                root = math.sqrt(max(0.0, discriminant))
                critical = [(-2 * b - root) / (6 * a), (-2 * b + root) / (6 * a)]
        partitions = sorted({0.0, 1.0, *(t for t in critical if 0 < t < 1)})
        roots = [t for t in partitions if abs(f(t)) <= eps]
        for lo, hi in zip(partitions, partitions[1:]):
            flo, fhi = f(lo), f(hi)
            if abs(flo) <= eps or abs(fhi) <= eps or flo * fhi >= 0:
                continue
            for _ in range(60):
                mid = (lo + hi) / 2
                fm = f(mid)
                if flo * fm <= 0:
                    hi = mid
                else:
                    lo, flo = mid, fm
            roots.append((lo + hi) / 2)
        merged = []
        for t in sorted(roots):
            if not merged or t - merged[-1] > 1e-10:
                merged.append(t)
        out = []
        for i, t in enumerate(merged):
            if t <= 1e-10 or t >= 1 - 1e-10:
                kind = 'crossing'  # endpoint is classified with its adjacent panel edge by _cut
            else:
                left = (merged[i - 1] + t) / 2 if i else t / 2
                right = (t + merged[i + 1]) / 2 if i + 1 < len(merged) else (t + 1) / 2
                kind = 'crossing' if f(left) * f(right) < 0 else 'touch'
            out.append({'kind': kind, 't': t})
        return out

    def crossings(self, axis, value, n=None):
        """Legacy numeric parameters for roots; use intersections for classifications."""
        hits = self.intersections(axis, value)
        if any(hit['kind'] == 'overlap' for hit in hits):
            raise ValueError('cut overlaps a segment; an explicit overlap policy is required')
        return [hit['t'] for hit in hits]


def lerp(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def solve(f, target, lo, hi, tol=0.05, it=80):
    """Find x in [lo, hi] with f(x) == target (f monotonic). Raises if not bracketed."""
    flo, fhi = f(lo) - target, f(hi) - target
    if flo * fhi > 0:
        raise ValueError(f'solve: target {target:.1f} not within [{f(lo):.1f}, {f(hi):.1f}]')
    for _ in range(it):
        mid = (lo + hi) / 2
        fm = f(mid) - target
        if abs(fm) < tol:
            return mid
        if flo * fm <= 0:
            hi = mid
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


# ---------------------------------------------------------------- panels
def signed_area(points):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])) / 2


class Panel:
    """A pattern piece. edges: [(name, 'line'|'curve', [start, *controls]), ...] counter-clockwise.

    arrange: (arrangement_point, [X, Y, Z] (None = plate default), 'Curved'|'Flat'[, orientation])
    internals: [(id, [points], closed)] internal lines/shapes (keep >= 1 mm inside the outline).
    """

    def __init__(
        self, name, fabric, edges, arrange=None, particle=10.0, layer=0, internals=None, extra=None
    ):
        self.name, self.fabric = name, fabric
        self.arrange, self.particle, self.layer = arrange, particle, layer
        self.internals = internals or []
        self.extra = extra or {}
        self.index, self.child, self.offset = None, {}, (0, 0)
        self.edges = [s.edge() for s in segs_of(edges)]  # normalise quadratics to cubics
        names = [e[0] for e in self.edges]
        if len(set(names)) != len(names):
            raise ValueError(f'{name}: duplicate edge names {names}')
        if self.area() <= 0:
            raise ValueError(f'{name}: outline must be counter-clockwise (area {self.area():.0f})')

    # geometry
    def segs(self):
        return segs_of(self.edges)

    def seg(self, edge):
        return self.segs()[self.line(edge)]

    def line(self, edge):
        return [e[0] for e in self.edges].index(edge)

    def _contour(self):
        from marvd_mcp.geometry.model import Contour, Point, Segment

        return Contour(
            segments=tuple(
                Segment(
                    id=str(i),
                    start=Point(*s.p0),
                    end=Point(*s.p3),
                    controls=() if s.kind == 'line' else (Point(*s.c1), Point(*s.c2)),
                )
                for i, s in enumerate(self.segs())
            ),
            closed=True,
            unit='mm',
        )

    def area(self):
        # Use the core polynomial Green integral, preserving the actual Bezier.
        from marvd_mcp.geometry.outline import signed_area as curve_area

        return curve_area(self._contour())

    def bounds(self):
        from marvd_mcp.geometry.outline import segment_bounds

        bounds = [segment_bounds(edge) for edge in self._contour().segments]
        return (
            min(b[0] for b in bounds),
            min(b[1] for b in bounds),
            max(b[2] for b in bounds),
            max(b[3] for b in bounds),
        )

    def edge_length(self, edge):
        return self.seg(edge).length()

    def corner(self, edge, end=False):
        s = self.seg(edge)
        return s.p3 if end else s.p0

    def vertices(self, dx, dy):
        """MD CreatePatternWithPoints input: corners type 0, Bezier controls type 3."""
        out = []
        for _, kind, pts in self.edges:
            out.append([round(pts[0][0] + dx, 3), round(pts[0][1] + dy, 3), 0])
            for p in pts[1:]:
                out.append([round(p[0] + dx, 3), round(p[1] + dy, 3), CURVE_TYPE])
        return out

    def copy(self, name=None, fabric=None, edges=None, **kw):
        args = dict(
            arrange=self.arrange,
            particle=self.particle,
            layer=self.layer,
            internals=list(self.internals),
            extra=dict(self.extra),
        )
        args.update(kw)
        return Panel(
            name or self.name,
            fabric or self.fabric,
            edges if edges is not None else list(self.edges),
            **args,
        )


def segs_of(edges):
    out = []
    for i, e in enumerate(edges):
        end = edges[(i + 1) % len(edges)][2][0]
        out.append(Seg.from_edge(e, end))
    return out


def edges_of(segs):
    return [s.edge() for s in segs]


def mirrored(p, name=None, arrange=None):
    """Mirror across x=0 keeping the outline CCW; edge names survive, directions flip."""
    segs = p.segs()
    out = []
    for s in reversed(segs):
        m = Seg(
            s.name,
            s.kind,
            (-s.p3[0], s.p3[1]),
            (-s.p0[0], s.p0[1]),
            (-s.c2[0], s.c2[1]),
            (-s.c1[0], s.c1[1]),
        )
        out.append(m.edge())
    internals = [(cid, [(-x, y) for x, y in pts], closed) for cid, pts, closed in p.internals]
    q = Panel(
        name or p.name,
        p.fabric,
        out,
        arrange=arrange if arrange is not None else p.arrange,
        particle=p.particle,
        layer=p.layer,
        internals=internals,
        extra=dict(p.extra),
    )
    q.mirrored_from = p
    return q


def translated(p, dx, dy, name=None):
    edges = [(n, k, [(x + dx, y + dy) for x, y in pts]) for n, k, pts in p.edges]
    internals = [(cid, [(x + dx, y + dy) for x, y in pts], c) for cid, pts, c in p.internals]
    return Panel(
        name or p.name,
        p.fabric,
        edges,
        arrange=p.arrange,
        particle=p.particle,
        layer=p.layer,
        internals=internals,
        extra=dict(p.extra),
    )


def split_edge(p, edge, lengths, names):
    """Insert corners along `edge` at arc lengths (from its start). names: len(lengths)+1 new edge names."""
    if len(names) != len(lengths) + 1:
        raise ValueError('split_edge needs one more name than split lengths')
    segs = p.segs()
    i = p.line(edge)
    s = segs[i]
    total = s.length()
    pieces, rest, consumed = [], s, 0.0
    for k, L in enumerate(sorted(lengths)):
        if not 0 < L < total:
            raise ValueError(f'{p.name}:{edge} split at {L:.1f} outside (0, {total:.1f})')
        t = rest.t_at(L - consumed)
        a, rest = rest.split(t, (names[k], names[k + 1]))
        pieces.append(a)
        consumed = L
    rest.name = names[-1]
    pieces.append(rest)
    new = segs[:i] + pieces + segs[i + 1 :]
    return Panel(
        p.name,
        p.fabric,
        edges_of(new),
        arrange=p.arrange,
        particle=p.particle,
        layer=p.layer,
        internals=p.internals,
        extra=dict(p.extra),
    )


def _cut(p, axis, value, low_name, high_name, low_edge, high_edge):
    """Cut a panel by the line coord[axis] == value into (low side, high side) panels.

    Edges crossing the cut are split and keep their names on both halves; the new cut edge is
    called `low_edge` on the low piece and `high_edge` on the high piece. Internals are kept on
    the side that contains them entirely.
    """
    segs = p.segs()
    parts = []  # (seg, side) with side 'lo'/'hi'
    for s in segs:
        hits = s.intersections(axis, value)
        if any(hit['kind'] == 'overlap' for hit in hits):
            raise ValueError(f'{p.name}: cut overlaps an outline edge')
        ts = [
            hit['t'] for hit in hits if hit['kind'] == 'crossing' and 1e-10 < hit['t'] < 1 - 1e-10
        ]
        pieces, rest, used = [], s, 0.0
        for t in ts:
            local = (t - used) / (1 - used)
            a, rest = rest.split(local)
            pieces.append(a)
            used = t
        pieces.append(rest)
        for q in pieces:
            # A tangent exactly at the midpoint does not move the whole edge to
            # the opposite half plane. Pick the most separated interior sample.
            mid = max((q.point(t)[axis] for t in (0.25, 0.5, 0.75)), key=lambda x: abs(x - value))
            parts.append((q, 'lo' if mid < value else 'hi'))
    sides = {}
    if {side for _, side in parts} != {'lo', 'hi'}:
        raise ValueError(f'{p.name}: cut does not cross both sides of the panel')
    for side, name, edge_name in (('lo', low_name, low_edge), ('hi', high_name, high_edge)):
        n = len(parts)
        # rotate so the run of this side starts right after a side change
        start = next(k for k in range(n) if parts[k][1] == side and parts[k - 1][1] != side)
        run = []
        k = start
        while parts[k % n][1] == side:
            run.append(parts[k % n][0])
            k += 1
        if len(run) != sum(1 for q in parts if q[1] == side):
            raise ValueError(f'{p.name}: cut at {value} produced more than two pieces')
        closing = Seg(edge_name, 'line', run[-1].p3, run[0].p0)
        run.append(closing)
        keep = [
            (cid, pts, c)
            for cid, pts, c in p.internals
            if all((pt[axis] < value) == (side == 'lo') for pt in pts)
        ]
        sides[side] = Panel(
            name,
            p.fabric,
            edges_of(run),
            arrange=p.arrange,
            particle=p.particle,
            layer=p.layer,
            internals=keep,
            extra=dict(p.extra),
        )
    before_area = p.area()
    if not math.isclose(
        sides['lo'].area() + sides['hi'].area(), before_area, rel_tol=1e-9, abs_tol=1e-6
    ):
        raise ValueError(f'{p.name}: cut did not preserve the Bezier area')
    return sides['lo'], sides['hi']


def cut_x(p, x, left_name, right_name, left_edge='cut_r', right_edge='cut_l'):
    """Vertical cut. Returns (left, right); seam = (left, left_edge, right, right_edge, reverse=True)."""
    return _cut(p, 0, x, left_name, right_name, left_edge, right_edge)


def cut_y(p, y, low_name, high_name, low_edge='cut_t', high_edge='cut_b'):
    """Horizontal cut. Returns (lower, upper)."""
    return _cut(p, 1, y, low_name, high_name, low_edge, high_edge)


def mirror_assembly(pieces, seams, name_map, arrange_map, edge_map=None):
    """Derive the other side of a symmetric garment from the drafted side.

    pieces: drafted-side pieces to mirror; seams: their seams (pieces outside `pieces` are
    shared, e.g. a one-piece back). name_map(name)->name, arrange_map(arrange)->arrange,
    edge_map(edge)->edge renames edges of SHARED pieces (e.g. 'arm_L' -> 'arm_R').
    Mirroring reverses edge directions. Seams between two mirrored pieces keep `reverse`.
    A seam to a shared piece keeps it too when edge_map moves it to the symmetric
    counterpart edge (a CCW symmetric piece's counterpart runs the opposite way), and
    flips it when the shared edge is the same edge (e.g. an asymmetric shared piece).
    """
    edge_map = edge_map or (lambda e: e)
    mapping = {id(p): mirrored(p, name_map(p.name), arrange_map(p.arrange)) for p in pieces}
    out = []
    for a, ea, b, eb, *rest in seams:
        reverse = rest[0] if rest else True
        ma, mb = id(a) in mapping, id(b) in mapping
        if not (ma or mb):
            continue  # shared-shared seams exist once
        a2 = mapping.get(id(a), a)
        b2 = mapping.get(id(b), b)
        ea2 = ea if ma else edge_map(ea)
        eb2 = eb if mb else edge_map(eb)
        flip = ma != mb
        if flip and (ea2 != ea or eb2 != eb):
            # the shared piece is symmetric: its mirror-counterpart edge runs the opposite way
            # too (e.g. a CCW back's arm_L vs arm_R), which cancels the mirror flip
            flip = False
        out.append((a2, ea2, b2, eb2, not reverse if flip else reverse))
    return [mapping[id(p)] for p in pieces], out


def rename(p, mapping, name=None):
    edges = [(mapping.get(n, n), k, pts) for n, k, pts in p.edges]
    return Panel(
        name or p.name,
        p.fabric,
        edges,
        arrange=p.arrange,
        particle=p.particle,
        layer=p.layer,
        internals=p.internals,
        extra=dict(p.extra),
    )


# ---------------------------------------------------------------- preview
def draw_panels(panels, path, scale=0.5, cols=6):
    """PNG sheet of the panels with edge names (start of each edge marked) — eyeball shapes
    and edge directions before sending anything to MD."""
    from PIL import Image, ImageDraw

    cells = []
    for p in panels:
        x0, y0, x1, y1 = p.bounds()
        cells.append((p, x0, y0, (x1 - x0) * scale + 40, (y1 - y0) * scale + 60))
    cw = max(c[3] for c in cells)
    ch = max(c[4] for c in cells)
    rows = (len(cells) + cols - 1) // cols
    img = Image.new('RGB', (int(cw * cols), int(ch * rows)), 'white')
    d = ImageDraw.Draw(img)
    for k, (p, x0, y0, w, h) in enumerate(cells):
        ox, oy = (k % cols) * cw + 20, (k // cols) * ch + 30
        d.text((ox, oy - 25), p.name[-34:], fill='black')

        def P(q):
            return ox + (q[0] - x0) * scale, oy + h - 60 - (q[1] - y0) * scale

        for i, s in enumerate(p.segs()):
            pts = [P(q) for q in s.samples(24)]
            d.line(pts, fill=('#c0392b', '#2471a3', '#1e8449', '#7d3c98')[i % 4], width=2)
            d.ellipse([pts[0][0] - 3, pts[0][1] - 3, pts[0][0] + 3, pts[0][1] + 3], fill='black')
            mid = pts[len(pts) // 2]
            d.text((mid[0] + 3, mid[1] - 10), s.name, fill='black')
    img.save(path)
    return path


# ---------------------------------------------------------------- seam checks (offline)
def seam_length(p, e):
    if isinstance(e, (list, tuple)) and not isinstance(e, str):
        if e and e[0] == 'int':
            return None
        return sum(p.edge_length(x) for x in e)
    return p.edge_length(e)


def seam_ranges(seam):
    """((start, end) of a, (start, end) of b) for a partial seam, else None.

    A seam is (a, edge_a, b, edge_b[, reverse[, ranges]]); ranges are fractions of each line
    measured from that line's own start point (MD 2026.1.219+ partial sewing)."""
    return seam[5] if len(seam) > 5 and seam[5] is not None else None


def check_seams(seams, tol=0.02, allow=()):
    """Raise if a seam pairs edges whose lengths differ by more than tol (fraction).

    Deliberate gathers/eases go in `allow` as (panel_name, edge) of either side.
    Mismatch is the main cause of puckers, strain rings and holes. Partial seams compare
    the sewn portions only.
    """
    bad = []
    for seam in seams:
        a, ea, b, eb = seam[:4]
        la, lb = seam_length(a, ea), seam_length(b, eb)
        if la is None or lb is None:
            continue
        ranges = seam_ranges(seam)
        if ranges:
            (sa, ta), (sb, tb) = ranges
            if not (0 <= sa < ta <= 1 and 0 <= sb < tb <= 1):
                raise ValueError(
                    f'{a.name}:{ea} / {b.name}:{eb}: ranges must be 0 <= start < end <= 1'
                )
            la, lb = la * (ta - sa), lb * (tb - sb)
        key = {(a.name, str(ea)), (b.name, str(eb))}
        if key & {(n, str(e)) for n, e in allow}:
            continue
        if abs(la - lb) / max(la, lb) > tol:
            bad.append(f'{a.name}:{ea} {la:.1f} mm vs {b.name}:{eb} {lb:.1f} mm')
    if bad:
        raise ValueError('seam length mismatch:\n  ' + '\n  '.join(bad))


def open_edges(panels, seams):
    """Edges that no seam uses — every one of them must be an intended opening (hem, cuff, face)."""
    used = set()
    for a, ea, b, eb, *_ in seams:
        for p, e in ((a, ea), (b, eb)):
            for x in (
                e
                if isinstance(e, (list, tuple)) and not isinstance(e, str) and e[0] != 'int'
                else [e]
            ):
                used.add((id(p), x))
    return {p.name: [e[0] for e in p.edges if (id(p), e[0]) not in used] for p in panels}


def check_openings(panels, seams, expected):
    """expected: {panel_name: [edge, ...]} intended open edges. Raise on any other unsewn edge."""
    bad = []
    for name, edges in open_edges(panels, seams).items():
        extra = sorted(set(edges) - set(expected.get(name, [])))
        if extra:
            bad.append(f'{name}: unsewn {extra}')
    if bad:
        raise ValueError('unsewn edges (holes):\n  ' + '\n  '.join(bad))
