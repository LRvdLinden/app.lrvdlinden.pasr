#!/usr/bin/env python3
"""Haalt de afgeronde hoeken uit de logo's in de catalogus (server-side, geen nieuwe app-build nodig).

Logo's die als afgerond plaatje (dekkend, doorzichtige hoeken) zijn opgeslagen, krijgen weer rechte hoeken: de hoeken worden
aangevuld, en als de achtergrond van het plaatje (bijna) de kaartkleur is, wordt die weggehaald zodat alleen het logo op de
kaart staat. Anders blijft het een rechthoekig plaatje. Alleen logo, niets anders wordt opgeslagen.

python3 tools/fix_rounded_logos.py [--dry-run] [--limit N]    (draait in Actions: .github/workflows/logos-rechtzetten.yml)
Env: A_URL, A_KEY (publieke RPC), A_USER, A_PASS (beheer)."""
import base64, io, json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_logos as FL  # noqa: E402
import import_stores as IS  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

PREV = Path("previews")


def hexrgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def is_rounded(im):
    w, h = im.size
    if w < 24 or h < 24:
        return False
    a = im.getchannel("A")
    corners = [a.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    mids = [a.getpixel(p) for p in ((w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2))]
    px = list(a.getdata())
    fr = sum(1 for v in px if v > 200) / len(px)
    if max(corners) < 40 and min(mids) > 230:
        return fr > 0.80          # afgerond plaatje
    # een plaatje dat zijn vierkant helemaal vult: de app knipt dit zelf af met afgeronde hoeken (StoreLogoMark)
    # (een kaartafbeelding, ruim breder dan hoog, is het kaartontwerp zelf en hoort afgerond te zijn)
    return min(corners) > 150 and fr > 0.85 and 0.69 < w / h < 1.45


def clipped(im):
    """Zou de afgeronde knip van de app (straal 0,22 x hoogte) er inhoud van afsnijden? (kaartafbeeldingen niet: die horen afgerond)"""
    w, h = im.size
    if w < 24 or h < 24:
        return False
    a = im.getchannel("A")
    px = list(a.getdata())
    if sum(1 for v in px if v > 200) / len(px) > 0.85 and w / h >= 1.45:
        return False
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], int(h * 0.22), fill=255)
    cut = sum(1 for v, m in zip(px, mask.getdata()) if v > 60 and m == 0)
    return cut >= 4


def pad(im, f=0.08):
    w, h = im.size
    m = max(2, int(h * f))
    out = Image.new("RGBA", (w + 2 * m, h + 2 * m), (0, 0, 0, 0))
    out.alpha_composite(im, (m, m))
    return out


def square(im):
    """Vul de doorzichtige hoeken met de kleur van de dichtstbijzijnde rand."""
    w, h = im.size
    r = int(min(w, h) * 0.30)
    src = im.copy()
    out = im.copy()
    P, S = out.load(), src.load()
    for y in range(h):
        for x in range(w):
            inside = (x < r or x >= w - r) and (y < r or y >= h - r)
            if inside and S[x, y][3] < 255:
                cx = min(max(x, r), w - 1 - r)
                cy = min(max(y, r), h - 1 - r)
                # dichtstbijzijnde dekkende pixel op de rand van het hoekgebied: loop richting het midden
                dx = 1 if x < w / 2 else -1
                dy = 1 if y < h / 2 else -1
                px, py = x, y
                while 0 <= px < w and 0 <= py < h and S[px, py][3] < 255 and (px != cx or py != cy):
                    if px != cx:
                        px += dx
                    if py != cy:
                        py += dy
                c = S[px, py]
                P[x, y] = (c[0], c[1], c[2], 255)
    return out


def fix(im, card_hex):
    """(nieuw plaatje, wat er gebeurd is)"""
    sq = square(im)
    bg = FL.border_colour(sq)
    how_ok = "recht"
    if bg:
        d = max(abs(bg[i] - hexrgb(card_hex)[i]) for i in range(3))
        if d < 70:
            out = FL.colour_to_alpha(sq, bg)
            bbox = out.getchannel("A").point(lambda a: 255 if a > 24 else 0).getbbox()
            if bbox:
                out = out.crop(bbox)
                al = list(out.getchannel("A").getdata())
                if sum(1 for v in al if v > 128) / len(al) > 0.20:   # er blijft genoeg logo over
                    return out, "achtergrond weg"
    # De app knipt dekkende plaatjes af met afgeronde hoeken. Met een doorzichtige rand erom blijven de hoeken van het
    # plaatje zelf recht (en blijft het gewoon vierkant op de kaart).
    w, h = sq.size
    m = max(2, int(min(w, h) * 0.12))
    out = Image.new("RGBA", (w + 2 * m, h + 2 * m), (0, 0, 0, 0))
    out.alpha_composite(sq, (m, m))
    return out, "recht met rand"


