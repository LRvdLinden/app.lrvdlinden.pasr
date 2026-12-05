#!/usr/bin/env python3
"""Zet een CSV met winkels (Winkel;Webadres klantenkaart of spaarprogramma) in de catalogus via het beheer, zodat ze
meteen in de app en op pasr.nl/kaarten/ staan (zelfde weg als Pasr beheer › Winkels: store_save + store_publish).

Per winkel: het logo en de kaartkleur van de site (dezelfde stappen als tools/fetch_logos.py), de categorie uit de naam, de
officiële programmapagina als gids-link, en als de pagina een afbeelding van de kaart zelf heeft (kaartverhouding, met
kaart/pas/spaar/club in de naam) die als kaartontwerp. Niets wordt verzonnen: wat niet te vinden is, blijft leeg (de app toont
dan de beginletters op de kaartkleur). Winkels die al in de catalogus staan worden overgeslagen. Draait in Actions
(.github/workflows/winkels-importeren.yml) met de beheer-secrets; die komen nooit in de log.

python3 tools/import_stores.py <csv> [--dry-run] [--limit N]"""
import base64
import concurrent.futures as cf
import csv
import io
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import fetch_logos as FL  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

URL = "https://xcfuiszcfgkpbixqzrjb.supabase.co/functions/v1/admin"
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HEX = "#2B2F3A"
PAUSE = 0.25          # beheer laat 300 verzoeken per minuut toe
PLATFORM_HOSTS = {"culio.app"}          # platformen: het logo is dat van het platform, dus geen domein
CARD_WORDS = re.compile(r"kaart|klantenpas|pas\b|pas[-_.]|card|spaar|loyalty|stempel|club|member|vip|bonus|voordeel", re.I)

CATEGORIES = [   # (categorie, trefwoorden in de naam of het webadres), op volgorde
    ("Legitimatie en zorg", r"veteranenpas|veteraneninstituut|autipas|autisme\.nl|zorgpas|zorgverzekering"),
    ("Dieren", r"dier|animal|knaagdier|fauna|sascha|kippen|aquarium|equidr|diervoeder|diertotaal|avonturia"),
    ("Doe-het-zelf en tuin", r"bloem|bbq|tuincentrum|tuinwereld|tuin\b|bouwmarkt|bouwhof|houthandel|groencentrum|global ?garden|budgetplant|plant\b|tools|bouw|karwei|welkoop"),
    ("Sport en vrije tijd", r"sport|runx|hengel|watersport|spac|nike|decathlon"),
    ("Drogist en beauty", r"drogisterij|cosmetic|parfum|kiehl|nikkie|skins|beauty|vitamin|pure ?cosm|mysc|isabel bernard|brenda"),
    ("Eten en drinken", r"branderij|kaamps|gijs van de hoef|bakker|bakkerij|slager|keurslager|vis|kaas|patisserie|banket|koffie|ijssalon|chocol|wijn|traiteur|boerderij|landwinkel|groente|brood|desem|zuivel|vlees|spek|visgilde|ambacht|bacio|cake|brownies|bufkes|foodnerd|biowinkel|ekodis|ekmekci|c&c|c.est bon|leonidas|rousseau|espeterhoeve|oscar|kersopdetaart|jansen-noy|twents|oceanandlake|ocean and lake|hoeksch|swietarts|strik|daan bakt|bono|kokkelkoren|humpy|vleesch|uw slager|gildeslager|echte ?bakker|schaffelaartje|garenkast|kaaskoning|kruijf|de broodman|wereldwinkel|goodies"),
    ("Mode en schoenen", r"charsch|piet zoomers|fashion|mode|schoen|jeans|denim|kleding|takko|kik\b|uniqlo|ecco|c&a|scotch|courir|sneak|black labels|boutique|butik|lavie|la vie|state of art|g5|hypemode|intrend|lodewijk|okay|ofm|pandora|wigger|zwart|berden|cks|clous|blanke|uniq|upto|dirk de wit|van uffelen|van de ven|meyer|nummer zestien|sophie stone|wonder|isabel|siebel|juwelier|tom&co|pippa|nonon|winkelstraat|rinsma|piekaaboe|hip-pie|zwerfkei|merkschoenen|modekamer|modehoek|linijn|met muisjes|make my day|reshare|babazou|anne&max|carl denig|jc|jeans centre|top.s edelgebak"),
    ("Warenhuis en wonen", r"ter horst|woon|interieur|troubadour|geels|phoenix|nijhof|livello|trendhopper|casa|dille"),
    ("Elektronica", r"samsung|elektro|mediamarkt"),
    ("Tanken en reizen", r"travel|karsten"),
    ("Boeken en cadeaus", r"boek|kantoor|hobby|speelgoed|cadeau|hobbyiaan|happiness|spelregels|heijboer"),
]


