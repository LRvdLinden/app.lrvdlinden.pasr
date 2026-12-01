#!/usr/bin/env python3
"""Maakt website/sitemap.xml uit de pagina's zelf: alleen indexeerbare pagina's met een canonical-adres.
lastmod = datum van de laatste git-commit die de pagina veranderde (geen datum van vandaag op alles); een nieuwe of nog
niet gecommitte pagina krijgt de datum van vandaag.
Gebruik: python3 tools/make_sitemap.py"""
import glob, os, re, subprocess, html
from datetime import date
from xml.sax.saxutils import escape

ROOT = os.path.join(os.path.dirname(__file__), "..", "website")
entries = []
seen = set()
for f in sorted(glob.glob(os.path.join(ROOT, "**", "index.html"), recursive=True)):
    if os.path.relpath(f, ROOT).split(os.sep)[0] == "test":   # preview-kopieën (/test/) dragen de canonical van de echte pagina
        continue
    t = open(f, encoding="utf-8").read()
    # alle robots-tags tellen: de preview zet een tweede noindex onder de originele index-tag
    if any("noindex" in r for r in re.findall(r'<meta name="robots" content="([^"]*)"', t)):
        continue
    can = re.search(r'<link rel="canonical" href="([^"]+)"', t)
    if not can or html.unescape(can.group(1)) in seen:
        continue
    seen.add(html.unescape(can.group(1)))
    rel = os.path.relpath(f, os.path.join(ROOT, ".."))
    try:
        day = subprocess.run(["git", "log", "-1", "--format=%cs", "--", rel], cwd=os.path.join(ROOT, ".."),
                             capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", rel], cwd=os.path.join(ROOT, ".."),
                               capture_output=True, text=True).stdout.strip()
        if dirty or not day:
            day = date.today().isoformat()
    except Exception:
        day = date.today().isoformat()
    og = re.search(r'<meta property="og:image" content="([^"]+)"', t)
    entries.append((html.unescape(can.group(1)), day, og.group(1) if og else None))

entries.sort(key=lambda e: (e[0] != "https://pasr.nl/", e[0]))


def write_sitemap(path, rows):
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">']
    for url, day, img in rows:
        out.append("  <url>")
        out.append(f"    <loc>{escape(url)}</loc>")
        if day:
            out.append(f"    <lastmod>{day}</lastmod>")
        if img:
            out.append(f"    <image:image><image:loc>{escape(img)}</image:loc></image:image>")
        out.append("  </url>")
    out.append("</urlset>")
    open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")


write_sitemap(os.path.join(ROOT, "sitemap.xml"), entries)
write_sitemap(os.path.join(ROOT, "zakelijk", "sitemap.xml"),
              [e for e in entries if e[0].startswith("https://pasr.nl/zakelijk/")])
print(f"sitemap.xml: {len(entries)} pagina's")