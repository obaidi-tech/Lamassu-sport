"""Bar charts drawn on our side as inline SVG, so a post can carry a chart without any script or outside service.

In a post, a paragraph (no blank lines inside) such as:

    ::: chart
    title: مباريات الفارق الكبير تضاعفت مع 48 منتخباً
    subtitle: نسبة مباريات دور المجموعات المحسومة بفارق 5 أهداف أو أكثر
    unit: %
    highlight: 2025, 2026
    note: نسخ 24 منتخباً: 2017-2023 · نسخ 48 منتخباً: 2025-2026
    source: حسابات لاماسو من نتائج الفيفا
    - 2017 | 8.3 | 3 مباريات
    - 2025 | 18.1 | 13 مباراة
    :::

Each '- ' line is: label | value | optional small line under the value. Bars run in the order given
(left to right). 'highlight' lists the labels drawn in the accent colour; the rest are grey.
'type: hbar' draws horizontal bars instead (good for long names, e.g. teams), sorted as given.
'type: donut' draws a ring of shares with a legend (value and percent); 'center:' and 'center_sub:'
set the words in the middle (default: the total). 'type: line' draws points joined by a line, in the
order given (good for a trend). 'type: stats' draws figure tiles: '- label | value | small line', where
value is free text (e.g. £22.6m). A chart may also carry 'stats:' tiles under it with
'= label | value | small line' lines.
All words are escaped; colours come from the page's CSS, so the chart follows the dark theme.
"""
import math
from html import escape

from markupsafe import Markup


def _num(s):
    try:
        return float(s.replace("٫", ".").replace(",", "").strip())
    except ValueError:
        return None


def _parse(block: str):
    meta, rows = {}, []
    for line in block.splitlines()[1:]:
        line = line.strip()
        if line.startswith("- "):
            parts = [c.strip() for c in line[2:].split("|")]
            raw = parts[1] if len(parts) > 1 else ""
            v = _num(raw) if raw else None
            if v is not None or meta.get("type") == "stats":
                rows.append({"label": parts[0], "value": v, "raw": raw, "sub": parts[2] if len(parts) > 2 else ""})
        elif line.startswith("= "):
            parts = [c.strip() for c in line[2:].split("|")]
            meta.setdefault("_tiles", []).append({"label": parts[0], "raw": parts[1] if len(parts) > 1 else "",
                                                  "sub": parts[2] if len(parts) > 2 else ""})
        elif ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip()
    return meta, rows


def _fmt(v, unit):
    s = f"{v:g}" if abs(v - round(v)) > 1e-9 else f"{int(round(v))}"
    return f"{s}{unit}" if unit in ("%", "٪") else (f"{s} {unit}" if unit else s)


def _text(x, y, words, cls, anchor="middle", size=13, weight=400):
    return (f'<text direction="rtl" x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" font-size="{size}" '
            f'font-weight="{weight}" class="{cls}">{escape(words)}</text>')


