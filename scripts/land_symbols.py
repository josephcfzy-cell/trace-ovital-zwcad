"""Editable land-use blocks and regular symbol placement. No parcel entities."""
import math

from ezdxf import units
from ezdxf.math import Vec2, is_point_in_polygon_2d

# Strokes in paper mm about the insertion point, facing WCS north.
NAMES = {"vegetable": "OV_ZB_菜地", "forest": "OV_ZB_林地",
         "paddy": "OV_ZB_水田", "dry": "OV_ZB_旱地"}
STROKES = {
    "vegetable": [
        [(-1, .95), (-.90, .62), (-.69, .37), (-.36, .2), (0, .15),
         (.36, .2), (.69, .37), (.90, .62), (1, .95)],
        [(0, .15), (0, -.95)], [(-.75, -.95), (.75, -.95)]],
    "forest": [[(0, -.45), (0, -1)]],
    "paddy": [[(-1.25, -.48), (1.25, -.48)], [(-.58, .52), (0, -.48), (.58, .52)],
              [(0, -.48), (0, .68)]],
    "dry": [[(-1.25, -.75), (1.25, -.75)], [(0, -.75), (0, .75)]],
}
CIRCLES = {"forest": [((0, .25), .7)]}


def symbol_scale(cfg, unit):
    """Return drawing units per paper mm. Never rescale base coordinates."""
    if unit == 0:
        factor = cfg.get("units_per_metre")
        if not isinstance(factor, (int, float)) or not math.isfinite(factor) or factor <= 0:
            raise ValueError("原图单位未指定，须按实际单位在配置中设置 units_per_metre 才能布设地类符号")
    else:
        factor = units.conversion_factor(6, unit)
    return cfg["scale"] * factor / 1000


def define_block(doc, kind):
    name = NAMES[kind]
    if name in doc.blocks:
        return name
    block = doc.blocks.new(name)
    attrs = dict(layer="0", color=0, lineweight=-2)
    for stroke in STROKES[kind]:
        for a, b in zip(stroke, stroke[1:]):
            block.add_line(a, b, dxfattribs=attrs)
    for center, radius in CIRCLES.get(kind, []):
        block.add_circle(center, radius, dxfattribs=attrs)
    return name


def preview_paths(insert):
    """Use the saved block geometry for the diagnostic overlay."""
    for item in insert.virtual_entities():
        if item.dxftype() == "LINE":
            yield [item.dxf.start, item.dxf.end]
        elif item.dxftype() == "CIRCLE":
            yield list(item.vertices(range(0, 361, 10)))


def centers(kind, outer, holes, scale, spacing_mm):
    """Place a regular grid with enough clearance for the upright symbol."""
    strokes = [Vec2(pt)*scale for stroke in STROKES[kind] for pt in stroke]
    circles = [(Vec2(c)*scale, r*scale) for c,r in CIRCLES.get(kind, [])]
    pad, step = .075*scale, spacing_mm*scale
    radius = max([pt.magnitude for pt in strokes]+[c.magnitude+r for c,r in circles])
    if not math.isfinite(step) or step <= 2*(radius+pad):
        raise ValueError("地类符号间距过小或无效")
    boundary = [Vec2(pt) for pt in outer]
    edges = list(zip(boundary, boundary[1:]+boundary[:1]))
    origin, end = max(edges, key=lambda ab: (ab[1]-ab[0]).magnitude)
    u = (end-origin).normalize()
    v = Vec2(-u.y, u.x)

    def local(ring):
        return [Vec2((pt-origin).dot(u), (pt-origin).dot(v)) for pt in ring]

    def extent(ring):
        x,y = zip(*ring)
        return min(x), max(x), min(y), max(y)

    # Align narrow and strongly concave shapes to their long side. Work
    # relative to a local origin to avoid loss of precision at large WCS values.
    ring = local(boundary)
    l,r,b,t = extent(ring)
    area = abs(sum(a.det(z) for a,z in zip(ring,ring[1:]+ring[:1])))/2
    if min(t-b,r-l) >= step+2*(radius+pad) and area >= .55*(r-l)*(t-b):
        u, v = Vec2(1,0), Vec2(0,1)
        ring = local(boundary)
        l,r,b,t = extent(ring)
    rings = [ring]+[local([Vec2(p) for p in hole]) for hole in holes]

    def footprint(axis):
        coords = [pt.dot(axis) for pt in strokes]
        for c,rad in circles:
            coords.extend([c.dot(axis)-rad, c.dot(axis)+rad])
        return min(coords)-pad, max(coords)+pad

    left,right = footprint(u)
    bottom,top = footprint(v)
    x0,x1,y0,y1 = l-left,r-right,b-bottom,t-top
    if x0>x1 or y0>y1:
        return []
    hx,hy = (right-left)/2, (top-bottom)/2
    ox,oy = (right+left)/2, (top+bottom)/2
    # Segment vs rectangle separating axes. Reject crossing the outline or
    # touching any hole, including a small hole fully inside the footprint.
    fences=[]
    for poly in rings:
        for a,z in zip(poly,poly[1:]+poly[:1]):
            d=z-a
            fences.append(((a+z)*.5, hx+abs(d.x)/2, hy+abs(d.y)/2,
                           d, hx*abs(d.y)+hy*abs(d.x)))

    def fits(x,y):
        p=Vec2(x+ox,y+oy)
        if is_point_in_polygon_2d(p,ring)!=1:
            return False
        if any(is_point_in_polygon_2d(p,h)!=-1 for h in rings[1:]):
            return False
        for mid,ax,ay,d,proj in fences:
            w=p-mid
            if (abs(w.x)<ax-1e-8 and abs(w.y)<ay-1e-8 and
                    abs(w.det(d))<proj-1e-8*d.magnitude):
                return False
        return True

    def world(x,y):
        return tuple(origin+u*x+v*y)

    nx,ny = int((x1-x0)/step)+1,int((y1-y0)/step)+1
    if nx*ny>1000000:
        raise ValueError("单地块格点超过百万，请核对单位与间距或分区处理")

    def starts(lo,hi,n):
        last=hi-(n-1)*step
        mid=(lo+last)/2
        return list(dict.fromkeys([mid,lo,last,lo+step/4,lo+step/2,lo+3*step/4]))

    best=[]
    for sx in starts(x0,x1,nx):
        for sy in starts(y0,y1,ny):
            grid=[]
            for j in range(ny):
                y=sy+j*step
                if y>y1+1e-8:
                    break
                for i in range(nx):
                    x=sx+i*step
                    if x>x1+1e-8:
                        break
                    if fits(x,y):
                        grid.append(world(x,y))
            if len(grid)>len(best):
                best=grid
            if len(best)==nx*ny or (best and nx*ny>4096):
                return best
    if best:
        return best
    for j in (5,4,6,3,7,2,8,1,9,0,10):
        for i in (5,4,6,3,7,2,8,1,9,0,10):
            x,y=x0+(x1-x0)*i/10,y0+(y1-y0)*j/10
            if fits(x,y):
                return [world(x,y)]
    return []
