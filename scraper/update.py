"""Smart-Basket price robot.

Reads the public offer pages of Carrefour, Kaufland and Mega Image and rewrites
site/data.json. Rules it follows:
  * only pages that the store's robots.txt allows;
  * it identifies itself, loads few pages, and waits between them;
  * if a store blocks it or the page changed, it keeps the old data (no guessing,
    no attempts to get around the block).
"""
import datetime as dt
import hashlib
import json
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

DATA = Path(__file__).resolve().parent.parent / "site" / "data.json"
BOT = "SmartBasketBot/1.0 (+https://github.com/TheCosmicTurtle/Smart-Basket)"
TODAY = dt.datetime.now(ZoneInfo("Europe/Bucharest")).date()
MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie",
          "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"]
SHORT = ["ian", "feb", "mar", "apr", "mai", "iun", "iul", "aug", "sep", "oct", "nov", "dec"]
MIN_OFFERS = {"carrefour": 10, "kaufland": 6, "mega": 10}

# ---------------------------------------------------------------- product -> ingredient

def norm(s):
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip()

# (key, must start with, must not contain). Order matters: first match wins.
COOKED = r"afumat|fiert|copt|crispy|pane|snitel|marinat|condiment|gratar|rulada|presat|picant|crocant"
RULES = [
    ("pui_pulpe_dez", r"pulp[ae]\b(?=.*dezosat)(?=.*(pui|superio))", r"\b(porc|curcan|vita)\b|" + COOKED),
    ("pui_pulpe", r"pulp[ae]( de pui| superio| inferio)", r"\b(porc|curcan|vita|rata)\b|dezosat|" + COOKED),
    ("pui_piept", r"(piept de pui|file (din |de )?piept de pui|inner file)", COOKED + r"|feliat 1\d\d"),
    ("aripi", r"aripi(oare)?\b", r"curcan|" + COOKED),
    ("ficat", r"ficat(ei)? de pui", COOKED),
    ("somon", r"(file de somon|file somon|somon file)", r"afumat|pate|salata"),
    ("macrou", r"(trunchi de )?macrou", r"afumat|sos|ulei|salata|pate|conserva|marinat|saramura|tomat"),
    ("ton", r"(conserva de )?ton\b", r"salata|pate|insalat|mancare|pisic"),
    ("oua", r"oua\b", r"prepelita|ciocolat|fiert|vopsit|jucari"),
    ("iaurt", r"(iaurt(?=.*(grecesc|protein))|skyr|muller milch protein)",
     r"fruct|capsun|vanili|piersic|cires|afine|zmeur|ciocolat|cereal|copii|vegetal|soia|cocos|kids|musli|miere|mango|banan|visin|caise|ananas"),
    ("lapte", r"lapte\b(?=.*(uht|grasime|%|\dl\b| l\b))",
     r"condensat|praf|cocos|migdal|soia|ovaz|orez|cacao|ciocolat|vanili|capsun|batut|covasit|corp|demachiant|capra"),
    ("telemea", r"(branza )?telemea", r"salata"),
    ("cascaval", r"(cascaval|(branza )?emmental)", r"pane|vegetal"),
    ("mozzarella", r"mozzarella", r"pane|vegetal|pizza|salata"),
    ("sunca", r"sunca\b", r"pizza|vegetal"),
    ("ovaz", r"fulgi (de )?ovaz", r"ciocolat|fruct|instant"),
    ("orez", r"orez\b", r"expandat|lapte|instant|galet|rondel|bautura|mexican|legume|amestec"),
    ("paste", r"(penne|spaghet|fusilli|macaroane|paste (alimentare|fainoase))", r"sos|baza|umplut|orez"),
    ("linte", r"linte\b", r"supa|salata|conserva|sos|saramura|lichid"),
    ("fasole", r"fasole (boabe )?rosie", r"verde|pastai|mancare|ciolan|carnat"),
    ("rosii", r"(pulpa de rosii|rosii (decojite|pasate|cuburi|taiate|intregi)|passata|pasta de rosii pasate)", r"uscate|murate"),
    ("ciuperci", r"ciuperci\b", r"murat|supa|sos"),
    ("cartofi_dulci", r"cartofi dulci", r"prajit|congelat|chips"),
    ("cartofi", r"cartofi\b", r"dulci|prajit|congelat|chips|pai\b|wedges|piure|crochet"),
    ("ceapa", r"ceapa\b", r"verde|prajit|deshidratat|inele|murat"),
    ("ardei", r"ardei (gras|capia|kapia|mix|rosu|rosii|galben|verde|california)", r"umplut|murat|copt|zacusca|conserva|iute"),
    ("ulei", r"ulei (de )?(floarea|rapita)", r"corp|spray|motor"),  # cooking oil, not olive oil
    ("pesmet", r"pesmet", r"^$"),
    ("banana", r"banane\b", r"chips|uscate"),
]
RULES = [(k, re.compile("^" + a), re.compile(b)) for k, a, b in RULES]