def bar_chart(block: str) -> Markup:
    meta, rows = _parse(block)
    if not rows:
        return Markup("")
    kind = meta.get("type", "")
    if kind == "stats":
        return Markup(_figure(meta, _tiles(rows)))
    unit = meta.get("unit", "")
    hi = {h.strip() for h in meta.get("highlight", "").replace("،", ",").split(",") if h.strip()}
    title, sub = meta.get("title", ""), meta.get("subtitle", "")
    top = max(r["value"] for r in rows) or 1
    W = 640
    parts = []
    y0 = 8 + (24 if title else 0) + (20 if sub else 0)
    if title:
        parts.append(_text(W - 12, 24, title, "chart__title", "start", 16, 700))
    if sub:
        parts.append(_text(W - 12, 24 + (20 if title else 0), sub, "chart__muted", "start", 12))
    if kind == "donut":
        H = _donut(parts, rows, meta, unit, W, y0)
    elif kind == "line":
        H = _line(parts, rows, meta, unit, hi, W, y0)
    elif kind == "hbar":
        lab_w, row_h, bar_h = 170, 34, 20
        y = y0 + 16
        span = W - 12 - lab_w - 12 - 70
        for r in rows:
            w = max(2, r["value"] / top * span)
            x1 = W - 12 - lab_w - 12          # bars grow right-to-left, from the label side
            cls = "chart__bar chart__bar--hi" if r["label"] in hi else "chart__bar"
            parts.append(f'<rect x="{x1 - w:.1f}" y="{y:.1f}" width="{w:.1f}" height="{bar_h}" rx="3" class="{cls}">'
                         f'<title>{escape(r["label"])}: {escape(_fmt(r["value"], unit))}</title></rect>')
            parts.append(_text(W - 12, y + 15, r["label"], "chart__ink", "start", 13))
            parts.append(_text(x1 - w - 6, y + 15, _fmt(r["value"], unit) + (f" · {r['sub']}" if r["sub"] else ""),
                               "chart__ink", "start", 12, 600))
            y += row_h
        H = y + 10
    else:
        n = len(rows)
        left, right = 40, W - 40
        band = (right - left) / n
        bw = min(80, band * 0.55)
        plot_h = 190
        base = y0 + 40 + plot_h
        for i, r in enumerate(rows):
            cx = left + band * i + band / 2
            h = max(2, r["value"] / top * plot_h)
            cls = "chart__bar chart__bar--hi" if r["label"] in hi else "chart__bar"
            parts.append(f'<rect x="{cx - bw / 2:.1f}" y="{base - h:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="3" '
                         f'class="{cls}"><title>{escape(r["label"])}: {escape(_fmt(r["value"], unit))}</title></rect>')
            vy = base - h - (22 if r["sub"] else 8)
            parts.append(_text(cx, vy, _fmt(r["value"], unit), "chart__ink", "middle", 15, 700))
            if r["sub"]:
                parts.append(_text(cx, base - h - 7, r["sub"], "chart__muted", "middle", 11))
            parts.append(_text(cx, base + 20, r["label"], "chart__muted", "middle", 13))
        parts.append(f'<line x1="{left - 6}" x2="{right + 6}" y1="{base}" y2="{base}" class="chart__axis"/>')
        H = base + 32
    aria = title or sub or "رسم بياني"
    svg = (f'<svg viewBox="0 0 {W} {H:.0f}" role="img" aria-label="{escape(aria)}" '
           f'xmlns="http://www.w3.org/2000/svg">{"".join(parts)}</svg>')
    extra = _tiles(meta["_tiles"]) if meta.get("_tiles") else ""
    return Markup(_figure(meta, svg + extra))


def _figure(meta, inner):
    cap = []
    if meta.get("note"):
        cap.append(escape(meta["note"]))
    if meta.get("source"):
        cap.append("المصدر: " + escape(meta["source"]))
    head = ""
    if meta.get("type") == "stats" and meta.get("title"):
        head = f'<p class="chart__head">{escape(meta["title"])}</p>'
    return (f'<figure class="chart">{head}{inner}'
            + (f'<figcaption>{" — ".join(cap)}</figcaption>' if cap else "") + "</figure>")


def _tiles(rows):
    out = []
    for r in rows:
        raw = r.get("raw") or ""
        out.append(f'<div class="chart__tile"><span class="chart__tile-label">{escape(r["label"])}</span>'
                   f'<strong class="chart__tile-value" dir="auto">{escape(raw)}</strong>'
                   + (f'<span class="chart__tile-sub">{escape(r["sub"])}</span>' if r.get("sub") else "") + "</div>")
    return f'<div class="chart__tiles">{"".join(out)}</div>'


def _arc(cx, cy, r0, r1, a0, a1):
    """Ring segment from angle a0 to a1 (radians, 0 = top, clockwise)."""
    def pt(r, a):
        return cx + r * math.sin(a), cy - r * math.cos(a)
    large = 1 if a1 - a0 > math.pi else 0
    x0, y0 = pt(r1, a0); x1, y1 = pt(r1, a1); x2, y2 = pt(r0, a1); x3, y3 = pt(r0, a0)
    return (f"M{x0:.2f},{y0:.2f} A{r1},{r1} 0 {large} 1 {x1:.2f},{y1:.2f} "
            f"L{x2:.2f},{y2:.2f} A{r0},{r0} 0 {large} 0 {x3:.2f},{y3:.2f} Z")


