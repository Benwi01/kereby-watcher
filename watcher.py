"""Kereby-watcher: holder øje med nye lejligheder på kereby.dk/bolig/.

Kører i GitHub Actions hvert 5. minut og skriver docs/listings.json til web-appen.

Kør:  python watcher.py          (ét tjek – bruges af den planlagte opgave)
      python watcher.py --loop 5 (tjek hvert 5. minut, så længe vinduet er åbent)
      python watcher.py --test   (send en test-notifikation)
      python watcher.py --list   (vis alle boliger lige nu, uden at notificere)

Kun Pythons standardbibliotek – intet skal installeres.
"""
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

URL = "https://kereby.dk/bolig/"
HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.json"
STATE = HERE / "seen.json"
LOG = HERE / "watcher.log"
DATA = HERE / "docs" / "listings.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) kereby-watcher/1.0"

STATUS_DA = {"available": "Ledig", "reserved": "Reserveret", "completed": "Udlejet"}


def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def fetch():
    req = urllib.request.Request(URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def _text(pattern, seg):
    m = re.search(pattern, seg, re.S)
    return html.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""


def _num(v):
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return None


def parse(page):
    starts = [m.start() for m in re.finditer(r'<[^<>]*data-card-id="', page)]
    listings = []
    for i, s in enumerate(starts):
        seg = page[s: starts[i + 1] if i + 1 < len(starts) else s + 30000]
        tag = seg[: seg.find(">") + 1]
        attrs = dict(re.findall(r'data-([a-z-]+)="([^"]*)"', tag))
        href = re.search(r'href="(https://kereby\.dk/bolig/[^"]+)"', seg)
        img = re.search(r'slide-img"[^>]*?src="([^"]+)"', seg)
        listings.append({
            "id": attrs.get("card-id"),
            "state": attrs.get("state", ""),
            "zip": attrs.get("zip", ""),
            "rooms": _num(attrs.get("rooms")),
            "rent": _num(attrs.get("rent")),
            "size": _num(attrs.get("size")),
            "address": _text(r'case-card__location-text"[^>]*>(.*?)</span>', seg),
            "headline": _text(r'case-card__headline"[^>]*>(.*?)</p>', seg),
            "url": href.group(1) if href else URL,
            "image": html.unescape(img.group(1)) if img else "",
        })
    return [l for l in listings if l["id"]]


AREAS = {"2000": "Frederiksberg", "2100": "Østerbro", "2150": "Nordhavn", "2200": "Nørrebro",
         "2300": "Amager", "2400": "NV", "2450": "SV", "2500": "Valby", "2900": "Hellerup"}


def area(zip_):
    """Samme områdeinddeling som i appen (docs/index.html)."""
    try:
        z = int(zip_)
    except ValueError:
        return zip_
    if 1500 <= z < 1800:
        return "Vesterbro"
    if 1800 <= z < 2000:
        return "Frederiksberg C"
    if z < 1500:
        return "Indre By"
    return AREAS.get(str(z), str(z))


FILTER_KEYS = ("max_husleje", "min_vaerelser", "min_m2", "omraader")


def matches(l, c):
    if c.get("statusser") and l["state"] not in c["statusser"]:
        return False
    if c.get("omraader") and area(l["zip"]) not in c["omraader"]:
        return False
    if c.get("postnumre") and l["zip"] not in [str(z) for z in c["postnumre"]]:
        return False
    checks = [("min_vaerelser", "rooms", 1), ("max_vaerelser", "rooms", -1),
              ("min_m2", "size", 1), ("max_husleje", "rent", -1)]
    for key, field, sign in checks:
        limit, val = c.get(key), l[field]
        if limit is not None and val is not None and (val - limit) * sign < 0:
            return False
    return True


def fmt(l):
    rooms = f"{l['rooms']:g} vær." if l["rooms"] else "? vær."
    size = f"{l['size']:g} m²" if l["size"] else "? m²"
    rent = f"{l['rent']:,.0f} kr./md.".replace(",", ".") if l["rent"] else "? kr."
    return f"{l['address'] or l['headline']}\n{rooms} · {size} · {rent} · {STATUS_DA.get(l['state'], l['state'])}"


def notify_ntfy(c, title, body, url):
    topic = os.environ.get("NTFY_TOPIC") or c.get("ntfy_topic")
    if not topic:
        return
    req = urllib.request.Request(
        f"{c.get('ntfy_server', 'https://ntfy.sh').rstrip('/')}/{topic}",
        data=body.encode("utf-8"),
        headers={"Title": title.encode("utf-8").decode("latin-1", "ignore"),
                 "Click": url, "Tags": "house", "Priority": "high"},
    )
    try:
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:
        log(f"ntfy fejlede: {e}")


def notify_windows(c, title, body):
    if not c.get("windows_notifikation") or sys.platform != "win32":
        return
    t = title.replace("'", "''")
    b = body.replace("'", "''").replace("\n", " - ")
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]>$null;"
        "$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        f"$n=$x.GetElementsByTagName('text');$n.Item(0).AppendChild($x.CreateTextNode('{t}'))>$null;"
        f"$n.Item(1).AppendChild($x.CreateTextNode('{b}'))>$null;"
        "$app='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, timeout=20,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        log(f"Windows-notifikation fejlede: {e}")