def classify(name):
    n = norm(name)
    n = re.sub(r"^\(vrac\) ?", "", n)
    for key, start, banned in RULES:
        if start.match(n) and not banned.search(n):
            return key
    return None


def grams(text, key):
    """Package size in grams and whether it is sold by weight. (None, False) if unknown."""
    t = norm(text).replace(",", ".")
    if key == "oua":
        m = re.search(r"(\d+) ?(buc|oua)", t)
        return (int(m[1]) * 55, False) if m else (None, False)
    m = re.search(r"(\d+) ?x ?(\d+(?:\.\d+)?) ?(kg|g|gr|ml|l)\b", t)
    if m:
        unit = 1000 if m[3] in ("kg", "l") else 1
        return round(int(m[1]) * float(m[2]) * unit), False
    if re.search(r"\bper ?100 ?g", t):
        return 100, True
    m = re.search(r"(\d+(?:\.\d+)?) ?(kg|g|gr|grame|ml|l)\b", t)
    if m:
        unit = 1000 if m[2] in ("kg", "l") else 1
        return round(float(m[1]) * unit), "vrac" in t
    if re.search(r"\bkg\b", t):
        return 1000, True
    return None, False


def nutrition(key, name):
    """Only where the product clearly differs from the app's default for that ingredient."""
    n = norm(name)
    if key == "ton" and re.search(r"apa|suc propriu|natur", n):
        return [107, 23, 0, 1.3]
    if key == "iaurt" and "protein" not in n and not re.search(r"\b[02]([.,]\d)? ?%", n):
        return [133, 6, 4, 10]
    return None


def offer(src, name, price, size=None, old=None, card=False, to=None, start=None,
          weight=False, key=None, note=None):
    key = key or classify(name)
    if not key:
        return None
    if size is None:
        size, weight = grams(name, key)
    if not size or not price or price <= 0:
        return None
    if key == "fasole" and size > 850:  # big bags are dry beans, the recipes use canned
        return None
    per_kg = price / size * 1000
    if not 1 <= per_kg <= 300:  # a parsing mistake, not a food price
        return None
    name = re.sub(r"^\(vrac\) ?", "", re.sub(r"\s+", " ", name)).strip()[:160]  # keep every detail: bio, fat %, flavour, size
    o = {"id": src[0] + hashlib.sha1(f"{src}|{name}|{size}".encode()).hexdigest()[:8],
         "k": key, "n": name, "g": size, "p": round(price, 2), "src": src}
    if old and old > price:
        o["o"] = round(old, 2)
    if card:
        o["c"] = 1
    if weight:
        o["w"] = 1
    if start and start > TODAY.isoformat():
        o["from"] = start
    o["to"] = to or (TODAY + dt.timedelta(days=7)).isoformat()
    if nutrition(key, name):
        o["nut"] = nutrition(key, name)
    if note:
        o["note"] = note
    return o


