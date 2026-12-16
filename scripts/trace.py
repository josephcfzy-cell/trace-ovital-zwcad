"""Read CAD IMAGE references, prepare visual tiles and export traced vertices as WCS DXF."""
import argparse
import csv
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
import ezdxf
import land_symbols as land
from ezdxf.math import Vec2, is_point_in_polygon_2d
from ezdxf.lldxf.const import VALID_DXF_LINEWEIGHTS
from PIL import Image, ImageDraw
import numpy as np

DEFAULT = Path(__file__).resolve().parents[1] / "assets" / "layers.json"


def require(test, message):
    if not test:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def fresh(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def digest(path):
    with path.open("rb") as src:
        h = hashlib.sha256()
        for chunk in iter(lambda: src.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def point(x):
    require(isinstance(x, (list, tuple)) and len(x) == 2 and
            all(type(v) in (int, float) and math.isfinite(v) for v in x), "需要有限的二维数值")
    return np.array(x, dtype=float)


def scan(path):
    require(path.suffix.lower() == ".dxf", "需要保留 IMAGE 的 DXF")
    doc = ezdxf.readfile(path)
    images = []
    for e in doc.modelspace().query("IMAGE"):
        a, ref = e.dxf, e.image_def
        images.append(dict(handle=a.handle, layer=a.layer, file=ref.dxf.filename if ref else None,
                           size=list(a.image_size)[:2], insert=list(a.insert),
                           u=list(a.u_pixel), v=list(a.v_pixel), clipped=bool(a.clipping),
                           layer_off=doc.layers.get(a.layer).is_off() or doc.layers.get(a.layer).is_frozen()))
    return dict(units=int(doc.units), images=images,
                blocks_with_images=[b.name for b in doc.blocks if not b.is_any_layout and len(b.query("IMAGE"))],
                xrefs=[b.name for b in doc.blocks if b.block.is_xref],
                layers=[l.dxf.name for l in doc.layers])


def basis(info):
    u, v, p = [np.asarray(info[k], dtype=float) for k in ("u","v","insert")]
    require(np.isfinite([p,u,v]).all() and abs(u[2])+abs(v[2]) < 1e-12, "仅支持水平二维影像")
    m = np.column_stack((u[:2], -v[:2]))
    require(np.linalg.cond(m) < 1e8, "影像变换退化")
    return p[:2] + info["size"][1]*v[:2], m


def grid(tile, dest):
    # Diagnostic axes in native tile coordinates. The original tile stays separate.
    w,h=tile.size
    canvas=tile.convert("RGBA")
    draw=ImageDraw.Draw(canvas,"RGBA")
    for i in range(0,w,100):
        for j in range(0,h,100):
            draw.line((i-5,j,i+5,j),fill="yellow")
            draw.line((i,j-5,i,j+5),fill="yellow")
            draw.text((i+3,j+3),f"{i},{j}",fill="white",stroke_width=1,stroke_fill="black")
    canvas.convert("RGB").save(dest)


def prepare(a):
    data = scan(a.dxf)
    chosen = [e for e in data['images'] if e['handle'] == a.handle.upper()]
    require(len(chosen)==1, "未找到指定的模型空间 IMAGE")
    info = chosen[0]
    require(info["file"] and not info["clipped"], "参照缺失或启用裁剪，需先核实实际裁剪范围")
    name = info['file'].replace('\\','/').split('/')[-1]
    require(name.casefold() == a.image.name.casefold() or a.confirm_file,
            "文件名与参照不符，确认是同一原图后才可用 --confirm-file")
    origin, m = basis(info)
    out = fresh(a.out)
    with Image.open(a.image) as src:
        w, h = src.size
        require([w,h] == info['size'], "像素尺寸与 CAD 参照不符，不能拉伸配准")
        require(0 <= a.overlap < a.tile/2 and 128 <= a.tile <= 8192, "分块大小或重叠无效")
        tiles = {}
        for y in range(0,h,a.tile-a.overlap):
            for x in range(0,w,a.tile-a.overlap):
                if (x and w-x <= a.overlap) or (y and h-y <= a.overlap):
                    continue
                box = (x,y,min(x+a.tile,w),min(y+a.tile,h))
                file = f"x{x}_y{y}.png"
                tile = src.crop(box).convert("RGB")
                tile.save(out/file)
                if a.grid:
                    grid(tile,out/("grid_"+file))
                tiles[file] = box
    info.update(units=data['units'], image_sha256=digest(a.image), dxf_sha256=digest(a.dxf),
                tiles=tiles, corners_wcs=[(origin+m@p).tolist() for p in [[0,0],[w,0],[w,h],[0,h]]])
    save(out/"map.json",info)
    save(out/"trace.json",{"handle":info["handle"],"features":[],"unresolved":[]})
    print(json.dumps({"tiles":len(tiles),"corners":info["corners_wcs"], "units":info["units"],
                      "pixel_size":np.linalg.norm(m,axis=0).tolist()},ensure_ascii=False))


def pairs(points, closed):
    return list(zip(points, points[1:] + (points[:1] if closed else [])))


def cross(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def intersects(a,b,c,d,proper=False):
    if any(max(a[i],b[i]) < min(c[i],d[i]) or max(c[i],d[i]) < min(a[i],b[i]) for i in (0,1)):
        return False
    x,y = cross(a,b,c)*cross(a,b,d), cross(c,d,a)*cross(c,d,b)
    return (x < 0 and y < 0) if proper else (x <= 0 and y <= 0)


def check_shape(p,closed):
    require(len(p) >= (3 if closed else 2) and len(set(p)) == len(p), "顶点不足或重复")
    edges = pairs(p,closed)
    for i,(a,b) in enumerate(edges):
        if i or closed:
            c = edges[i-1][0]
            require(abs(cross(c,a,b)) > 1e-9 or
                    sum((c[k]-a[k])*(b[k]-a[k]) for k in (0,1)) <= 0,"线段回折")
        for j in range(i+2,len(edges)):
            if closed and i==0 and j==len(edges)-1:
                continue
            require(not intersects(a,b,*edges[j]), "自交或自触")
    if closed:
        require(abs(sum(cross(p[0],a,b) for a,b in edges)) > 1e-8, "零面积")


def key(points,closed):
    q = [tuple(round(float(n),7) for n in p) for p in points]
    if closed:
        i = q.index(min(q))
        q = q[i:]+q[:i]
        q.append(q[0])
    return min(tuple(q),tuple(reversed(q)))


def overlap(p,q):
    for a,b in ((p,q),(q,p)):
        poly = [Vec2(pt) for pt in b]
        for x,y in pairs(a,True):
            if any(is_point_in_polygon_2d(Vec2(pt),poly)==1 for pt in
                   (x,((x[0]+y[0])/2,(x[1]+y[1])/2))):
                return True
    return any(intersects(*e,*f,proper=True) for e in pairs(p,True) for f in pairs(q,True))


def settings(doc,cfg,source,notes):
    require(type(cfg['scale']) is int and cfg['scale']>0, "比例尺分母错误")
    names = set()
    for name,pattern in cfg.get("patterns",{}).items():
        require(len(pattern)>1 and sum(map(abs,pattern))>0,
                "需使用独立线型名和有效的 DXF 虚实段")
        doc.linetypes.add(name,pattern=[sum(map(abs,pattern)),*pattern])
    for k,(name,closed,color,weight,lt) in cfg["layers"].items():
        require(name.casefold() not in names and name not in doc.layers, "图层重名 "+name)
        names.add(name.casefold())
        require(type(color) is int and 1<=color<=255 and weight in VALID_DXF_LINEWEIGHTS, "无效颜色或线宽")
        if k in land.NAMES:
            require(closed is None, "地类须使用符号配置，请升级图层表 "+k)
            if land.NAMES[k] in source.blocks:
                notes.append(land.NAMES[k]+" 与原图图块重名，导入前核查图块定义")
        elif k in cfg.get("global_width",{}):
            w=cfg["global_width"][k]
            require(type(w) in (int,float) and math.isfinite(w) and w>=0, "无效全局宽度")
        require(lt in doc.linetypes,"未定义线型 "+lt)
        doc.layers.add(name,color=color,linetype=lt,lineweight=weight,plot=k!="review")
        if name in source.layers:
            old=source.layers.get(name).dxf
            if (old.color,old.lineweight,old.linetype.upper()) != (color,weight,lt.upper()):
                notes.append(name+" 与原图同名层样式不同，粘贴前核对")
            if source.layers.get(name).is_locked() or source.layers.get(name).is_frozen() or source.layers.get(name).is_off():
                notes.append(name+" 在原图已锁、已冻结或关闭")


def feature(f,info,layers):
    kind=f['kind']
    require(kind in layers, "未配置类别 "+kind)
    review=f.get("review",False)
    require(type(review) is bool,"review 应为布尔值")
    review=review or kind=="review"
    require(not review or str(f.get("note") or "").strip(), "待核项必须说明原因")
    closed=True if kind in land.NAMES else layers[kind][1]
    if closed is None:
        closed=f.get("closed")
    require(type(closed) is bool and f.get("closed",closed) is closed,"开闭属性不符")
    tile=f.get("tile")
    x,y,r,b=info["tiles"][tile] if tile else (0,0,*info['size'])
    points=[]
    for pt in f["points"]:
        u,v=point(pt)
        require(0<=u<=r-x and 0<=v<=b-y, "顶点超出影像或分块")
        points.append((float(x+u),float(y+v)))
    if closed and len(points)>1 and points[0]==points[-1]:
        points.pop()
    check_shape(points,closed)
    return points,closed,layers["review" if review else kind][0],review


def safe(v):
    return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v


def build(a):
    cfg=read(a.config)
    source=ezdxf.readfile(a.dxf)
    doc=ezdxf.new("R2010",units=source.units)
    doc.header["$INSUNITS"]=int(source.units)
    doc.header["$INSBASE"]=(0,0,0)
    notes=[]
    settings(doc,cfg,source,notes)
    base_hash=digest(a.dxf)
    originals={e["handle"]:e for e in scan(a.dxf)["images"]}
    records,lookup,areas,issues,previews=[],{},[],[],[]
    ids=set()
    maxerr=0.
    land_counts={}
    excluded_keys={}
    scale=None
    widths=cfg.get("global_width",{})
    require({"road","street","house","pond","river","stream","canal"} <= widths.keys(),
            "请使用包含 global_width 的新版图层配置")
    spacing=cfg.get("symbol_spacing_mm",10)
    for folder in a.jobs:
        data=read(folder/"trace.json")
        info=read(folder/"map.json")
        require(info['dxf_sha256']==base_hash and info["handle"]==data["handle"], "底图或参照不匹配")
        original=originals[info['handle']]
        require(all(info[k]==v for k,v in original.items()) and not info["clipped"],"参照数据已变")
        o,m=basis(info)
        inv=np.linalg.inv(m)
        issues.extend({"image":info['handle'],"item":i} for i in data.get("unresolved",[]))
        if info["insert"][2]!=0:
            notes.append("参照有非零插入高程，成果为 Z=0 的二维平面线划")
        traces=[]
        for f in data["features"]:
            fid=f['id']
            require(isinstance(fid,str) and fid.strip() and fid not in ids,"编号空白或重复 "+str(fid))
            ids.add(fid)
            try:
                p,closed,layer,review=feature(f,info,cfg["layers"])
            except (ValueError,KeyError,TypeError) as exc:
                raise ValueError(f"{fid} {exc}") from exc
            world=[tuple(o+m@pt) for pt in p]
            sig=key(world,closed)
            require(sig not in lookup, f"{fid} 与 {lookup.get(sig)} 重复")
            lookup[sig]=fid
            kind=f['kind']
            is_land=kind in land.NAMES
            group="land" if is_land or kind=="pond" else "building" if kind=="house" else None
            if closed and group and not review:
                areas.append((group,fid,world))
            if is_land:
                holes=[]
                for ring in f.get("exclude",[]):
                    hole,_,_,_=feature(dict(f, points=ring),info,cfg["layers"])
                    holes.append([tuple(o+m@pt) for pt in hole])
                excluded_keys[fid]={key(ring,True) for ring in holes}
                if scale is None:
                    scale=land.symbol_scale(cfg,int(source.units))
                positions=land.centers(kind,world,holes,scale,spacing)
                land_counts[fid]=len(positions)
                if not positions:
                    issues.append(dict(image=info["handle"],item=dict(id=fid,kind=kind,
                        location=p[0],reason="未找到能容纳完整符号的位置，请复核地块或排除区")))
                    continue
                block=land.define_block(doc,kind)
                attrs=dict(layer=layer,xscale=scale,yscale=scale,zscale=scale)
                if review:
                    # Preserve the land symbol style on the shared non-plotting QC layer.
                    attrs["color"],attrs["lineweight"]=cfg["layers"][kind][2:4]
                for idx,xy in enumerate(positions,1):
                    ent=doc.modelspace().add_blockref(block,xy,dxfattribs=attrs)
                    records.append([fid,info["handle"],ent.dxf.handle,kind,layer,"","","","",
                                    *xy,"待核" if review else "影像判读",f.get("note",""),
                                    "INSERT","",block,idx])
                    pixel=tuple(inv@(np.asarray(xy)-o))
                    traces.append((ent.dxf.handle,[pixel],None,review,kind,layer))
                continue
            require(not f.get("exclude"),"exclude 仅用于地类符号")
            attrs={"layer":layer,"const_width":widths.get(kind,0.)}
            if review and kind in widths:
                attrs["color"]=cfg["layers"][kind][2]
            ent=doc.modelspace().add_lwpolyline(world,format="xy",close=closed,dxfattribs=attrs)
            length=sum(math.dist(x,y) for x,y in pairs(world,closed))
            area=abs(sum(cross(world[0],x,y) for x,y in pairs(world,True)))/2 if closed else ""
            records.append([fid,info["handle"],ent.dxf.handle,kind,layer,int(closed),len(p),length,area,
                            *world[0],"待核" if review else "影像判读",f.get('note',''),"LWPOLYLINE",attrs["const_width"],"",""])
            traces.append((ent.dxf.handle,p,closed,review,kind,layer))
        previews.append((folder,info,o,inv,traces))
    require(records or land_counts,"没有可绘要素，先完成影像判读")
    boxes=sorted([(min(x for x,y in p),max(x for x,y in p),min(y for x,y in p),max(y for x,y in p),g,i,p)
                  for g,i,p in areas])
    for n,(_,xmax,ymin,ymax,g,i,p) in enumerate(boxes):
        for j in range(n+1,len(boxes)):
            x,_,y,z,k,t,q=boxes[j]
            if x>=xmax:
                break
            if g!=k or y>=ymax or z<=ymin:
                continue
            if ((excluded_keys.get(i) and key(q,True) in excluded_keys[i]) or
                    (excluded_keys.get(t) and key(p,True) in excluded_keys[t])):
                continue
            if overlap(p,q):
                notes.append(f"检查面重叠 {i} / {t}")
    out=fresh(a.out)
    filename=out/"trace_1to{}.dxf".format(cfg['scale'])
    from ezdxf import zoom
    from ezdxf import bbox
    if records:
        limits=bbox.extents(doc.modelspace())
        doc.modelspace().dxf.extmin = limits.extmin
        doc.modelspace().dxf.extmax = limits.extmax
        zoom.extents(doc.modelspace(),factor=1.05)
    else:
        notes.append("未生成可放置的实体，详见待核清单")
    doc.saveas(filename)
    check=ezdxf.readfile(filename)
    audit=check.audit()
    require(not audit.errors and not audit.fixes and len(check.modelspace())==len(records)
            and check.units==source.units,"DXF 回读校验失败")
    for folder,info,o,inv,traces in previews:
        shapes=[]
        for handle,p,closed,rev,kind,layer in traces:
            e=check.entitydb[handle]
            require(e.dxf.layer==layer,"回读图层不一致")
            if kind in land.NAMES:
                require(e.dxftype()=="INSERT" and e.dxf.name==land.NAMES[kind]
                        and e.dxf.xscale==e.dxf.yscale==scale,"地类符号回读不一致")
                style=check.layers.get(layer).dxf
                aci=style.color if e.dxf.color==256 else e.dxf.color
                weight=style.lineweight if e.dxf.lineweight==-1 else e.dxf.lineweight
                require([aci,weight]==cfg["layers"][kind][2:4],"地类符号色号或线宽回读不一致")
                def pixel(pt):
                    return tuple(inv@(np.array([pt.x,pt.y])-o))
                maxerr=max(maxerr,math.dist(pixel(e.dxf.insert),p[0]))
                for stroke in land.preview_paths(e):
                    shapes.append(([pixel(pt) for pt in stroke],rev))
                continue
            require(e.dxftype()=="LWPOLYLINE" and e.dxf.const_width==widths.get(kind,0.),
                    "多段线全局宽度回读不一致")
            if kind in widths:
                aci=check.layers.get(layer).dxf.color if e.dxf.color==256 else e.dxf.color
                require(aci==cfg["layers"][kind][2],"多段线颜色回读不一致")
            coords=[tuple(inv@(np.asarray(pt)-o)) for pt in e.get_points("xy")]
            require(e.closed==closed and len(coords)==len(p),"多段线回读不一致")
            maxerr=max(maxerr,max(math.dist(x,y) for x,y in zip(coords,p)))
            shapes.append((coords+[coords[0]] if closed else coords,rev))
        for tile,(x,y,r,b) in info['tiles'].items():
            require(Path(tile).name==tile,"分块文件名无效")
            with Image.open(folder/tile) as t:
                overlay=t.convert("RGB")
            draw=ImageDraw.Draw(overlay)
            touched=False
            for path,rev in shapes:
                if max(u for u,v in path)<x or min(u for u,v in path)>r or max(v for u,v in path)<y or min(v for u,v in path)>b:
                    continue
                local=[(u-x,v-y) for u,v in path]
                draw.line(local,fill="#171717",width=3)
                draw.line(local,fill="#ff44de" if rev else "#43ffda",width=1)
                touched=True
            if touched:
                overlay.save(out/(info["handle"]+"_"+tile))
    require(maxerr<1e-4, "坐标往返数值误差过大")
    with (out/"清单.csv").open("w",encoding="utf-8-sig",newline="") as file:
        w=csv.writer(file)
        w.writerow("编号 影像句柄 实体句柄 类别 图层 闭合 顶点数 长度_图形单位 面积_平方图形单位 首点或插入X 首点或插入Y 状态 说明 实体类型 全局宽度_图形单位 符号块 地块内序号".split())
        w.writerows([safe(x) for x in row] for row in records)
    with (out/"图层.csv").open("w",encoding="utf-8-sig",newline="") as file:
        w=csv.writer(file)
        w.writerow(["类别","图层","闭合","颜色ACI","线宽mm","线型","可打印","实体数","实体类型","全局宽度_图形单位","符号块"])
        counts=Counter(r[4] for r in records)
        for k,(name,closed,*_) in cfg["layers"].items():
            l=check.layers.get(name).dxf
            w.writerow([safe(k),safe(name),closed,l.color,l.lineweight/100,safe(l.linetype),l.plot,counts[name],
                        "INSERT" if k in land.NAMES else "混合" if k=="review" else "LWPOLYLINE",
                        "" if k in land.NAMES or k=="review" else widths.get(k,0.),land.NAMES.get(k,"")])
    qa=dict(scale=cfg["scale"],profile=cfg["profile"],units=int(check.units),
            counts=Counter(r[4] for r in records),review=sorted({r[0] for r in records if r[11]=="待核"}),
            global_width=widths,symbol_counts=land_counts,symbol_spacing_mm=spacing,
            symbol_spacing_units=spacing*scale if scale is not None else None,
            unresolved=issues,warnings=list(dict.fromkeys(notes)),roundtrip_max_px=maxerr,
            status="影像判读草图。往返值仅反映数值转换，不代表实测精度。")
    save(out/"QA.json",qa)
    print(json.dumps(qa,ensure_ascii=False))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest="cmd",required=True)
    s=sub.add_parser("scan")
    s.add_argument("dxf",type=Path)
    t=sub.add_parser("prepare")
    for k in ("dxf","handle","image","out"):
        t.add_argument(k,type=str if k=="handle" else Path)
    t.add_argument("--tile",type=int,default=1024)
    t.add_argument("--overlap",type=int,default=96)
    t.add_argument("--grid",action="store_true")
    t.add_argument("--confirm-file",action="store_true")
    b=sub.add_parser("build")
    b.add_argument("dxf",type=Path)
    b.add_argument("out",type=Path)
    b.add_argument("jobs",type=Path,nargs="+")
    b.add_argument("--config",type=Path,default=DEFAULT)
    args=parser.parse_args()
    if args.cmd=="scan":
        print(json.dumps(scan(args.dxf),ensure_ascii=False,indent=2))
    elif args.cmd=="prepare":
        prepare(args)
    else:
        build(args)
