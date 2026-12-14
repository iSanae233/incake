"""Pure geometry for the existing SVG read contracts."""


def linechart(points, w=420, h=130, pad=28):
    if not points:
        return None
    vals = [float(v) for _, v in points]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    lo -= span * 0.18
    hi += span * 0.18
    n = len(points)
    coords = []
    for i, v in enumerate(vals):
        x = pad + (w - 2 * pad) * (i / max(n - 1, 1))
        y = h - pad - (h - 2 * pad) * ((v - lo) / (hi - lo))
        coords.append((round(x, 1), round(y, 1)))
    poly = " ".join(f"{x},{y}" for x, y in coords)
    area = f"{coords[0][0]},{h - 6} " + poly + f" {coords[-1][0]},{h - 6}"
    return {"w": w, "h": h, "poly": poly, "area": area,
            "dots": [{"x": x, "y": y, "label": points[i][0],
                      "val": f"{vals[i]:,.0f}"} for i, (x, y) in enumerate(coords)]}


def sankey(sources, sinks, w=860, body_h=280):
    if not sources or not sinks:
        return None
    total = float(sum(v for _, v, _ in sources)) or 1.0
    gutter, bar = 168, 16
    pad_top = 26
    gap = 10

    def stack(items, x):
        usable = body_h - gap * max(len(items) - 1, 0)
        y = pad_top
        out = []
        for label, v, color in items:
            hgt = max(float(v) / total * usable, 2.5)
            out.append({"label": label, "v": f"{float(v):,.0f}", "color": color,
                        "x": x, "y": round(y, 1), "h": round(hgt, 1)})
            y += hgt + gap
        return out

    def relax_labels(nodes):
        """两行标签需 ~30px：自上而下推挤，避免小节点标签互相重叠"""
        ly = None
        for nd in nodes:
            c = nd["y"] + nd["h"] / 2
            ly = c if ly is None else max(c, ly + 30)
            nd["ly"] = round(ly, 1)
        return nodes

    left = relax_labels(stack(sources, gutter))
    right = relax_labels(stack(sinks, w - gutter - bar))
    hub_x = w / 2 - bar / 2
    flows = []
    for side_nodes, into_hub in ((left, True), (right, False)):
        cursor = pad_top
        for nd, (label, v, color) in zip(side_nodes, (sources if into_hub else sinks)):
            seg = float(v) / total * body_h
            if into_hub:
                x0, x1 = nd["x"] + bar, hub_x
                ty0, by0 = nd["y"], nd["y"] + nd["h"]
                ty1, by1 = cursor, cursor + seg
            else:
                x0, x1 = hub_x + bar, nd["x"]
                ty0, by0 = cursor, cursor + seg
                ty1, by1 = nd["y"], nd["y"] + nd["h"]
            mx = (x0 + x1) / 2
            flows.append({"path": (
                f"M {x0:.1f},{ty0:.1f} C {mx:.1f},{ty0:.1f} {mx:.1f},{ty1:.1f} "
                f"{x1:.1f},{ty1:.1f} L {x1:.1f},{by1:.1f} C {mx:.1f},{by1:.1f} "
                f"{mx:.1f},{by0:.1f} {x0:.1f},{by0:.1f} Z"), "color": color})
            cursor += seg
    # 画布高度随标签排布走：relax_labels 只向下推挤没有下界，最末的小节点
    # 标签会越过 body 底边；前端在 ly-2 / ly+13 各画一行，高度必须罩住 ly+13。
    max_ly = max((nd["ly"] for nd in left + right), default=0.0)
    h = max(body_h + pad_top + 44, max_ly + 13 + 8)
    return {"w": w, "h": round(h, 1), "bar": bar,
            "left": left, "right": right,
            "hub": {"x": hub_x, "y": pad_top, "h": body_h,
                    "label": "本月资金总额", "v": f"{total:,.0f}"},
            "flows": flows}