def trim(offers):
    """Keep the cheapest few per ingredient (with and without a loyalty card)."""
    unique = {}
    for o in offers:
        k = (o["k"], norm(o["n"]), o["g"], o.get("from"))
        if k not in unique or o["p"] < unique[k]["p"]:
            unique[k] = o
    keep = {}
    by_key = {}
    for o in unique.values():
        by_key.setdefault((o["k"], o.get("from")), []).append(o)
    for group in by_key.values():
        with_card = sorted(group, key=lambda o: o["p"] / o["g"])[:5]
        without = sorted((o for o in group if not o.get("c") or o.get("o")),
                         key=lambda o: (o.get("o", o["p"]) if o.get("c") else o["p"]) / o["g"])[:3]
        for o in with_card + without:
            keep[o["id"]] = o
    return sorted(keep.values(), key=lambda o: (o["k"], o["p"] / o["g"]))

# ---------------------------------------------------------------- robots.txt

_robots = {}


def allowed(url):
    parts = urllib.parse.urlsplit(url)
    host = f"{parts.scheme}://{parts.netloc}"
    if host not in _robots:
        req = urllib.request.Request(host + "/robots.txt", headers={"User-Agent": BOT})
        text = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
        rules, active, last_was_agent = [], False, False
        for line in text.splitlines():
            line = line.split("#")[0].strip()
            if ":" not in line:
                continue
            field, value = (x.strip() for x in line.split(":", 1))
            field = field.lower()
            if field == "user-agent":
                active = (active if last_was_agent else False) or value == "*"
                last_was_agent = True
                continue
            last_was_agent = False
            if active and field in ("allow", "disallow") and value:
                pattern = "".join(".*" if c == "*" else "$" if c == "$" else re.escape(c) for c in value)
                rules.append((len(value), field == "allow", re.compile(pattern)))
        _robots[host] = rules
    path = parts.path + ("?" + parts.query if parts.query else "")
    hits = [(length, ok) for length, ok, rx in _robots[host] if rx.match(path)]
    return max(hits)[1] if hits else True

# ---------------------------------------------------------------- page loading

class Blocked(Exception):
    pass


def load(page, url, selector=None):
    if not allowed(url):
        raise Blocked(f"robots.txt does not allow {url}")
    response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
    if response is None or response.status >= 400:
        raise Blocked(f"HTTP {response.status if response else '?'} for {url}")
    if selector:
        try:
            page.wait_for_selector(selector, timeout=30000)
        except Exception:
            raise Blocked(f"nothing matching {selector} on {url} (title: {page.title()!r})")
    page.wait_for_timeout(2500)


def scroll(page, rounds=8):
    for _ in range(rounds):
        page.mouse.wheel(0, 5000)
        page.wait_for_timeout(600)

# ---------------------------------------------------------------- Carrefour

def ro_date(day, month_name):
    month = MONTHS.index(norm(month_name)) + 1
    year = TODAY.year + (1 if month < TODAY.month - 6 else 0)
    return dt.date(year, month, int(day)).isoformat()


def parse_actforgood(text):
    until = re.search(r"valabil\w+ p[âa]n[ăa] la (\d{1,2}) (\w+)", text, re.I)
    to = ro_date(until[1], until[2]) if until else None
    pattern = (r"\n([^\n]+?)\s*\n+\s*PREȚ\s*\n\s*ÎNTREG\s*\n+\s*(\d+)\s*LEI\s*(\d{2})\s*\n+"
               r"\s*PREȚ CU\s*\n\s*ACT FOR GOOD\s*\n+\s*(\d+)\s*\n+\s*LEI\s*(\d{2})")
    for m in re.finditer(pattern, "\n" + text):
        yield offer("c-afg", m[1], float(f"{m[4]}.{m[5]}"), old=float(f"{m[2]}.{m[3]}"), card=True, to=to)


def parse_weekly(cards, text):
    period = re.search(r"(\d{1,2})(?: +([A-Za-z]+))? *- *(\d{1,2}) +(" + "|".join(MONTHS) + ")", text, re.I)
    to = ro_date(period[3], period[4]) if period else None
    for c in cards:
        body = re.split(r"\+\s*0\.50|Garan", c["text"])[0]
        prices = [float(f"{a}.{b}") for a, b in re.findall(r"(\d+)\s*\n\s*(\d{2}) ?LEI", body)]
        if not prices:
            continue
        has_card = "ACT FOR GOOD" in body.upper()
        old = prices[0] if len(prices) > 1 else None
        yield offer("c-week", c["title"], prices[-1], old=old, card=has_card and len(prices) > 1, to=to)