def notify(c, title, body, url):
    log(f"NOTIFIKATION: {title} | {body.replace(chr(10), ' | ')} | {url}")
    notify_ntfy(c, title, body + f"\n{url}", url)
    notify_windows(c, title, body)


def load_seen():
    seen = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    # gammelt format: {id: state}
    return {k: (v if isinstance(v, dict) else {"state": v, "first_seen": None}) for k, v in seen.items()}


def write_data(listings, seen, c):
    data = [dict(l, first_seen=seen[l["id"]]["first_seen"]) for l in listings]
    push_filter = {k: c.get(k) for k in FILTER_KEYS}
    new = json.dumps({"source": URL, "push_filter": push_filter, "listings": data}, ensure_ascii=False, indent=1)
    if not DATA.exists() or DATA.read_text(encoding="utf-8") != new:
        DATA.parent.mkdir(exist_ok=True)
        DATA.write_text(new, encoding="utf-8")


def check(c):
    listings = parse(fetch())
    if not listings:
        log("ADVARSEL: fandt ingen boliger – har siden ændret sig?")
        return
    seen = load_seen()
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    new_count = 0
    for l in listings:
        prev = seen.get(l["id"])
        if matches(l, c) and (prev is None or prev["state"] != l["state"]):
            title = "Ny bolig hos Kereby" if prev is None else f"Bolig nu {STATUS_DA.get(l['state'], l['state']).lower()}"
            notify(c, title, fmt(l), l["url"])
            new_count += 1
        seen[l["id"]] = {"state": l["state"], "first_seen": (prev or {}).get("first_seen") or now}
    STATE.write_text(json.dumps(seen, indent=1), encoding="utf-8")
    write_data(listings, seen, c)
    log(f"Tjekket {len(listings)} boliger, {new_count} nye match.")


def main():
    c = json.loads(CONFIG.read_text(encoding="utf-8"))
    args = sys.argv[1:]
    if "--test" in args:
        notify(c, "Kereby-watcher virker", "Test-notifikation 🏠", URL)
    elif "--list" in args:
        for l in parse(fetch()):
            print(("✔ " if matches(l, c) else "  ") + fmt(l).replace("\n", " | ") + f" | {l['url']}")
    elif "--loop" in args:
        minutes = float(args[args.index("--loop") + 1]) if len(args) > args.index("--loop") + 1 else 5
        while True:
            try:
                check(c)
            except Exception as e:
                log(f"Fejl: {e}")
            time.sleep(minutes * 60)
    else:
        try:
            check(c)
        except Exception as e:
            log(f"Fejl: {e}")
            sys.exit(1)


if __name__ == "__main__":
    main()
