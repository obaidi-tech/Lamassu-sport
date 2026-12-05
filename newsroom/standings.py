"""«جداول الترتيب المباشرة»: Sofascore's free league-standings widget, one per competition, on the schedules page.

content/standings.yaml:
    tables:
      - name: الدوري الإنجليزي
        sofascore: <the embed code copied from widgets.sofascore.com, or just its iframe address>
        height: 900            # optional, pixels

A widget is set once and keeps itself current all season. Only an https address on widgets.sofascore.com
is ever put on the page: it is pulled out of whatever was pasted, and nothing else from it is kept.
"""
import html
import os
import re
from urllib.parse import urlparse

import yaml


def _widget_src(raw) -> str:
    s = html.unescape(str(raw or "").strip())
    m = re.search(r'src=["\']([^"\']+)["\']', s)
    url = (m.group(1) if m else s).strip()
    if url.startswith("//"):
        url = "https:" + url
    u = urlparse(url)
    if u.scheme != "https" or u.netloc != "widgets.sofascore.com" or not u.path.startswith("/"):
        return ""
    return url


def load_standings(path: str) -> list:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    out = []
    for t in data.get("tables") or []:
        src = _widget_src(t.get("sofascore"))
        if not src:
            continue
        try:
            height = max(300, min(1600, int(t.get("height") or 900)))
        except (TypeError, ValueError):
            height = 900
        out.append({"name": str(t.get("name") or ""), "src": src, "height": height})
    return out