def slug(text):
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:40]


def norm(text):
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower().replace("&", "en")
    return re.sub(r"[^a-z0-9]+", "", t)


def category(name, url):
    hay = f"{name} {urllib.parse.urlparse(url).netloc}".lower()
    for cat, pat in CATEGORIES:
        if re.search(pat, hay):
            return cat
    return "Overig"


def domain_of(url):
    host = urllib.parse.urlparse(url.strip()).netloc.lower().split(":")[0]
    host = re.sub(r"^www\.", "", host)
    if host in PLATFORM_HOSTS:
        return ""
    labels = host.split(".")
    if len(labels) > 2:
        # subdomein van een merk of platform (xxx.echtebakker.nl, nl.pandora.net): het hoofddomein
        labels = labels[-2:]
    return ".".join(labels)


def aliases(name):
    out = []
    low = name.lower().replace("’", "'").replace("‘", "'")
    for a in (low, unicodedata.normalize("NFKD", low).encode("ascii", "ignore").decode(), low.replace("&", "en")):
        a = a.strip()
        if a and a != name.lower() and a not in out and len(a) <= 40:
            out.append(a)
    return out[:8]


# ---- logo en kleur ----

def rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def finish_logo(img, plate, opaque, box=(256, 256)):
    """Zoals tools/build_catalog.py: afgeronde hoeken voor een dekkend plaatje, of een plaat achter het logo."""
    im = img.convert("RGBA")
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    im.thumbnail(box, Image.LANCZOS)
    if opaque:
        pass   # dekkend plaatje: rechte hoeken (logo's worden niet afgerond)
    elif plate:
        w, h = im.size
        px, py = int(h * 0.22), int(h * 0.14)
        pl = Image.new("RGBA", (w + 2 * px, h + 2 * py), (0, 0, 0, 0))
        ImageDraw.Draw(pl).rounded_rectangle([0, 0, pl.size[0] - 1, pl.size[1] - 1], int((h + 2 * py) * 0.24), fill=rgb(plate) + (255,))
        pl.alpha_composite(im, (px, py))
        im = pl
    # De app knipt logo's af met afgeronde hoeken (StoreLogoMark); een doorzichtige rand erom zorgt dat daar nooit iets van
    # het logo afvalt en dat geen logo of plaatje er afgerond uitziet.
    m = max(2, int(im.size[1] * 0.08))
    framed = Image.new("RGBA", (im.size[0] + 2 * m, im.size[1] + 2 * m), (0, 0, 0, 0))
    framed.alpha_composite(im, (m, m))
    im = framed
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode() if buf.tell() <= 280_000 else None


def chromatic(h):
    """Een echte merkkleur: duidelijk gekleurd, niet bijna wit of zwart."""
    import colorsys
    try:
        r, g, b = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    except Exception:
        return False
    _, l, sat = colorsys.rgb_to_hls(r, g, b)
    return sat >= 0.35 and 0.16 <= l <= 0.78