def carrefour(page):
    def act_for_good():
        url = "https://carrefour.ro/corporate/actforgood"
        load(page, url)
        scroll(page, 4)
        found = list(parse_actforgood(page.inner_text("body")))
        if not found:
            raise Blocked("Act for Good page has no readable prices")
        return found

    def weekly():
        load(page, "https://carrefour.ro/campanii/oferte-saptamanale?l1Category=bacanie-lichide", ".product .product_title")
        scroll(page)
        cards = page.eval_on_selector_all(".product", """els => els.map(e => ({
            title: e.querySelector('.product_title')?.innerText || '', text: e.innerText }))""")
        return list(parse_weekly(cards, page.inner_text("body")))

    return {"c-afg": act_for_good, "c-week": weekly}

# ---------------------------------------------------------------- Kaufland

def money(s):
    m = re.search(r"(\d+)[.,](\d{2})", s or "")
    return float(f"{m[1]}.{m[2]}") if m else None


def parse_kaufland(tiles, headings, src):
    ranges = Counter()
    for h in headings:
        m = re.search(r"(\d{2})\.(\d{2})\.(\d{4}) *[-–] *(\d{2})\.(\d{2})\.(\d{4})", h)
        if m:
            ranges[(f"{m[3]}-{m[2]}-{m[1]}", f"{m[6]}-{m[5]}-{m[4]}")] += 1
    start, to = ranges.most_common(1)[0][0] if ranges else (None, None)
    for t in tiles:
        title, sub = t["title"].replace("\n", " "), t["sub"].replace("\n", " ")
        key, name = classify(sub), f"{sub} {title}"
        if not key:
            key, name = classify(title), f"{title} {sub}"
        both = norm(f"{title} {sub}")
        if not key and re.search(r"\boua\b.*\d+ ?buc", both) and "prepelita" not in both:
            key = "oua"
        if not key:
            continue
        for text in (t["unit"], sub, title):  # the unit field is the most reliable
            size, weight = grams(text, key)
            if size:
                break
        if norm(t["unit"]).strip() == "kg":
            weight = True
        yield offer(src, name, money(t["price"]), size=size, old=money(t["old"]), card=t["card"],
                    to=to, start=start, weight=weight, key=key)


def kaufland(page):
    def week(which, src):
        def run():
            load(page, f"https://www.kaufland.ro/oferte/prezentare-generala-oferte.html?kloffer-week={which}", ".k-product-tile")
            scroll(page)
            tiles = page.eval_on_selector_all(".k-product-tile", """els => els.map(e => {
                const q = s => e.querySelector(s)?.innerText || '';
                const tag = e.querySelector('.k-price-tag');
                return { title: q('.k-product-tile__title'), sub: q('.k-product-tile__subtitle'),
                  unit: q('.k-product-tile__unit-price'),
                  price: tag?.querySelector(':scope > .k-price-tag__price')?.innerText || '',
                  old: q('.k-price-tag__old-price-line-through'),
                  card: !!tag?.classList.contains('k-price-tag--xtra') }; })""")
            headings = page.eval_on_selector_all("h2,h3", "els => els.map(e => e.innerText)")
            return list(parse_kaufland(tiles, headings, src))
        return run

    return {"k-now": week("current", "k-now"), "k-next": week("next", "k-next")}

# ---------------------------------------------------------------- Mega Image
# Category pages only: Mega's robots.txt forbids the search pages.