def encode(im):
    im = im.copy()
    im.thumbnail((256, 256), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode() if buf.tell() <= 280_000 else None


def sheet(rows):
    PREV.mkdir(exist_ok=True)
    for n in range(0, len(rows), 24):
        chunk = rows[n:n + 24]
        W, H = 300, 120
        s = Image.new("RGB", (W * 4, H * 6), (235, 235, 235))
        d = ImageDraw.Draw(s)
        for i, (name, card, before, after, how) in enumerate(chunk):
            x, y = (i % 4) * W, (i // 4) * H
            for k, im in enumerate((before, after)):
                d.rectangle((x + k * 150, y, x + k * 150 + 148, y + 100), fill=hexrgb(card))
                t = im.copy(); t.thumbnail((130, 90))
                s.paste(t, (x + k * 150 + 8 + (130 - t.width) // 2, y + 5 + (90 - t.height) // 2), t)
            d.text((x + 4, y + 104), f"{name[:28]} · {how}", fill=(0, 0, 0))
        s.save(PREV / f"blad-{n // 24 + 1}.png")


def main():
    dry = "--dry-run" in sys.argv
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    idx = IS.rpc("pasr_store_index", {})
    meta = {x["id"]: x for x in idx["stores"] if not x.get("removed") and x.get("has_logo")}
    ids = list(meta)
    seed = {r["id"]: r for r in json.loads((Path(__file__).resolve().parent.parent / "supabase/catalog/stores.json").read_text())}
    stores = []
    for n in range(0, len(ids), 20):
        got = IS.rpc("pasr_store_logos", {"p_ids": ids[n:n + 20]})
        for sid, lg in got.items():
            if lg:
                stores.append({**meta[sid], "logo": lg})
    todo, previews = [], []
    for s in stores:
        try:
            im = Image.open(io.BytesIO(base64.b64decode(s["logo"]))).convert("RGBA")
        except Exception:
            continue
        if "--stats" in sys.argv:
            w, h = im.size
            a = im.getchannel("A")
            c = [a.getpixel(q) for q in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
            m = [a.getpixel(q) for q in ((w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2))]
            px = list(a.getdata())
            fr = sum(1 for v in px if v > 200) / len(px)
            if fr > 0.85:
                print(f"stat {s['name']} {w}x{h} hoeken={c} randen={m} dekking={fr:.2f}", flush=True)
        if is_rounded(im) or clipped(im):
            if is_rounded(im):
                new, how = fix(im, s["card_hex"])
            else:
                new, how = pad(im), "rand tegen afknippen"
            if s["id"] in seed:
                s["format"] = seed[s["id"]]["format"]
            else:   # niet in de zaadlijst: formaat uit de catalogus van de laatste wijzigingen
                try:
                    from datetime import datetime, timedelta
                    since = (datetime.fromisoformat(s["updated_at"].replace("Z", "+00:00")) - timedelta(seconds=1)).isoformat()
                    rec = IS.rpc("pasr_store_catalog", {"p_since": since})
                    f = next((x for x in rec["stores"] if x["id"] == s["id"]), None)
                    s["format"] = f["format"] if f else None
                except Exception as e:
                    print(f"formaat ophalen {s['name']} ({s.get('updated_at')}): {e}", flush=True)
                    s["format"] = None
            if not s.get("format"):
                print(f"OVERGESLAGEN {s['name']}: formaat onbekend", flush=True)
                continue
            todo.append((s, im, new, how))
    print(f"{len(stores)} logo's bekeken, {len(todo)} afgerond", flush=True)
    if limit:
        todo = todo[:limit]
    sheet([(s["name"], s["card_hex"], im, new, how) for s, im, new, how in todo])
    for s, im, new, how in todo:
        print(f"{'proef ' if dry else ''}{s['name']} · {how}", flush=True)
    if dry:
        return
    st, r = IS.call({"action": "login", "user": os.environ["A_USER"], "password": os.environ["A_PASS"]})
    if st != 200:
        raise SystemExit(f"Inloggen mislukt: HTTP {st} {r.get('error')}")
    token = r["token"]
    ok = bad = 0
    for s, im, new, how in todo:
        logo = encode(new)
        if not logo:
            bad += 1
            print(f"FOUT {s['name']}: te groot", flush=True)
            continue
        store = {k: s[k] for k in ("id", "name", "domain", "category", "card_hex", "format", "kind", "aliases") if k in s}
        store["logo"] = logo
        st, r = IS.call({"action": "store_save", "store": store}, token)
        time.sleep(IS.PAUSE)
        if st == 200:
            ok += 1
        else:
            bad += 1
            print(f"FOUT {s['name']}: HTTP {st} {r.get('error')}", flush=True)
    print(f"klaar: {ok} aangepast, {bad} mislukt")


if __name__ == "__main__":
    main()