def logo_colour(img):
    """De overheersende merkkleur in het logo zelf (alleen als het logo echt gekleurd is)."""
    import colorsys
    im = img.convert("RGBA")
    im.thumbnail((96, 96))
    buckets, total = {}, 0
    for r, g, b, a in im.getdata():
        if a < 200:
            continue
        total += 1
        _, l, sat = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        if sat < 0.35 or not 0.16 <= l <= 0.78:
            continue
        k = (r // 24, g // 24, b // 24)
        n, sr, sg, sb = buckets.get(k, (0, 0, 0, 0))
        buckets[k] = (n + 1, sr + r, sg + g, sb + b)
    if not total or not buckets:
        return None
    n, sr, sg, sb = max(buckets.values())
    if n / total < 0.12:
        return None
    return "#%02X%02X%02X" % (sr // n, sg // n, sb // n)


HEX = re.compile(r"#([0-9a-fA-F]{6})\b|#([0-9a-fA-F]{3})\b")


def site_colour(domain):
    """Merkkleur uit de site: theme-color, manifest, anders de meest gebruikte gekleurde kleur in de stijlen
    (kleuren bij primary/brand/accent of een achtergrond tellen zwaarder)."""
    for home in (f"https://www.{domain}/", f"https://{domain}/"):
        try:
            r = FL.S.get(home, timeout=15)
        except Exception:
            continue
        if not r.ok:
            continue
        html = r.text[:900_000]
        for tag in re.findall(r"<(?:meta|link)\b[^>]*>", html, re.I):
            if re.search(r'(theme-color|msapplication-TileColor|rel\s*=\s*["\']mask-icon)', tag, re.I):
                m = re.search(r'(?:content|color)\s*=\s*["\']?\s*(#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3})\b', tag)
                if m:
                    h = m.group(1)
                    h = "#" + (h[1:] if len(h) == 7 else "".join(c * 2 for c in h[1:]))
                    if chromatic(h.upper()):
                        return h.upper()
        css = re.findall(r"<style[^>]*>(.*?)</style>", html, re.I | re.S)
        for href in re.findall(r'<link[^>]+rel\s*=\s*["\']stylesheet["\'][^>]*>', html, re.I)[:4]:
            m = re.search(r'href\s*=\s*["\']([^"\']+)', href)
            if m:
                data = fetch_bytes(urllib.parse.urljoin(r.url, m.group(1)), 600_000)
                if data:
                    css.append(data.decode("utf-8", "ignore"))
        score = {}
        for sheet in css:
            for m in HEX.finditer(sheet):
                h = m.group(1) or "".join(c * 2 for c in m.group(2))
                h = "#" + h.upper()
                if not chromatic(h):
                    continue
                ctx = sheet[max(0, m.start() - 40):m.start()].lower()
                w = 1 + (6 if re.search(r"primary|brand|accent|main|theme|--color-1|--c1|button|btn|header", ctx) else 0) + (2 if "background" in ctx else 0)
                score[h] = score.get(h, 0) + w
        if score:
            return max(score, key=score.get)
        return None
    return None


def brand(domain):
    """(logo b64 | None, kaartkleur). Kaartkleur: de achtergrond van het logo, de theme-color van de site, de kleur van het
    logo zelf, de meest gebruikte kleur in de stijlen van de site; alleen als dat allemaal niets oplevert een neutrale kaart."""
    if not domain:
        return None, DEFAULT_HEX
    try:
        img = FL.site_logo(domain) or FL.fetch(domain)
    except Exception:
        img = None
    theme = None
    try:
        theme = FL.theme_colour(domain)
    except Exception:
        pass
    clean = meta = None
    if img:
        try:
            clean, meta = FL.process(img)
        except Exception:
            clean = meta = None
    bg = (meta or {}).get("bg")
    colour = bg if bg and chromatic(bg.upper()) else None
    if not colour and theme and chromatic(theme.upper()):
        colour = theme.upper()
    if not colour and clean is not None:
        colour = logo_colour(clean)
    if not colour:
        try:
            colour = site_colour(domain)
        except Exception:
            colour = None
    if clean is None:
        return None, colour or DEFAULT_HEX
    try:
        card, bake, plate = FL.style(clean, meta, colour or DEFAULT_HEX)
        if bake:
            clean = FL.recolour(clean, card)
        return finish_logo(clean, plate, bool(meta.get("opaque"))), card.upper()
    except Exception:
        return None, colour or DEFAULT_HEX


# ---- kaartvoorbeeld ----

def fetch_bytes(url, limit=3_000_000):
    try:
        r = FL.S.get(url, timeout=15, stream=True)
        if not r.ok:
            return None
        data = r.raw.read(limit + 1, decode_content=True)
        return data if len(data) <= limit else None
    except Exception:
        return None


def cover(page_url):
    """Een afbeelding van de kaart zelf van de programmapagina: kaartverhouding, met een kaartwoord in naam of alt-tekst."""
    try:
        r = FL.S.get(page_url, timeout=15)
        if not r.ok or "html" not in r.headers.get("content-type", ""):
            return None
        html = r.text[:600_000]
    except Exception:
        return None
    cands = []
    for tag in re.findall(r"<meta\b[^>]*>", html, re.I):
        if re.search(r'(property|name)\s*=\s*["\'](og:image|twitter:image)', tag, re.I):
            m = re.search(r'content\s*=\s*["\']([^"\']+)', tag, re.I)
            if m:
                cands.append((m.group(1), ""))
    for tag in re.findall(r"<img\b[^>]*>", html, re.I):
        src = re.search(r'(?:data-src|src)\s*=\s*["\']([^"\']+)', tag, re.I)
        alt = re.search(r'alt\s*=\s*["\']([^"\']*)', tag, re.I)
        if src:
            cands.append((src.group(1), alt.group(1) if alt else ""))
    seen = set()
    best = None
    for src, alt in cands:
        if src.startswith("data:") or re.search(r"\.(svg|gif)(\?|$)", src, re.I):
            continue
        full = urllib.parse.urljoin(page_url, src.replace("&amp;", "&"))
        if full in seen or not CARD_WORDS.search(urllib.parse.unquote(full.rsplit("/", 1)[-1]) + " " + alt):
            continue
        seen.add(full)
        if len(seen) > 12:
            break
        data = fetch_bytes(full)
        if not data:
            continue
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
        except Exception:
            continue
        w, h = im.size
        if w < 320 or not 1.45 <= w / h <= 1.75:
            continue
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            if im.getchannel("A").getextrema()[0] < 200:   # doorzichtig: een logo of mockup, geen kaartfoto
                continue
        if best is None or w > best.size[0]:
            best = im.convert("RGB")
    if best is None:
        return None
    w, h = best.size
    want_h = int(w / 1.586)
    if want_h < h:
        top = (h - want_h) // 2
        best = best.crop((0, top, w, top + want_h))
    else:
        want_w = int(h * 1.586)
        left = (w - want_w) // 2
        best = best.crop((left, 0, left + want_w, h))
    if best.size[0] > 640:
        best = best.resize((640, int(640 / 1.586)), Image.LANCZOS)
    for q in (80, 70, 60):
        buf = io.BytesIO()
        best.save(buf, "JPEG", quality=q, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode()
        if len(b64) <= 190_000:
            return b64
    return None


# ---- beheer ----

def call(body, token=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers=h, method="POST")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(65)
                continue
            try:
                return e.code, json.loads(e.read() or b"{}")
            except Exception:
                return e.code, {}
        except Exception as e:   # time-out: één keer opnieuw
            if attempt == 2:
                return 0, {"error": str(e)}
            time.sleep(3)
    return 0, {"error": "429"}


def rpc(name, body):
    req = urllib.request.Request(os.environ["A_URL"].rstrip("/") + "/rest/v1/rpc/" + name, data=json.dumps(body).encode(),
                                 headers={"apikey": os.environ["A_KEY"], "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read().decode())


def logo_from_file(path, plate=None, recolour_on=None):
    """Een aangeleverd logo (PNG of EPS) als logo voor de kaart: bijgesneden en verkleind, zoals het is (geen kleurwijziging)."""
    import subprocess, tempfile
    if path.suffix.lower() == ".eps":
        out = Path(tempfile.mkdtemp()) / "logo.png"
        subprocess.run(["gs", "-q", "-dNOPAUSE", "-dBATCH", "-dEPSCrop", "-sDEVICE=pngalpha", "-r300", "-dTextAlphaBits=4",
                        "-dGraphicsAlphaBits=4", f"-sOutputFile={out}", str(path)], check=True)
        img = Image.open(out)
    else:
        img = Image.open(path)
    if recolour_on:   # de hoofdkleur van het logo (bijna de kaartkleur) wit tekenen, zoals op de echte kaart
        img = img.convert("RGBA")
        bbox = img.getchannel("A").point(lambda a: 255 if a > 24 else 0).getbbox()
        if bbox:
            img = img.crop(bbox)
        img.thumbnail((640, 256), Image.LANCZOS)
        img = FL.recolour(img, recolour_on)
    logo = finish_logo(img, plate, False, (640, 256))
    if not logo:
        raise SystemExit(f"Logo te groot: {path}")
    return logo


def card_cover(logo_b64, card_hex):
    """Een eigen kaartontwerp (kaartverhouding): zwarte/donkere kaart met zachte vlakken en het logo linksboven."""
    W, H = 640, 404
    base = rgb(card_hex)
    im = Image.new("RGB", (W, H), tuple(max(0, c - 0) for c in base))
    d = ImageDraw.Draw(im, "RGBA")
    for i in range(H):   # zachte verloop van boven naar onder
        d.line([(0, i), (W, i)], fill=(255, 255, 255, int(10 * (1 - i / H))))
    d.polygon([(W * 0.35, 0), (W, 0), (W, H * 0.62)], fill=(255, 255, 255, 12))
    d.polygon([(0, H), (W * 0.45, H), (W, H * 0.45), (W, H * 0.75), (W * 0.6, H)], fill=(255, 255, 255, 9))
    d.polygon([(0, H * 0.4), (W * 0.3, H), (0, H)], fill=(255, 255, 255, 7))
    lg = Image.open(io.BytesIO(base64.b64decode(logo_b64))).convert("RGBA")
    lg.thumbnail((230, 70), Image.LANCZOS)
    im.paste(lg, (36, 34), lg)
    for q in (88, 78, 68):
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=q, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode()
        if len(b64) <= 190_000:
            return b64
    return None


def overrides(token):
    """Losse aanpassingen uit supabase/catalog/import/overrides.json:
    {"unpublish": [{"id": "bakker-prins", "name": "Bakker Prins"}], "set": {"zwerfkei": {"card_hex": "#446C24", "logo_file": "supabase/catalog/import/zwerfkei.png"}}}
    unpublish haalt een winkel uit de catalogus (terug te zetten met Publiceer in het beheer); set past kleur en/of logo aan."""
    cfg = json.loads((ROOT / "supabase" / "catalog" / "import" / "overrides.json").read_text())
    idx = {s["id"]: s for s in rpc("pasr_store_index", {})["stores"] if not s.get("removed")}
    for u in ([] if "--dry-run" in sys.argv else cfg.get("unpublish", [])):
        ex = idx.get(u["id"])
        if not ex or ex["name"] != u["name"]:
            print(f"overgeslagen: {u['id']} ({'niet gevonden' if not ex else 'naam is ' + ex['name']})")
            continue
        st, r = call({"action": "store_unpublish", "id": u["id"]}, token)
        print(f"unpublish {u['name']}: HTTP {st} {r.get('error') or 'ok'}", flush=True)
        time.sleep(PAUSE)
    # alle winkels die uit deze CSV's zijn geïmporteerd van de lijst halen (herkend aan de programmalink in hun gids)
    urls = {r[1].strip() for path in cfg.get("unpublish_csv", []) for r in csv.reader(open(ROOT / path, encoding="utf-8-sig"), delimiter=";")
            if len(r) >= 2 and r[1].strip().startswith("http")}
    todo = [s for s in idx.values() if ((s.get("guide") or {}).get("program_url") or "") in urls]
    print(f"{len(todo)} geïmporteerde winkels van de lijst halen", flush=True)
    for ex in ([] if "--dry-run" in sys.argv else todo):
        st, r = call({"action": "store_unpublish", "id": ex["id"]}, token)
        print(f"unpublish {ex['name']}: HTTP {st} {r.get('error') or 'ok'}", flush=True)
        time.sleep(PAUSE)
    for sid, ch in cfg.get("set", {}).items():
        ex = idx.get(sid) or next((x for x in idx.values() if norm(x["name"]) == norm(sid)), None)   # ook op naam
        if not ex:
            print(f"overgeslagen: {sid} niet gevonden")
            continue
        store = {k: ex[k] for k in ("id", "name", "domain", "category", "kind", "aliases")}
        if ch.get("format"):   # zonder "format" bewaart het beheer het bestaande kaartformaat
            store["format"] = ch["format"]
        if ch.get("guide"):
            store["guide"] = ch["guide"]
        if ch.get("category"):
            store["category"] = ch["category"]
        store["card_hex"] = ch.get("card_hex", ex["card_hex"])
        if ch.get("logo_file"):
            store["logo"] = logo_from_file(ROOT / ch["logo_file"], ch.get("plate"), store["card_hex"] if ch.get("recolour") else None)
        elif ex.get("has_logo"):
            store["logo"] = rpc("pasr_store_logos", {"p_ids": [sid]}).get(sid)
        if ch.get("cover_card") and store.get("logo"):
            store["cover"] = card_cover(store["logo"], store["card_hex"])
        if "--dry-run" in sys.argv:   # voorbeeld van de kaart (kleur + logo) om te bekijken
            Path("previews").mkdir(exist_ok=True)
            tile = Image.new("RGBA", (360, 360), rgb(store["card_hex"]) + (255,))
            if store.get("logo"):
                lg = Image.open(io.BytesIO(base64.b64decode(store["logo"]))).convert("RGBA")
                lg.thumbnail((260, 260))
                tile.alpha_composite(lg, ((360 - lg.size[0]) // 2, (360 - lg.size[1]) // 2))
            tile.save(f"previews/{sid}.png")
            print(f"voorbeeld {sid}", flush=True)
            continue
        st, r = call({"action": "store_save", "store": store}, token)
        print(f"set {ex['name']}: HTTP {st} {r.get('error') or 'ok'}", flush=True)
        time.sleep(PAUSE)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    if limit is not None:
        args = [a for a in args if a != str(limit)]
    refresh = "--refresh" in sys.argv
    rows = [(r[0].strip(), r[1].strip()) for path in args for r in csv.reader(open(path, encoding="utf-8-sig"), delimiter=";")
            if len(r) >= 2 and r[0].strip() and r[1].strip().startswith("http")]
    if limit:
        rows = rows[:limit]

    st, r = call({"action": "login", "user": os.environ["A_USER"], "password": os.environ["A_PASS"]})
    if st != 200:
        raise SystemExit(f"Inloggen mislukt: HTTP {st} {r.get('error')}")
    token = r["token"]
    if "--overrides" in sys.argv:
        overrides(token)
        return
    # de lijst via de publieke index (zonder logo's); het beheer-overzicht met alle logo's en kaartontwerpen is te zwaar geworden
    idx = rpc("pasr_store_index", {})
    existing = [s for s in idx["stores"] if not s.get("removed")]
    ids = {s["id"] for s in idx["stores"]}
    names = {}
    for s in existing:
        for n in [s["name"], *(s.get("aliases") or [])]:
            names[norm(n)] = s["id"]
    print(f"{len(existing)} winkels in de catalogus, {len(rows)} regels in de CSV", flush=True)

    mine = {((s.get("guide") or {}).get("program_url") or ""): s for s in existing}
    todo, skipped, redo = [], [], []
    for name, url in rows:
        n = norm(name)
        if url in mine:
            if refresh and mine[url]["card_hex"].upper() == DEFAULT_HEX:   # nog de neutrale kleur: opnieuw bepalen
                redo.append((mine[url], domain_of(url)))
            else:
                skipped.append((name, mine[url]["id"]))
            continue
        if n in names:
            skipped.append((name, names[n]))
            continue
        sid = slug(name)
        if sid in ids:
            sid = slug(f"{name} {domain_of(url).split('.')[0]}")
        if sid in ids or len(sid) < 2:
            skipped.append((name, sid))
            continue
        ids.add(sid)
        names[n] = sid
        todo.append(dict(id=sid, name=name[:40], url=url, domain=domain_of(url)))
    print(f"{len(skipped)} al aanwezig, {len(todo)} nieuw", flush=True)

    # logo's per domein één keer; kaartvoorbeelden per pagina (parallel, de sites zijn traag)
    domains = sorted({t["domain"] for t in todo if t["domain"]} | {d for _, d in redo if d})
    brands = {}
    with cf.ThreadPoolExecutor(8) as pool:
        for d, b in zip(domains, pool.map(brand, domains)):
            brands[d] = b
    with cf.ThreadPoolExecutor(8) as pool:
        covers = list(pool.map(lambda t: cover(t["url"]), todo))
    print("logo's gevonden: %d van %d domeinen; kaartvoorbeelden: %d" % (sum(1 for b in brands.values() if b[0]), len(domains), sum(1 for c in covers if c)), flush=True)

    ok = failed = 0
    lines = []
    fixed = 0
    for ex, d in redo:
        logo, card = brands.get(d, (None, DEFAULT_HEX))
        if card == DEFAULT_HEX and not logo:
            lines.append(f"zelfde  {ex['name']}")
            continue
        if dry:
            lines.append(f"kleur   {ex['name']} · {card} {'logo' if logo else '-'}")
            continue
        store = {k: ex[k] for k in ("id", "name", "domain", "category", "kind", "aliases")}
        store["format"] = "qr" if "piggy" in ((ex.get("guide") or {}).get("program_url") or "").lower() else "code128"
        store["card_hex"] = card
        if not logo and ex.get("has_logo"):   # het oude logo meenemen, anders zou het verdwijnen
            logo = rpc("pasr_store_logos", {"p_ids": [ex["id"]]}).get(ex["id"])
        store["logo"] = logo
        st, r = call({"action": "store_save", "store": store}, token)
        time.sleep(PAUSE)
        if st == 200:
            fixed += 1
            lines.append(f"kleur   {ex['name']} · {card}")
        else:
            failed += 1
            lines.append(f"FOUT {ex['name']} · HTTP {st} {r.get('error')}")
    for t, cov in zip(todo, covers):
        logo, card = brands.get(t["domain"], (None, DEFAULT_HEX))
        fmt = "qr" if "piggy" in t["url"].lower() else "code128"
        store = dict(id=t["id"], name=t["name"], domain=t["domain"], category=category(t["name"], t["url"]), card_hex=card,
                     format=fmt, kind="loyalty", aliases=aliases(t["name"]), logo=logo, guide={"program_url": t["url"]})
        if cov:
            store["cover"] = cov
        flags = f"{'logo' if logo else '-'} {'kaart' if cov else '-'} {store['category']}"
        if dry:
            lines.append(f"{t['name']} · {t['domain'] or '(geen domein)'} · {flags}")
            continue
        st, r = call({"action": "store_save", "store": store}, token)
        if st == 400 and "guide" in (r.get("error") or ""):
            store.pop("guide")
            st, r = call({"action": "store_save", "store": store}, token)
        time.sleep(PAUSE)
        if st == 200:
            st, r = call({"action": "store_publish", "id": t["id"], "push": False}, token)
            time.sleep(PAUSE)
        if st == 200:
            ok += 1
            lines.append(f"ok  {t['name']} · {flags}")
        else:
            failed += 1
            lines.append(f"FOUT {t['name']} · HTTP {st} {r.get('error')}")
    print("\n".join(lines), flush=True)
    summary = (f"{'Proefrun' if dry else 'Klaar'}: {len(todo)} nieuw, {len(skipped)} al aanwezig, "
               f"{sum(1 for t in todo if brands.get(t['domain'], (None,))[0])} met logo, {sum(1 for c in covers if c)} met kaartvoorbeeld"
               + f", {len(redo)} kleuren opnieuw bepaald"
               + ("" if dry else f" ({fixed} bijgewerkt), {ok} opgeslagen en gepubliceerd, {failed} mislukt"))
    print(summary)
    out = os.environ.get("GITHUB_STEP_SUMMARY")
    if out:
        with open(out, "a") as f:
            f.write("### " + summary + "\n\nAl aanwezig: " + ", ".join(n for n, _ in skipped) + "\n\n```\n" + "\n".join(lines) + "\n```\n")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
