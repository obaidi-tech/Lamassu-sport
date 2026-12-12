"""Checks public/articles-index.json (the public archive index) after a build.

    python3 run.py --build-only && python3 tests/test_articles_index.py [public]

Errors (exit 1): broken JSON or structure, count mismatch, duplicate ids, bad dates or order,
follows pointing to a missing post, circular follows, follows across different stories,
bad article links, malformed source links or utm tracking left in them.
Notes (no failure): sources named without a link (owner rule: allowed when not public).
"""
import json
import os
import re
import sys
from datetime import datetime
from urllib.parse import urlsplit

OWN_DESK = ("نص من فريق تحرير لاماسو", "عنوان من فريق تحرير لاماسو", "متابعة لاماسو", "لاماسو")
FIELDS = {"id": str, "title": str, "published": str, "url": str, "category": str, "label": str,
          "story_id": str, "follows": str, "file": str, "keywords": list, "sources": list}


def check(public: str):
    errs, notes = [], []
    path = os.path.join(public, "articles-index.json")
    try:
        data = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"تعذرت قراءة {path}: {e}"], notes
    if not isinstance(data, dict) or not isinstance(data.get("articles"), list):
        return ["البنية: يجب أن يكون الملف كائناً فيه قائمة articles"], notes
    arts = data["articles"]
    if data.get("count") != len(arts):
        errs.append(f"العدد المعلن {data.get('count')} يخالف عدد المواد {len(arts)}")

    seen_id, seen_file, by_file = set(), set(), {}
    for i, a in enumerate(arts):
        where = f"#{i} {a.get('file') or a.get('id') or '?'}"
        for k, t in FIELDS.items():
            if not isinstance(a.get(k), t):
                errs.append(f"{where}: الحقل {k} مفقود أو من نوع خاطئ")
        if not isinstance(a.get("updated"), (str, type(None))):
            errs.append(f"{where}: الحقل updated من نوع خاطئ")
        if a.get("id") in seen_id:
            errs.append(f"{where}: معرّف مكرر {a.get('id')}")
        if a.get("file") in seen_file:
            errs.append(f"{where}: ملف مكرر {a.get('file')}")
        seen_id.add(a.get("id"))
        seen_file.add(a.get("file"))
        by_file[a.get("file")] = a
        if not str(a.get("title") or "").strip():
            errs.append(f"{where}: عنوان فارغ")

    # dates: ISO with a time zone, newest first, update not before publication
    prev = None
    for a in arts:
        where = a.get("file") or a.get("id")
        try:
            pub = datetime.fromisoformat(str(a.get("published")))
            if pub.tzinfo is None:
                raise ValueError("بلا منطقة زمنية")
        except ValueError as e:
            errs.append(f"{where}: تاريخ نشر غير صالح «{a.get('published')}» ({e})")
            continue
        if prev and pub > prev:
            errs.append(f"{where}: خارج الترتيب الزمني (الأحدث أولاً)")
        prev = pub
        if a.get("updated"):
            try:
                upd = datetime.fromisoformat(a["updated"])
                if upd.tzinfo and upd < pub:
                    errs.append(f"{where}: تاريخ التحديث قبل تاريخ النشر")
            except ValueError:
                errs.append(f"{where}: تاريخ تحديث غير صالح «{a['updated']}»")

    # follows: target exists, same story, earlier, no cycles
    for a in arts:
        f = a.get("follows")
        if not f:
            continue
        if f == a.get("file"):
            errs.append(f"{a['file']}: يتبع نفسه")
        elif f not in by_file:
            errs.append(f"{a['file']}: يتبع مادة غير موجودة «{f}»")
        else:
            t = by_file[f]
            if not a.get("story_id") or t.get("story_id") != a.get("story_id"):
                errs.append(f"{a['file']}: story_id «{a.get('story_id') or '—'}» يخالف المادة المتبوعة «{t.get('story_id') or '—'}»")
    for start in by_file:
        chain, cur = [], start
        while cur and cur in by_file and cur not in chain:
            chain.append(cur)
            cur = by_file[cur].get("follows")
        if cur and cur in chain:
            loop = chain[chain.index(cur):]
            k = loop.index(min(loop))          # same cycle from each member: report it once
            loop = loop[k:] + loop[:k]
            errs.append(f"إحالة دائرية: {' ← '.join(loop + [loop[0]])}")
    errs = list(dict.fromkeys(errs))

    # links
    for a in arts:
        where = a.get("file") or a.get("id")
        u = str(a.get("url") or "")
        if not re.fullmatch(r"https://[^/\s]+/article/" + re.escape(str(a.get("id"))) + r"\.html", u):
            errs.append(f"{where}: رابط المادة غير سليم «{u}»")
        elif not os.path.exists(os.path.join(public, "article", f"{a['id']}.html")):
            errs.append(f"{where}: صفحة المادة غير موجودة في البناء")
        for s in a.get("sources") or []:
            if not isinstance(s, dict) or set(s) != {"name", "url"}:
                errs.append(f"{where}: بنية مصدر غير سليمة {s!r}")
                continue
            su = s["url"]
            if su:
                p = urlsplit(su)
                if p.scheme not in ("http", "https") or not p.netloc or " " in su:
                    errs.append(f"{where}: رابط مصدر غير سليم «{su}»")
                elif re.search(r"[?&]utm_", su):
                    errs.append(f"{where}: رابط مصدر يحمل وسم تتبع «{su}»")
            elif s["name"] and not s["name"].startswith(OWN_DESK):
                notes.append(f"{where}: «{s['name']}» بلا رابط")
    return errs, notes


if __name__ == "__main__":
    public = sys.argv[1] if len(sys.argv) > 1 else "public"
    errs, notes = check(public)
    for e in errs:
        print("FAIL ", e)
    print(f"فهرس الأرشيف: {'سليم' if not errs else f'{len(errs)} خطأ'}، "
          f"ومصادر مسماة بلا رابط: {len(notes)} (تنبيه فقط)")
    sys.exit(1 if errs else 0)