MEGA_PAGES = [
    "Mezeluri-carne-si-ready-meal/Carne-proaspata/Carne-de-pasare/c/003002002",
    "Mezeluri-carne-si-ready-meal/Peste-si-icre/Peste-proaspat/c/003003003",
    "Mezeluri-carne-si-ready-meal/Mezeluri/Sunca-si-kaiser/c/003001010",
    "Lactate-si-oua/Oua/c/002005",
    "Lactate-si-oua/Iaurt-sana-si-smantana/c/002003",
    "Lactate-si-oua/Iaurt-sana-si-smantana/c/002003?pageNumber=2",
    "Lactate-si-oua/Branzeturi/c/002002",
    "Lactate-si-oua/Branzeturi/c/002002?pageNumber=2",
    "Lactate-si-oua/Lapte-proaspat/c/002001",
    "Paine-cafea-cereale-si-mic-dejun/Lapte-UHT/c/005003",
    "Paine-cafea-cereale-si-mic-dejun/Musli-fulgi-si-cereale/c/005005",
    "Ingrediente-culinare/Orez-si-leguminoase-uscate/c/007002",
    "Ingrediente-culinare/Paste/c/007004",
    "Ingrediente-culinare/Conserve-peste-si-specialitati/c/007009",
    "Ingrediente-culinare/Conserve-de-legume/c/007007",
    "Ingrediente-culinare/Sosuri-si-paste-de-tomate/c/007006",
    "Ingrediente-culinare/Ulei-otet-si-suc-de-lamaie/c/007003",
    "Ingrediente-culinare/Zahar-faina-si-malai/c/007001",
    "Fructe-si-legume-proaspete/Legume-proaspete/c/001003",
    "Fructe-si-legume-proaspete/Fructe-proaspete/c/001001",
]


def parse_mega(blocks):
    for b in blocks:
        name = f"{b['name']} {b['brand']}".strip()
        key = classify(b["name"])
        if not key:
            continue
        price = int(re.sub(r"\D", "", b["price"]) or 0) / 100
        old = int(re.sub(r"\D", "", b["old"]) or 0) / 100 or None
        unit = norm(b["unit"]).replace(",", ".")
        m = re.search(r"(\d+(?:\.\d+)?) ?lei ?/ ?(kg|l|buc)", unit)
        size, weight = grams(b["name"], key)
        if "+/-" in b["extra"] and m and m[2] == "kg":  # sold by weight
            price, size, weight, old = float(m[1]), 1000, True, None
        elif not size and m and price:
            count = price / float(m[1])
            size = round(count * (55 if key == "oua" else 1000))
        card = re.search(r"CONNECT\s*-\s*(\d+)\s*%", b["tags"], re.I)
        if re.search(r"la al |\d\s*\+\s*\d|de la \d+ buc", b["tags"], re.I):
            card = None  # discount only when you buy several: not the price of one
        note = None
        if card and not old:
            old, price = price, round(price * (100 - int(card[1])) / 100, 2)
            note = f"preț cu card calculat din -{card[1]}%"
        yield offer("m-cat", name, price, size=size, old=old, card=bool(card), weight=weight, key=key, note=note)


def mega(page):
    def categories():
        found, failed = [], []
        for path in MEGA_PAGES:
            try:
                load(page, "https://www.mega-image.ro/" + path, '[data-testid="product-block"]')
                scroll(page, 5)
                blocks = page.eval_on_selector_all('[data-testid="product-block"]', """els => els.map(e => {
                    const q = s => e.querySelector('[data-testid="' + s + '"]')?.innerText || '';
                    return { brand: q('product-brand'), name: q('product-name'), price: q('product-block-price'),
                      old: q('product-block-old-price'), unit: q('product-block-price-per-unit'),
                      extra: q('product-block-supplementary-price'), tags: q('tag-promo') || e.innerText }; })""")
                found += parse_mega(blocks)
            except Exception as error:
                failed.append(f"{path}: {error}")
                if len(failed) >= 3 and not found:
                    break  # the store is refusing us: stop asking
            page.wait_for_timeout(2000)
        for line in failed:
            print("   skipped", line)
        if len(failed) > len(MEGA_PAGES) // 3:
            raise Blocked(f"{len(failed)} of {len(MEGA_PAGES)} category pages failed")
        return found

    return {"m-cat": categories}

