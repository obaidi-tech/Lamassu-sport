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
All words are escaped; colours come from the page's CSS, so the chart follows the dark theme.
"""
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
            v = _num(parts[1]) if len(parts) > 1 else None
            if v is not None:
                rows.append({"label": parts[0], "value": v, "sub": parts[2] if len(parts) > 2 else ""})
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
    if meta.get("type") == "hbar":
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
    cap = []
    if meta.get("note"):
        cap.append(escape(meta["note"]))
    if meta.get("source"):
        cap.append("المصدر: " + escape(meta["source"]))
    fig = f'<figure class="chart">{svg}' + (f'<figcaption>{" — ".join(cap)}</figcaption>' if cap else "") + "</figure>"
    return Markup(fig)
