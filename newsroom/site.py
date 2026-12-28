"""Build the static website from content/ — no server, no database, free hosting (GitHub Pages)."""
import hashlib
import re
import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from .events import upcoming
from .live import load_live
from .standings import load_standings
from . import opps as _opps
from . import tags as _tags
from .cards import covered_label, make_brand_card, make_card, make_social_card, news_label, sources_label

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
MONTHS = {
    "gulf": ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"],
    "levant": ["كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران", "تموز", "آب", "أيلول",
               "تشرين الأول", "تشرين الثاني", "كانون الأول"],
}
DISPLAY_ORDER = ["top5", "other_sports", "nba", "para", "culture", "awareness"]
# Sections kept in the system but hidden for now; their stories show under another section.
#   world → «كرة القدم» (one football section);  orgs «دولي وقاري» → hidden since 5 Nov 2026 at the owner's request:
#   football bodies go to «كرة القدم», the rest (IOC, WADA, CAS, FIBA, athletics) to «رياضات عالمية».
#   To bring «دولي وقاري» back: remove "orgs" here and put it back in DISPLAY_ORDER.
ARCHIVE_DAYS = 30            # after this, a piece with no label of its own is marked «أرشيف»
MERGED = {"world": "top5", "orgs": "top5"}
ORGS_ELSEWHERE = {"ioc", "wada", "cas", "fiba", "world_athletics"}
SEARCH_ALIASES = {        # extra words a reader may type for a section
    "para": "بارالمبي ذوي الإعاقة أصحاب الهمم paralympic",
    "culture": "ثقافة تاريخ فن",
    "nba": "كرة السلة nba",
    "orgs": "فيفا الاتحاد الدولي الاتحاد الآسيوي المنتخبات",
    "opinion": "رأي مقال",
    "top5": "كرة قدم الدوريات الكبرى الدوري الإنجليزي الإسباني الإيطالي فيفا الاتحاد الآسيوي المنتخبات",
}
FEATURE_CATS = {"culture", "awareness"}   # never take the home page lead spot
FILE_LABELS = {"تقرير مرجعي", "قراءة تحليلية", "ملف", "تقرير", "تقرير خاص", "دراسة", "تحقيق"}
COVER_W, COVER_Q = 1200, 75   # published copies of article photos (the stored originals stay as they are)
CARD_DAYS = 30            # newer articles get their own card image; older ones share a category image


from .charts import bar_chart  # noqa: E402


def _table(block: str) -> Markup:
    """'| a | b |' lines → an accessible HTML table; first row is the heading, '|---|' rows are skipped.
    Columns whose cells are numbers are aligned for easy comparison."""
    import re
    rows = []
    for line in block.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        rows.append(cells)
    if not rows:
        return Markup("")
    head, body = rows[0], rows[1:]
    num = lambda c: bool(re.fullmatch(r"[\d٠-٩.,+\-–% ]+", c))  # noqa: E731
    th = "".join(f'<th scope="col">{_inline_links(c)}</th>' for c in head)
    trs = []
    # A score cell such as «0-3» beside «قطر – أستراليا»: numbers would otherwise run left-to-right, putting the
    # home side's goals on the left, under the away team. RLM marks keep each number under its own team.
    score = lambda c: re.fullmatch(r"(\d{1,3})\s*[-–]\s*(\d{1,3})", c)  # noqa: E731
    cell = lambda c: (Markup(f"{score(c).group(1)}&rlm;-&rlm;{score(c).group(2)}") if score(c)  # noqa: E731
                      else _inline_links(c))
    for r in body:
        tds = "".join(f'<td{" class=num" if num(c) else ""}>{cell(c)}</td>' for c in r)
        trs.append(f"<tr>{tds}</tr>")
    return Markup(f'<div class="table-wrap" tabindex="0"><table><thead><tr>{th}</tr></thead>'
                  f'<tbody>{"".join(trs)}</tbody></table></div>')


def _domain(url: str) -> str:
    """https://sports.yahoo.com/x/y → sports.yahoo.com  (shown under a source name instead of the long address)"""
    from urllib.parse import urlparse
    host = urlparse(str(url or "")).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _inline_links(text: str) -> Markup:
    """Escape a paragraph, then turn **bold** into bold and [label](https://…) into an outbound link."""
    import re
    from markupsafe import escape as esc
    out = str(esc(text))
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    return Markup(re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
                         lambda m: f'<a href="{m.group(2)}" rel="nofollow noopener" target="_blank">{m.group(1)}</a>', out))