def diverging(items, w=430, bar_h=18, gap=12, label_w=56):
    """发散条形图（当前唯一消费方：/api/summary 的币种敞口 `expo`）。

    `color`/`fill` 下发**语义 token 名**（前端 `var(--color-<名>)`，不带
    `--color-` 前缀），不是字面 hex——F-21 token 化，分配规则见
    docs/api-contract.md ExpoGeom 一节：
    - `color`：条形本身按正负二分，`pos`/`neg`（口径同 Pulse 的收入/支出）。
    - `fill`（数值文字）：条足够宽（>110px）时嵌进条内，此时条是纯色实底，
      文字必须用「反色可读」——theme.css 给的六个语义色里没有专门的
      「贴在强调色块上的反色文字」token，`bg`（页面/卡片底色，light 主题
      即白）是**最接近的既有 token**（同一份色板早给按钮反色文案用的就是
      这条思路：bright 底配 forest 字）。建议新增项见改造回报。
      条不够宽时贴条外：负值继续用 `neg`（原 `#a94b42`，文字染上条的颜色，
      与条形同一套语义）；正值贴外时原实现故意不用绿字（旧色 `#7d9d82`
      在白底上太浅，读不清），改用中性的 `ink-2`（原 `#4a453b`，两者读数
      接近）——保留这条不对称是可读性考量，不是遗漏。
    """
    if not items:
        return None
    vals = [float(v) for _, v in items]
    neg_max = max((-v for v in vals if v < 0), default=0.0)
    pos_max = max((v for v in vals if v > 0), default=0.0)
    span = (neg_max + pos_max) or 1.0
    plot_x = label_w + 8
    plot_w = w - plot_x - 10
    zero_x = plot_x + plot_w * (neg_max / span)
    rows = []
    y = 8
    for label, v in items:
        v = float(v)
        bw = max(abs(v) / span * plot_w, 1.5)
        x = zero_x - bw if v < 0 else zero_x
        # 数值放置：条足够宽时嵌入条内（反色字），否则贴条外；两端做溢出钳制
        if v < 0:
            if bw > 110:
                vx, anchor, fill = x + 6, "start", "bg"
            elif x - 6 >= plot_x + 44:
                vx, anchor, fill = x - 6, "end", "neg"
            else:
                vx, anchor, fill = zero_x + 6, "start", "neg"
        else:
            if bw > 110:
                vx, anchor, fill = x + bw - 6, "end", "bg"
            elif zero_x + bw + 6 <= w - 44:
                vx, anchor, fill = zero_x + bw + 6, "start", "ink-2"
            else:
                vx, anchor, fill = x + bw - 6, "end", "bg"
        rows.append({"label": label, "y": y, "h": bar_h,
                     "x": round(x, 1), "w": round(bw, 1),
                     "color": "neg" if v < 0 else "pos",
                     "val": f"{v:+,.2f}", "neg": v < 0,
                     "vx": round(vx, 1), "anchor": anchor, "fill": fill})
        y += bar_h + gap
    return {"w": w, "h": y + 4, "zero_x": round(zero_x, 1), "rows": rows}


def dual_linechart(port_points, bench_points, w=460, h=150, pad=30):
    ""







    labels = [lb for lb, _ in port_points] or [lb for lb, _ in bench_points]
    if not labels:
        return None
    n = len(labels)
    vals = [v for _, v in port_points if v is not None] + \
        [v for _, v in bench_points if v is not None]
    if not vals:
        return None
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    lo -= span * 0.18
    hi += span * 0.18

    def series(points):
        coords = []
        for i, (lb, v) in enumerate(points):
            if v is None:
                continue
            x = pad + (w - 2 * pad) * (i / max(n - 1, 1))
            y = h - pad - (h - 2 * pad) * ((v - lo) / (hi - lo))
            coords.append((round(x, 1), round(y, 1), lb, v))
        if not coords:
            return None
        poly = " ".join(f"{x},{y}" for x, y, _, _ in coords)
        return {"poly": poly,
                "dots": [{"x": x, "y": y, "label": lb, "val": f"{v:+.2f}%"}
                         for x, y, lb, v in coords]}

    zero_y = h - pad - (h - 2 * pad) * ((0 - lo) / (hi - lo))
    return {"w": w, "h": h, "zero_y": round(zero_y, 1), "labels": labels,
            "port": series(port_points), "bench": series(bench_points)}