def _donut(parts, rows, meta, unit, W, y0):
    total = sum(r["value"] for r in rows) or 1
    R, r_in = 92, 60
    cx, cy = 24 + R, y0 + 22 + R
    a = 0.0
    for i, r in enumerate(rows):
        frac = r["value"] / total
        a1 = a + frac * 2 * math.pi
        if frac >= 0.9999:
            a1 = a + 2 * math.pi - 1e-4
        parts.append(f'<path d="{_arc(cx, cy, r_in, R, a, a1)}" class="chart__s{i % 6 + 1}">'
                     f'<title>{escape(r["label"])}: {escape(_fmt(r["value"], unit))}</title></path>')
        a = a1
    center = meta.get("center") or _fmt(total, unit)
    parts.append(_text(cx, cy + 4, center, "chart__ink", "middle", 20 if len(center) < 10 else 16, 800))
    if meta.get("center_sub"):
        parts.append(_text(cx, cy + 24, meta["center_sub"], "chart__muted", "middle", 11))
    # legend on the right (RTL reading side)
    lx = W - 12
    ly = y0 + 30
    step = max(54, (2 * R) / max(1, len(rows)))
    for i, r in enumerate(rows):
        pct = r["value"] / total * 100
        parts.append(f'<circle cx="{lx - 6:.1f}" cy="{ly - 5:.1f}" r="6" class="chart__s{i % 6 + 1}"/>')
        parts.append(_text(lx - 20, ly, r["label"], "chart__ink", "start", 14, 600))
        parts.append(_text(lx - 20, ly + 20, _fmt(r["value"], unit), "chart__ink", "start", 15, 800))
        parts.append(_text(lx - 20, ly + 38, f"{pct:.1f}%" + (f" · {r['sub']}" if r["sub"] else ""),
                           "chart__muted", "start", 12))
        ly += step
    return max(cy + R + 16, ly)


def _line(parts, rows, meta, unit, hi, W, y0):
    vals = [r["value"] for r in rows]
    lo = float(meta["min"]) if meta.get("min") else min(0, min(vals))
    top = float(meta["max"]) if meta.get("max") else max(vals) * 1.15 or 1
    left, right = 50, W - 50
    plot_h = 180
    base = y0 + 40 + plot_h
    n = len(rows)
    xs = [right - (right - left) * (i / (n - 1) if n > 1 else 0.5) for i in range(n)]   # RTL: first point on the right
    ys = [base - (v - lo) / (top - lo) * plot_h for v in vals]
    for k in range(1, 4):
        gy = base - plot_h * k / 4
        parts.append(f'<line x1="{left - 10}" x2="{right + 10}" y1="{gy:.1f}" y2="{gy:.1f}" class="chart__grid"/>')
    if meta.get("threshold"):
        tv = float(meta["threshold"])
        ty = base - (tv - lo) / (top - lo) * plot_h
        parts.append(f'<line x1="{left - 10}" x2="{right + 10}" y1="{ty:.1f}" y2="{ty:.1f}" class="chart__ref"/>')
        parts.append(_text(left - 10, ty - 6, meta.get("threshold_label", _fmt(tv, unit)), "chart__muted", "end", 11))
    area = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    parts.append(f'<polygon points="{xs[0]:.1f},{base} {area} {xs[-1]:.1f},{base}" class="chart__area"/>')
    parts.append(f'<polyline points="{area}" class="chart__line"/>')
    for r, x, y in zip(rows, xs, ys):
        cls = "chart__dot chart__dot--hi" if (r["label"] in hi or r is rows[-1]) else "chart__dot"
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" class="{cls}">'
                     f'<title>{escape(r["label"])}: {escape(_fmt(r["value"], unit))}</title></circle>')
        parts.append(_text(x, y - 14, _fmt(r["value"], unit), "chart__ink", "middle", 15, 800))
        parts.append(_text(x, base + 20, r["label"], "chart__muted", "middle", 12))
        if r["sub"]:
            parts.append(_text(x, base + 36, r["sub"], "chart__muted", "middle", 11))
    parts.append(f'<line x1="{left - 10}" x2="{right + 10}" y1="{base}" y2="{base}" class="chart__axis"/>')
    return base + (44 if any(r["sub"] for r in rows) else 30)