def load_links(path: str) -> dict:
    """config/links.yaml → groups of competitions, each with (label, url) pairs. Missing file = no page content."""
    import yaml
    from urllib.parse import urlparse
    if not os.path.exists(path):
        return {"groups": [], "home": []}
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    groups, home = [], []
    for g in data.get("groups") or []:
        items = []
        for it in g.get("items") or []:
            parsed = []
            for raw in it.get("links") or []:
                label, _, url = str(raw).partition("|")
                label, url = label.strip(), url.strip()
                if label and url.startswith("https://"):
                    parsed.append((label, url))
            if not parsed:
                continue
            item = {"name": it["name"], "parsed": parsed,
                    "domain": urlparse(parsed[0][1]).netloc.replace("www.", "")}
            items.append(item)
            if it.get("home"):
                home.append(item)
        if items:
            groups.append({"title": g.get("title", ""), "comps": items})
    return {"groups": groups, "home": home}


class Builder:
    def __init__(self, site: dict, cats_cfg: dict, out_dir: str):
        self.site, self.cats = dict(site), cats_cfg["categories"]
        email = str(self.site.get("contact_email") or "")
        self.site["email"] = email if "@" in email and "example." not in email else ""
        li = str(self.site.get("linkedin_url") or "")
        self.site["linkedin"] = li if li.startswith("https://") and "linkedin.com/" in li else ""
        ig = str(self.site.get("instagram_url") or "")
        self.site["instagram"] = ig if ig.startswith("https://www.instagram.com/") else ""
        form = str(self.site.get("contribute_form_url") or "").strip()
        ok_form = form.startswith("https://") and any(h in form for h in ("docs.google.com/forms", "forms.gle/"))
        self.site["contribute"] = form if ok_form else ""
        cform = str(self.site.get("contact_form_url") or self.site.get("corrections_form_url") or "").strip()
        self.site["corrections_form"] = cform if cform.startswith("https://") and any(
            h in cform for h in ("docs.google.com/forms", "forms.gle/")) else ""
        self.out = out_dir
        self.tz = ZoneInfo(site["timezone"])
        self.months = MONTHS.get(site.get("month_names", "gulf"), MONTHS["gulf"])
        self.env = Environment(loader=FileSystemLoader(os.path.join(ROOT, "templates")),
                               autoescape=select_autoescape(["html", "xml"]), trim_blocks=True, lstrip_blocks=True)
        self.env.filters["day"] = self.day_label
        self.env.globals["day_names"], self.env.globals["month_names"] = DAYS, self.months   # for the live clock below
        with open(os.path.join(ROOT, "site_assets", "style.css"), "rb") as f:   # changes with every style update,
            self.env.globals["css_v"] = hashlib.sha1(f.read()).hexdigest()[:10]  # so browsers never keep an old copy
        self.env.filters["time"] = lambda iso: self.local(iso).strftime("%H:%M")
        self.env.filters["ago"] = self.ago
        self.env.filters["sources"] = sources_label
        self.env.filters["news"] = news_label
        self.env.filters["covered"] = covered_label
        # JSON for <script> blocks: marked safe so quotes aren't HTML-escaped; "</" broken up so it can't close the tag
        self.env.filters["links"] = _inline_links
        self.env.filters["domain"] = _domain
        self.env.filters["table"] = _table
        self.env.filters["chart"] = bar_chart
        self.env.filters["tojson_ar"] = lambda o: Markup(json.dumps(o, ensure_ascii=False).replace("</", "<\\/"))
        self.now = datetime.now(timezone.utc)
        self.links = load_links(os.path.join(ROOT, "config", "links.yaml"))
        self.nav = DISPLAY_ORDER + ["opinion"]

    # ── helpers ────────────────────────────────────────────────────────
    def local(self, iso):
        return datetime.fromisoformat(iso).astimezone(self.tz)

    def _thumb(self, a):
        """A 16:9 card picture (640px) from the piece's cover, or "" when it has none."""
        if not a.get("cover"):
            return ""
        try:
            from PIL import Image
            rel = f"img/th-{a['id']}.jpg"
            with Image.open(os.path.join(self.out, a["cover"])) as im:
                im = im.convert("RGB")
                w, h = im.size
                tw, th = (w, round(w * 9 / 16)) if w / h < 16 / 9 else (round(h * 16 / 9), h)
                x, y = (w - tw) // 2, max(0, (h - th) // 3)
                im = im.crop((x, y, x + tw, y + th)).resize((640, 360), Image.LANCZOS)
                im.save(os.path.join(self.out, rel), "JPEG", quality=74, optimize=True, progressive=True)
            return rel
        except Exception:
            return ""

    def day_label(self, iso_or_dt):
        d = self.local(iso_or_dt) if isinstance(iso_or_dt, str) else iso_or_dt.astimezone(self.tz)
        return f"{DAYS[d.weekday()]} {d.day} {self.months[d.month - 1]} {d.year}"

    def ago(self, iso):
        mins = int((self.now - datetime.fromisoformat(iso)).total_seconds() // 60)
        if mins < 60:
            return "قبل دقائق" if mins < 10 else f"قبل {mins} دقيقة"
        if mins < 24 * 60:
            h = mins // 60
            return "قبل ساعة" if h == 1 else ("قبل ساعتين" if h == 2 else f"قبل {h} ساعات" if h <= 10 else f"قبل {h} ساعة")
        return self.day_label(iso)

    def _write_articles_index(self, articles):
        """public/articles-index.json: one light record per own post (no body), newest first."""
        from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

        def clean(link):
            if not link or not link.startswith("http"):
                return ""
            p = urlsplit(link)
            q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not k.lower().startswith("utm_")]
            return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), p.fragment))

        base = str(self.site.get("site_url") or "").rstrip("/")
        recs = []
        for a in articles:
            if not a.get("own"):
                continue
            tags = [t["name"] if isinstance(t, dict) else str(t) for t in a.get("tags") or []]
            kw = []
            for k in tags + [a.get("label") or "", self.cats.get(a["category"], {}).get("name_ar", ""), a.get("story_id") or ""]:
                if k and k not in kw:
                    kw.append(k)
            recs.append({
                "id": a["id"],
                "title": a["title"],
                "published": a["published_at"],
                "updated": a.get("updated_at") or None,
                "url": f"{base}/article/{a['id']}.html",
                "category": a["category"],
                "label": a.get("label") or "",
                "story_id": a.get("story_id") or "",
                "follows": a.get("follows") or "",
                "file": a.get("file") or "",
                "keywords": kw,
                "sources": [{"name": s.get("publisher", ""), "url": clean(s.get("link") or "")}
                            for s in a.get("sources") or [] if s.get("publisher") or s.get("link")],
            })
        out = {"site": self.site.get("site_name", ""), "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "count": len(recs), "articles": recs}
        with open(os.path.join(self.out, "articles-index.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, separators=(",", ":"))

    def _render(self, tpl, path, depth, **ctx):
        full = os.path.join(self.out, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        root = "../" * depth
        if path == "404.html":      # GitHub shows this page at any address, so its links must be absolute
            root = str(self.site.get("site_url") or "").rstrip("/") + "/"
        html = self.env.get_template(tpl).render(site=self.site, links=self.links, cats=self.cats, nav=self.nav,
                                                 has_reads=getattr(self, "has_reads", False),
                                                 has_events=getattr(self, "has_events", False),
                                                 events_updated=getattr(self, "events_updated", ""),
                                                 root=root, path=path, now=self.now, **ctx)
        with open(full, "w", encoding="utf-8") as f:
            f.write(html)

    def _images(self, articles):
        try:
            self._make_images(articles)
        except Exception as ex:  # images are a nice-to-have; never block publishing
            print(f"  ⚠ تعذر توليد الصور ({type(ex).__name__}: {ex}). يُنشر الموقع دون صور مشاركة.")
            for a in articles:
                a.setdefault("image", f"img/default-{a['category']}.jpg")

    def _make_images(self, articles):
        img_dir = os.path.join(self.out, "img")
        make_brand_card(os.path.join(img_dir, "og-default.jpg"), self.site["site_name"],
                        self.site["tagline"], self.site.get("tagline_en", ""))
        for cat, c in self.cats.items():
            path = os.path.join(img_dir, f"default-{cat}.jpg")
            if not os.path.exists(path):
                make_card(path, self.site["tagline"], cat, c["name_ar"], self.site["site_name"], "", 0)
        cutoff = self.now - timedelta(days=CARD_DAYS)
        for a in articles:
            for fg in a.get("figures") or []:            # pictures inside the text: light copies, loaded on scroll
                if not fg.get("src"):                     # a Getty embed: nothing to copy
                    continue
                try:
                    import hashlib
                    from PIL import Image
                    with open(fg["src"], "rb") as f:
                        tag = hashlib.sha1(f.read()).hexdigest()[:10]
                    rel = f"img/fig-{tag}.jpg"
                    with Image.open(fg["src"]) as im:
                        im = im.convert("RGB")
                        if im.width > 1100:
                            im = im.resize((1100, round(im.height * 1100 / im.width)), Image.LANCZOS)
                        os.makedirs(img_dir, exist_ok=True)
                        im.save(os.path.join(self.out, rel), "JPEG", quality=76, optimize=True, progressive=True)
                        fg["url"], fg["w"], fg["h"] = rel, im.width, im.height
                except Exception as ex:
                    print(f"  ⚠ صورة داخل المقال {a.get('file')}: {type(ex).__name__}")
            if a.get("cover_src"):                       # hand-written post with its own image
                ext = os.path.splitext(a["cover_src"])[1].lower()
                rel = f"img/{a['id']}{ext}"
                os.makedirs(img_dir, exist_ok=True)
                crop = a.get("crop") or []
                if len(crop) == 4 and any(crop):            # trimmed copy (e.g. a watermark removed)
                    from PIL import Image
                    rel = f"img/{a['id']}.jpg"
                    with Image.open(a["cover_src"]) as im:
                        im = im.convert("RGB")
                        w, h = im.size
                        t, r, b, l = crop
                        im = im.crop((round(w * l / 100), round(h * t / 100), round(w * (1 - r / 100)), round(h * (1 - b / 100))))
                        im.save(os.path.join(self.out, rel), "JPEG", quality=82, optimize=True, progressive=True)
                    if a.get("credit"):
                        a["credit"] = dict(a["credit"], cropped=True)
                else:                                       # a light copy: at most 1200px, JPEG 75 (≈35% smaller)
                    rel = f"img/{a['id']}.jpg"
                    try:
                        from PIL import Image
                        with Image.open(a["cover_src"]) as im:
                            im = im.convert("RGB")
                            if im.width > COVER_W:
                                im = im.resize((COVER_W, round(im.height * COVER_W / im.width)), Image.LANCZOS)
                            im.save(os.path.join(self.out, rel), "JPEG", quality=COVER_Q, optimize=True, progressive=True)
                    except Exception:
                        rel = f"img/{a['id']}{ext}"
                        shutil.copyfile(a["cover_src"], os.path.join(self.out, rel))
                a["image"] = a["cover"] = rel
                try:
                    from PIL import Image
                    with Image.open(os.path.join(self.out, rel)) as im:
                        a["cover_w"], a["cover_h"] = im.size
                except Exception:
                    pass
            elif datetime.fromisoformat(a["published_at"]) >= cutoff:
                rel = f"img/{a['id']}.jpg"
                if not os.path.exists(os.path.join(self.out, rel)):
                    make_card(os.path.join(self.out, rel), a["title"], a["category"],
                              self.cats[a["category"]]["name_ar"], self.site["site_name"],
                              self.day_label(a["published_at"]), a["n_sources"])
                a["image"] = rel
            else:
                a["image"] = f"img/default-{a['category']}.jpg"
            # version the share image by its content: LinkedIn caches an image by URL and ignores a changed file
            # behind the same URL, so a new picture must get a new URL (owner, 27 Nov 2026)
            try:
                import hashlib as _h
                with open(os.path.join(self.out, a["image"]), "rb") as fh:
                    a["image_v"] = _h.sha1(fh.read()).hexdigest()[:8]
            except OSError:
                a["image_v"] = ""

    # ── build ──────────────────────────────────────────────────────────
    def _file_date(self, path):
        """The 'updated:' date written in the file, or else its last commit date (GitHub resets file times)."""
        import subprocess
        try:
            import yaml
            with open(path, encoding="utf-8") as f:
                upd = (yaml.safe_load(f) or {}).get("updated")
            if upd:
                return self.day_label(datetime.fromisoformat(str(upd)).replace(tzinfo=self.tz).isoformat()).split(" ", 1)[1]
        except Exception:
            pass
        try:
            iso = subprocess.run(["git", "log", "-1", "--format=%cI", "--", path], cwd=ROOT,
                                 capture_output=True, text=True, timeout=10).stdout.strip()
            if iso:
                return self.day_label(iso).split(" ", 1)[1]          # "4 نوفمبر 2026" (no weekday)
        except Exception:
            pass
        try:
            return self.day_label(datetime.fromtimestamp(os.path.getmtime(path), self.tz).isoformat()).split(" ", 1)[1]
        except Exception:
            return ""

    def _hero(self, hero, prefix="hero"):
        """Banner photos, made light: cropped to the banner's shape and saved in two sizes (phone ~760px,
        desktop ~1400px). The file name carries a fingerprint of the photo, so a browser never shows an
        old picture after a photo is changed."""
        import hashlib
        out = []
        os.makedirs(os.path.join(self.out, "img"), exist_ok=True)
        for i, h in enumerate(hero or []):
            try:
                from PIL import Image
                with open(h["src"], "rb") as f:
                    tag = hashlib.sha1(f.read()).hexdigest()[:8]
                with Image.open(h["src"]) as im:
                    im = im.convert("RGB")
                    ratio = 2.4                                    # wide banner shape
                    w, ht = im.size
                    if w / ht < ratio:                              # too tall: keep the upper-middle band
                        nh = round(w / ratio)
                        top = max(0, min(ht - nh, round((ht - nh) * 0.4)))
                        im = im.crop((0, top, w, top + nh))
                    files = {}
                    for size in (1400, 760):
                        rel = f"img/{prefix}-{tag}-{size}.jpg"
                        small = im if im.width <= size else im.resize((size, round(im.height * size / im.width)), Image.LANCZOS)
                        small.save(os.path.join(self.out, rel), "JPEG", quality=72, optimize=True, progressive=True)
                        files[size] = (rel, small.size)
                big, big_size = files[1400]
                out.append({"src": big, "w": big_size[0], "h": big_size[1], "src_small": files[760][0],
                            "credit": h["credit"], "alt": h["alt"]})
            except Exception as ex:
                print(f"  ⚠ صورة الترويسة {prefix} {i + 1}: {type(ex).__name__}")
        return out

    def _lead_hero(self, lead):
        """The lead story's own photo, cut to the banner's shape; None if it has no photo of its own."""
        if not lead or not lead.get("cover"):
            return None
        w, h = lead.get("cover_w") or 0, lead.get("cover_h") or 0
        if not h or w / h < 1.45:           # a portrait or square photo would turn into a giant close-up (3:2 photos pass)
            return None
        if lead.get("_lead_hero") is None:
            credit = dict(lead.get("credit") or {"artist": "", "page": "", "license": "", "license_url": ""})
            imgs = self._hero([{"src": os.path.join(self.out, lead["cover"]), "credit": credit,
                                "alt": lead.get("cover_alt") or ""}], prefix=f"lead-{lead['id']}")
            lead["_lead_hero"] = imgs[0] if imgs else False
        return lead["_lead_hero"] or None

    def build(self, articles: list, pending_count: int = 0, banner: str = "", hero=None, events=None, section_heroes=None):
        os.makedirs(self.out, exist_ok=True)
        for a in articles:                       # older pieces say so, so they are not mistaken for today's news
            if not a.get("label") and (self.now - datetime.fromisoformat(a["published_at"])).days > ARCHIVE_DAYS:
                a["label"] = "أرشيف"
        self.tag_pages = _tags.assign(articles, _tags.load_tags(os.path.join(ROOT, "config", "tags.yaml")))
        self.tag_names = {t["slug"]: t["name"] for a in articles for t in a["tags"]}
        for a in articles:                       # merged sections: old category keys show under the kept one
            if "orgs" in MERGED and a["category"] == "orgs" and a.get("sub") in ORGS_ELSEWHERE:
                a["category"] = "other_sports"
            else:
                a["category"] = MERGED.get(a["category"], a["category"])
        shutil.copytree(os.path.join(ROOT, "site_assets"), os.path.join(self.out, "assets"), dirs_exist_ok=True)
        if os.path.isdir(os.path.join(ROOT, "site_root")):      # files that must sit at the site root (e.g. Google verification)
            shutil.copytree(os.path.join(ROOT, "site_root"), self.out, dirs_exist_ok=True)
        self._images(articles)
        common = {"banner": banner}
        present = {a["category"] for a in articles}
        self.nav = [c for c in DISPLAY_ORDER + ["opinion"] if c in present]   # empty sections stay hidden until their first story
        self.has_reads = any(a.get("roundup") for a in articles)
        coming = upcoming(events or [], self.now.astimezone(self.tz).date(), self.months)
        self.events_updated = self._file_date(os.path.join(ROOT, "content", "events.yaml")) if coming else ""
        self.has_events = bool(coming)
        by_file = {a["file"]: a for a in articles if a.get("file")}
        for a in articles:
            a["linked"] = []
        for a in articles:                      # "related:" links an article and a news story both ways
            for f in a.get("related_files", []):
                b = by_file.get(f) or by_file.get(f + ".md")
                if not b or b is a:
                    print(f"  ⚠ {a.get('file')}: الملف المرتبط «{f}» غير موجود")
                    continue
                if b not in a["linked"]:
                    a["linked"].append(b)
                if a not in b["linked"]:
                    b["linked"].append(a)

        news = [a for a in articles if a["category"] != "opinion"]
        # the lead spot and "most covered" are for the day's news, not features (culture, studies)
        headline = [a for a in news if a["category"] not in FEATURE_CATS and not a.get("file_pin")]
        recent = [a for a in headline if self.now - datetime.fromisoformat(a["published_at"]) < timedelta(hours=30)]
        pool = recent or headline[:30]
        # the lead is always the newest story; the runners are the rest ranked by coverage
        lead = max(pool, key=lambda a: a["published_at"]) if pool else None
        pinned = [a for a in articles if a.get("lead_pin") and not a.get("file_pin")
                  and self.now - datetime.fromisoformat(a["published_at"]) < timedelta(hours=a["lead_pin"])]
        if pinned:                        # an editor's choice (lead: true / lead: N) beats "newest", for N hours
            lead = max(pinned, key=lambda a: a["published_at"])
            pool = [lead] + [a for a in pool if a is not lead]
        ranked = ([lead] if lead else []) + sorted([a for a in pool if a is not lead], key=lambda a: -a["score"])
        runners = ranked[1:5]
        used = {a["id"] for a in ranked[:5]}
        own = [a for a in articles if a.get("own") and a["category"] == "opinion"]
        if lead is None and own:          # no news yet: our own newest article takes the lead spot
            lead = own[0]
            used.add(lead["id"])
        # «ملفات لاماسو»: our own longer pieces (culture, awareness, labelled reports) get one band
        # with pictures; they then leave the plain section lists below, so nothing shows twice
        pinned_files = [a for a in news if a["id"] not in used and a.get("file_pin")]   # in_files: true first
        files = (pinned_files + [a for a in news if a["id"] not in used and a.get("own") and not a.get("file_pin")
                 and (a["category"] in FEATURE_CATS or a.get("label") in FILE_LABELS)])[:4]
        for a in files:
            a["thumb"] = self._thumb(a)
            used.add(a["id"])
        sections = []
        for cat in DISPLAY_ORDER:
            items = [a for a in news if a["category"] == cat and a["id"] not in used][:3]
            if items:
                sections.append((cat, items))
        today_key = self.now.astimezone(self.tz).date()
        today = [a for a in news if self.local(a["published_at"]).date() == today_key]
        self._social(ranked[:5], articles, common)
        self._render("index.html", "index.html", 0, lead=lead, runners=runners, sections=sections,
                     opinions=[a for a in self._opinion_band(articles) if a["id"] not in used], files=files,
                     today_count=len(today), today_sources=sum(a["n_sources"] for a in today),
                     last_update=max((a["published_at"] for a in news + ([lead] if lead else [])), default=""),
                     edition_day=self.day_label(self.now), coming=coming[:6], **common,
                     live=load_live(os.path.join(ROOT, "content", "live.yaml"), self.now.astimezone(ZoneInfo("Asia/Riyadh")).date(), self.now),
                     # the lead story's own photo fills the banner; the rotating photos are the fallback
                     lead_hero=None if (lead or {}).get("getty") else self._lead_hero(lead),
                     hero=[] if ((lead or {}).get("getty") or self._lead_hero(lead)) else self._hero(hero))

        for a in articles:
            same = [b for b in articles if b["category"] == a["category"] and b["id"] != a["id"]][:4]
            others = [b for b in articles if b["category"] != a["category"] and b["id"] != a["id"]]
            related = (same + others)[:4]
            related_title = "من القسم نفسه" if related and len(same) == len(related) else "اقرأ أيضاً"
            self._render("article.html", f"article/{a['id']}.html", 1, a=a, related=related, related_title=related_title, **common)

        for cat in DISPLAY_ORDER + ["opinion"]:
            items = [a for a in articles if a["category"] == cat][:80]
            sh = (section_heroes or {}).get(cat)
            imgs = self._hero(sh["images"], prefix=f"hero-{cat}") if sh else []
            self._render("list.html", f"category/{cat}.html", 1, title=self.cats[cat]["name_ar"],
                         items=items, cat=cat, section_hero={"images": imgs, "sub": sh.get("sub", ""), "variant": sh.get("text", "")} if imgs else None,
                         **common)
        for slug, items in self.tag_pages.items():
            self._render("list.html", f"tag/{slug}.html", 1, title=self.tag_names[slug], items=items[:80], cat=None,
                         sub=f"كل ما نشرته لاماسو عن {self.tag_names[slug]}، الأحدث أولاً", **common)
        for old, new in MERGED.items():          # old section links keep working
            os.makedirs(os.path.join(self.out, "category"), exist_ok=True)
            with open(os.path.join(self.out, "category", f"{old}.html"), "w", encoding="utf-8") as f:
                f.write(f'<!doctype html><meta charset="utf-8"><title>{self.cats[new]["name_ar"]}</title>'
                        f'<link rel="canonical" href="{new}.html"><meta http-equiv="refresh" content="0; url={new}.html">'
                        f'<a href="{new}.html">{self.cats[new]["name_ar"]}</a>')

        by_day = {}
        for a in articles:
            by_day.setdefault(self.local(a["published_at"]).strftime("%Y-%m-%d"), []).append(a)
        for day, items in by_day.items():
            items.sort(key=lambda a: -a["score"])
            self._render("list.html", f"day/{day}.html", 1, title=self.day_label(items[0]['published_at']),
                         items=items, cat=None, **common)
        self._render("archive.html", "archive.html", 0, days=[(d, self.day_label(v[0]["published_at"]), len(v))
                                                               for d, v in sorted(by_day.items(), reverse=True)], **common)
        self._render("about.html", "about.html", 0, **common)
        self._render("contact.html", "contact.html", 0, **common)
        self._render("liability.html", "liability.html", 0, **common)
        opportunities = _opps.load(os.path.join(ROOT, "content", "opportunities.yaml"), self.now.astimezone(self.tz).date())
        self._render("opportunities.html", "opportunities.html", 0, opps=opportunities, **common)
        charter = os.path.join(ROOT, "docs", "charter.md")
        if os.path.exists(charter):
            from .posts import _blocks
            text = open(charter, encoding="utf-8").read()
            title = text.splitlines()[0].lstrip("# ").strip()
            body = _blocks(text.split("\n", 1)[1])
            self._render("charter.html", "charter.html", 0, charter_title=title, charter_body=body, **common)
        contributions = [a for a in articles if a.get("contributor")]
        if self.site["contribute"]:          # the page goes live once the Google Form link is set
            self._render("contribute.html", "contribute.html", 0, contributions=contributions, **common)
        self._render("schedules.html", "schedules.html", 0, standings=load_standings(os.path.join(ROOT, "content", "standings.yaml")), **common)

        # latest news: chronological, grouped by day (most recent 120 items)
        latest, groups = articles[:120], []
        for a in latest:
            label = self.day_label(a["published_at"])
            if not groups or groups[-1][0] != label:
                groups.append((label, []))
            groups[-1][1].append(a)
        self._render("latest.html", "latest.html", 0, days=groups, more=len(articles) > len(latest), **common)

        # site search: a small JSON index read by search.html in the browser (no external service)
        idx = []
        for a in articles:
            body = " ".join(p.lstrip("#- ").replace("\n- ", " ").replace("|", " ") for p in a.get("body", []) if not p.startswith("!fig:"))
            body += " " + " ".join(fg.get("caption", "") for fg in a.get("figures") or [])
            idx.append({"t": a["title"], "e": a.get("excerpt", ""), "u": f"article/{a['id']}.html", "c": a["category"],
                        "d": a["published_at"], "dl": self.day_label(a["published_at"]), "b": body,
                        "k": " ".join([self.cats[a["category"]]["name_ar"], SEARCH_ALIASES.get(a["category"], ""), a.get("label") or ""]),
                        "s": " ".join(filter(None, [a.get("author") or ""]
                                             + [x.get("publisher", "") for x in a.get("sources", [])]
                                             + [_domain(x.get("link")) for x in a.get("sources", [])]))})
        with open(os.path.join(self.out, "search-index.json"), "w", encoding="utf-8") as f:
            json.dump(idx, f, ensure_ascii=False, separators=(",", ":"))
        # archive matching (owner, 12 Dec 2026): a light public index of every own post, so monitoring
        # rounds can tell a new story from a development, an internal update or a duplicate.
        self._write_articles_index(articles)
        self._render("search.html", "search.html", 0, cat_names={k: v["name_ar"] for k, v in self.cats.items()}, **common)
        if coming:
            months = []
            for e in coming:
                if not months or months[-1][0] != e["month"]:
                    months.append((e["month"], []))
                months[-1][1].append(e)
            self._render("events.html", "events.html", 0, months=months, coming=coming, **common)
        with open(os.path.join(self.out, "reads.html"), "w", encoding="utf-8") as f:   # «أبرز ما كُتب» merged into opinion
            f.write('<!doctype html><meta charset="utf-8"><title>رأي وقراءات</title>'
                    '<link rel="canonical" href="category/opinion.html"><meta http-equiv="refresh" content="0; url=category/opinion.html">'
                    '<a href="category/opinion.html">رأي وقراءات</a>')
        self._render("404.html", "404.html", 0, latest=[a for a in articles if a["category"] != "opinion"][:5], **common)
        self._feeds(articles)
        return {"articles": len(articles), "days": len(by_day), "out": self.out}

    # ── Instagram: cards, captions and the «أخبار اليوم» link-in-bio page ──────────
    SOCIAL_HOURS = 36
    SOCIAL_MAX = 8

    def _social_caption(self, a):
        cat_tag = {"top5": "#كرة_القدم", "nba": "#كرة_السلة", "para": "#الرياضة_البارالمبية"}.get(a["category"])
        tags = (["#لاماسو"] + ["#" + t["name"].replace(" ", "_") for t in a.get("tags") or []]
                + ([cat_tag] if cat_tag else []) + ["#رياضة"])
        lines = [a["title"]]
        if a.get("label") and a["label"] not in a["title"]:
            lines[0] = f"[{a['label']}] " + lines[0]
        if a.get("excerpt"):
            lines += ["", a["excerpt"]]
        lines += ["", "التفاصيل والمصادر في لاماسو، الرابط في الملف الشخصي.", "", " ".join(dict.fromkeys(tags))]
        return "\n".join(lines)

    def _social(self, top, articles, common):
        """Cards (1080×1350) for the home page's top stories of the last 36 hours, plus any post marked
        «social: true»; «social: false» keeps a post out. Text only: no agency or Getty photos leave the site."""
        fresh = lambda a: self.now - datetime.fromisoformat(a["published_at"]) < timedelta(hours=self.SOCIAL_HOURS)  # noqa: E731
        picked = [a for a in top if a and fresh(a) and a.get("social") is not False and a["category"] != "opinion"]
        picked += [a for a in articles if a.get("social") is True and fresh(a) and a not in picked]
        picked = picked[:self.SOCIAL_MAX]
        items = []
        for n, a in enumerate(picked, 1):
            rel = f"social/{a['id']}.jpg"
            try:
                make_social_card(os.path.join(self.out, rel), a["title"], a.get("excerpt", ""), a["category"],
                                 self.cats[a["category"]]["name_ar"], self.site["site_name"],
                                 self.day_label(a["published_at"]), a.get("label") if a.get("label") != "أرشيف" else "")
            except Exception as ex:                  # a card is a convenience; never block publishing
                print(f"  ⚠ بطاقة إنستغرام {a.get('file') or a['id']}: {type(ex).__name__}: {ex}")
                continue
            day = self.local(a["published_at"]).strftime("%Y%m%d")
            items.append({"a": a, "img": rel, "name": f"lamassu-{day}-{n}.jpg", "caption": self._social_caption(a)})
        self._render("today.html", "today.html", 0, items=items, **common)
        self._render("social.html", "social.html", 0, items=items, **common)

    @staticmethod
    def _opinion_band(articles):
        """Home-page opinion band: the newest piece by our own writers first, then the latest others."""
        ops = [a for a in articles if a["category"] == "opinion"]          # already newest-first
        own = [a for a in ops if a.get("own")][:1]
        return (own + [a for a in ops if a not in own])[:3]

    def _feeds(self, articles):
        base = self.site["site_url"].rstrip("/")
        items = []
        for a in articles[:50]:
            link = f"{base}/article/{a['id']}.html"
            items.append(f"<item><title>{escape(a['title'])}</title><link>{link}</link><guid>{link}</guid>"
                         f"<pubDate>{format_datetime(datetime.fromisoformat(a['published_at']))}</pubDate>"
                         f"<category>{escape(self.cats[a['category']]['name_ar'])}</category>"
                         f"<description>{escape(a['excerpt'])}</description></item>")
        rss = (f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
               f"<title>{escape(self.site['site_name'])}</title><link>{base}/</link>"
               f"<description>{escape(self.site['tagline'])}</description><language>ar</language>"
               + "".join(items) + "</channel></rss>")
        newest = articles[0]["published_at"][:10] if articles else self.now.date().isoformat()
        reads = [a for a in articles if a.get("roundup")]
        urls = [(f"{base}/", newest), (f"{base}/today.html", newest), (f"{base}/latest.html", newest)] + ([(f"{base}/contribute.html", None)] if self.site.get("contribute") else []) + ([(f"{base}/events.html", None)] if getattr(self, "has_events", False) else []) + [ (f"{base}/schedules.html", newest), (f"{base}/archive.html", newest),
                (f"{base}/about.html", None), (f"{base}/contact.html", None), (f"{base}/charter.html", None), (f"{base}/liability.html", None), (f"{base}/opportunities.html", None)]
        for c in DISPLAY_ORDER + ["opinion"]:                      # only sections that have content
            items = [a for a in articles if a["category"] == c]
            if items:
                urls.append((f"{base}/category/{c}.html", items[0]["published_at"][:10]))
        urls += [(f"{base}/tag/{slug}.html", items[0]["published_at"][:10]) for slug, items in getattr(self, "tag_pages", {}).items()]
        urls += [(f"{base}/article/{a['id']}.html", a["published_at"][:10]) for a in articles]
        sitemap = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                   + "".join(f"<url><loc>{u}</loc>{f'<lastmod>{d}</lastmod>' if d else ''}</url>\n" for u, d in urls)
                   + "</urlset>\n")
        # Google News sitemap: only stories from the last 48 hours (Google ignores older entries), max 1000.
        cutoff = self.now - timedelta(hours=48)
        fresh = [a for a in articles if datetime.fromisoformat(a["published_at"]) >= cutoff][:1000]
        news = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">\n'
                + "".join(f"<url><loc>{base}/article/{a['id']}.html</loc><news:news><news:publication>"
                          f"<news:name>{escape(self.site['site_name'])}</news:name><news:language>ar</news:language>"
                          f"</news:publication><news:publication_date>{a['published_at']}</news:publication_date>"
                          f"<news:title>{escape(a['title'])}</news:title></news:news></url>\n" for a in fresh)
                + "</urlset>\n")
        for name, body in [("feed.xml", rss), ("sitemap.xml", sitemap), ("news-sitemap.xml", news),
                           ("robots.txt", f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\nSitemap: {base}/news-sitemap.xml\n"),
                           (".nojekyll", "")]:
            with open(os.path.join(self.out, name), "w", encoding="utf-8") as f:
                f.write(body)