# ---------------------------------------------------------------- merge

def day_label(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {SHORT[d.month - 1]}"


def describe(key, offers):
    if key == "mega":
        return f"Prețuri online Mega Image văzute pe {day_label(TODAY.isoformat())}"
    if key == "kaufland":
        return f"Oferte Kaufland până pe {day_label(max(o['to'] for o in offers))}"
    parts = []
    for src, label in (("c-afg", "Act for Good"), ("c-week", "oferte săptămânale")):
        ends = [o["to"] for o in offers if o.get("src") == src]
        if ends:
            parts.append(f"{label} până pe {day_label(max(ends))}")
    return " · ".join(parts) or "Oferte Carrefour"


def merge(key, store, fresh, ok_sources):
    """New offers, plus still-valid old ones from the sources that failed this time."""
    today = TODAY.isoformat()
    if len(ok_sources) < len(store["_sources"]):
        seen = {(o["k"], norm(o["n"])) for o in fresh}
        fresh += [o for o in store["offers"]
                  if o.get("src") not in ok_sources and o.get("to", today) >= today
                  and (o["k"], norm(o["n"])) not in seen]
    return fresh


def main():
    from playwright.sync_api import sync_playwright

    data = json.loads(DATA.read_text(encoding="utf-8"))
    refreshed, report = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        agent = browser.new_page().evaluate("navigator.userAgent")  # not disguised
        for key, factory in (("carrefour", carrefour), ("kaufland", kaufland), ("mega", mega)):
            context = browser.new_context(user_agent=f"{agent} {BOT}", locale="ro-RO",
                                          viewport={"width": 1280, "height": 900})
            context.route(re.compile(r".*\.(png|jpe?g|webp|gif|woff2?|mp4)(\?.*)?$"), lambda r: r.abort())
            page = context.new_page()
            sources = factory(page)
            fresh, ok = [], []
            for name, run in sources.items():
                try:
                    found = [o for o in run() if o]
                    ok.append(name)
                    fresh += found
                    print(f"{key}/{name}: {len(found)} products")
                except Exception as error:
                    print(f"::warning::{key}/{name} failed: {str(error).splitlines()[0][:200]}")
            context.close()
            store = data["stores"][key]
            store.setdefault("updated", data["updated"])
            store["_sources"] = list(sources)
            offers = trim(merge(key, store, fresh, ok)) if ok else []
            del store["_sources"]
            if len(offers) >= MIN_OFFERS[key]:
                store["offers"] = offers
                store["updated"] = TODAY.isoformat()
                store["info"] = describe(key, offers)
                refreshed.append(key)
                report.append(f"| {store['name']} | actualizat | {len(offers)} |")
            else:
                print(f"::warning::{key}: only {len(offers)} usable products, keeping the old data")
                report.append(f"| {store['name']} | **nu s-a putut citi** (date vechi păstrate) | {len(store['offers'])} |")
        browser.close()

    if refreshed:
        data["updated"] = TODAY.isoformat()
        rows = ",\n".join(
            json.dumps(k) + ":" + "{" + ",".join(
                f"{json.dumps(f)}:{json.dumps(v, ensure_ascii=False)}" for f, v in s.items() if f != "offers")
            + ',"offers":[\n' + ",\n".join(json.dumps(o, ensure_ascii=False, separators=(",", ":")) for o in s["offers"])
            + "\n]}" for k, s in data["stores"].items())
        DATA.write_text('{\n"updated":' + json.dumps(data["updated"]) + ',\n"stores":{\n' + rows + "\n}\n}\n",
                        encoding="utf-8")
    summary = "## Prețuri\n| Magazin | Stare | Produse |\n|---|---|---|\n" + "\n".join(report)
    print(summary)
    if (path := __import__("os").environ.get("GITHUB_STEP_SUMMARY")):
        Path(path).write_text(summary, encoding="utf-8")
    if len(refreshed) < 3:
        Path("failed.flag").write_text(",".join(sorted(set(MIN_OFFERS) - set(refreshed))))


if __name__ == "__main__":
    sys.exit(main())
