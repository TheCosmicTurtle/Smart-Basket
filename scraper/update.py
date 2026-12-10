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
import time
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
MIN_OFFERS = {"carrefour": 10, "kaufland": 6, "mega": 10, "lidl": 3}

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
    ("paste", r"cartofi piure|(penne|spaghet|fusilli|macaroane|paste (alimentare|fainoase))", r"sos|baza|umplut|orez"),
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



# ---------------------------------------------------------------- categories for the "shelves" section
# Order matters: first match wins. Names are normalised (lowercase, no diacritics).
BRANDS_BEER = r"ursus|timisoreana|heineken|tuborg|ciuc|stella artois|skol|silva|bergenbier|corona|carlsberg|becks|noroc|neumarkt|golden brau|staropramen|leffe|hoegaarden|paulaner|erdinger|guinness|peroni|budweiser|radler|cidru|desperados"
BRANDS_SPIRIT = r"jack daniel|johnnie walker|jameson|absolut|smirnoff|bacardi|havana|chivas|ballantine|metaxa|hennessy|martini|aperol|campari|baileys|disaronno|jagermeister|vodca|whisk(e)?y|\brom\b|\bgin\b|coniac|tequila|lichior|palinca|tuica|rachiu|pelin|vermut|brandy"
CAT_RULES = [
    ("bazar", r"\blego\b|jucari|\bpuzzle\b|\bbarbie\b|hot wheels|play-?doh|\bminecraft\b|\bjoc(uri)?\b|\bpapusa\b|\bpapusi\b|baterii|\bbaterie\b|\bbec\b|becuri|prelungitor|\btigaie|\boala\b|cratita|\bcana\b|\bcani\b|pahare|farfurii|tacamuri|\bperna\b|\bperne\b|patura|lenjerie|sosete|ciorapi|pijama|tricou|ghiveci|\bplanta\b|\bbrad\b|globuri|ornament|ghirlanda|lumanari|caiet|\bpix\b|creioane|ghiozdan|rucsac|umbrela|aspirator|fier de calcat|\bceas\b|\bcasti\b|incarcator|\bcablu|tastatura|\bcort\b|bicicleta|\bminge\b|gantere"),
    ("animale", r"\b(pisici|pisica|pisoi|caini|caine|catei)\b|asternut|litiera"),
    ("sosuri", r"^condimente|\bcondimente pentru"),
    ("branza", r"grana padano|parmigiano|parmezan|mozzarella|gorgonzola|halloumi|\bfeta\b"),
    ("dulciuri", r"tiramisu|cheesecake|cutie muzicala"),
    ("paine", r"\bchifla\b|\bchifle\b"),
    ("bere", r"\bbere\b|" + BRANDS_BEER),
    ("vin", r"\bvin\b|\bvinuri\b|spumant|prosecco|sampanie|champagne|\bcramele\b|\bpurcari\b|\bcotnari\b|\bjidvei\b"),
    ("spirtoase", BRANDS_SPIRIT),
    ("detergent", r"detergent (de )?(rufe|lichid|capsule|automat)|capsule (de )?(spalat|rufe)|balsam de rufe|inalbitor|\bpersil\b|\bariel\b|\bperwoll\b|\blenor\b|praf de spalat|\bcoccolino\b"),
    ("vase", r"detergent (de )?vase|masina de vase|\bfairy\b|sare pentru masina|\bfinish\b|\bbureti\b|\bburete\b"),
    ("hartie", r"hartie (igienica|de bucatarie)|prosoape (de )?(hartie|bucatarie)|\bservetele\b(?! umede)|batiste|\bzewa\b|\bregina\b"),
    ("curatenie", r"detergent universal|pardoseli|pentru podele|dezinfectant|degresant|\bmr\.? proper\b|spray (pentru|de) (curatat|geam)|odorizant|insecticid|saci (de )?(gunoi|menajeri)|\bdomestos\b|\bclor\b|\bmanusi\b|\bmop\b|laveta|dedurizant|\bcalgon\b|\bsanytol\b|\bdac\b"),
    ("igiena", r"gel dus|pasta de dinti|periuta de dinti|apa de gura|ata dentara|sampon|gel de dus|\bsapun\b|deodorant|crema (hidratanta|de (fata|maini|corp|zi|noapte|ras))|lotiune|balsam de par|absorbante|tampoane|aparat de ras|spuma de ras|dischete|servetele umede|parfum|machiaj|\bruj\b|\boja\b|fond de ten|\bnivea\b|\bdove\b|\bgarnier\b|\bpalmolive\b|\bcolgate\b|\boral-b\b|\bsensodyne\b|\bgillette\b"),
    ("bebe", r"\bhipp\b|scutece|lapte praf|piure (pentru )?bebe|biberon|\bbebe\b|\bbaby\b|\bhuggies\b|\bpampers\b"),
    ("animale", r"hrana (pentru|de) (pisic|caini|caine)|nisip pentru pisici|\bpedigree\b|\bwhiskas\b|\bfelix\b|\bpurina\b|\bsheba\b|\bperfect fit\b|\bfriskies\b|\bmatisse\b|\bcatsan\b"),
    ("inghetata", r"inghetata|\bmagnum\b|\bcornetto\b|\bsandwich ice"),
    ("congelate", r"\bedenia\b|cartofi wedges|congelat|\bpizza\b|\bnuggets\b|\bpaneuri\b|\bsurgelat"),
    ("cafea", r"\bcafea\b|\bnescafe\b|\bespresso\b|\blavazza\b|\bjacobs\b|dolce gusto|nespresso|\bcappuccino\b|\bfrappe\b"),
    ("ceai", r"\bceai\b|\binfuzie\b"),
    ("apa", r"\bapa\b(?! de gura)|\bborsec\b|\bdorna\b|aqua carpatica|\bperla\b|izvorul alept|\bevian\b|\bvittel\b"),
    ("suc", r"\bpfanner\b|\bsuc\b|\bnectar\b|\blimonada\b|\bsmoothie\b|\bcappy\b|\btymbark\b|\bfuze\b"),
    ("racoritoare", r"0% alc|fara alcool|\bcola\b|\bpepsi\b|\bfanta\b|\bsprite\b|\bschweppes\b|\b7up\b|\bmirinda\b|racoritoare|energizant|energy|red bull|\bmonster\b|\bburn\b|ice tea|bautura (carbogazoasa|necarbogazoasa|izotonica|racoritoare)|\btonic\b|\blipton\b"),
    ("chipsuri", r"saratele|salatini|chipsuri|\bchips\b|\bpringles\b|\blay'?s\b|\bdoritos\b|\bcheetos\b|pufuleti|\bsticks\b|crackers|\btortilla\b|popcorn|covrigei|\bsnacks?\b"),
    ("nuci", r"\bnuci\b|\bnuca\b|\balune\b|migdale|\bcaju\b|fistic|\bseminte\b|stafide|fructe uscate|arahide|curmale|smochine"),
    ("biscuiti", r"strudel|biscuit|\boreo\b|napolitane|prajitur|\bcookies\b|\bchec\b|croissant|\bwafer|\brulada\b|\bgofre|fursecuri|\bsavarin|\bturta\b|cozonac|\bbaton\b|\bbatoane\b"),
    ("dulciuri", r"\btedi\b|\brahat\b|dropsuri|fasii fructe|\bveri beri\b|barcuta|\bmousse\b|\bgummi\b|\bgumi\b|\bjelly\b|ciocolata|bomboane|jeleuri|drajeuri|\bsnickers\b|\bmars\b|\bkinder\b|\bmilka\b|\bnutella\b|\bhalva\b|\bbounty\b|\btwix\b|guma de mestecat|\bmentos\b|acadele|crema de (alune|cacao)|\bbudinca\b"),
    ("miere", r"\bmiere\b|dulceata|\bgem\b|\bsirop\b|\bpekmez\b"),
    ("sosuri", r"\bbors\b|baza (pentru )?mancar|cub maggi|\bmaggi\b|secretul gustului|\bkotanyi\b|usturoi granulat|\bdelikat\b|\bfidea\b|\bmutti\b|pasta de rosii|pulpa de rosii|lapte de cocos|\bsos\b|ketchup|maioneza|mustar|pasta de tomate|pasata|rosii (decojite|taiate|cuburi|pasate)|bulion|zacusca|condiment|\bsare\b|\bpiper\b|\bboia\b|\bvegeta\b|\bknorr\b|\bsupa\b|\bciorba\b|\botet\b|dressing|\bzahar\b|\bfaina\b(?! de)|drojdie|\bamidon\b"),
    ("ulei", r"\bulei\b|\buntura\b|\bmargarina\b"),
    ("paste", r"\bpaste\b|spaghete|\bpenne\b|\bfusilli\b|macaroane|\btaitei\b|\borez\b|cus ?cus|\bbulgur\b|quinoa|mamaliga|\bmalai\b|\bgris\b|fasole boabe|\blinte\b|\bnaut\b|\bfaina\b"),
    ("cereale", r"cereale|musli|granola|\bfulgi\b|\bovaz\b|corn flakes|\bnesquik\b|\bchocapic\b|\bcini minis\b|\bcrunchy\b"),
    ("conserve", r"ananas bucati|\bcopti\b|home garden|pasta (vegetala|tartinabila|din)|conserva|\bton\b|sardine|porumb (dulce|conserva)|mazare (conserva|fina)|fasole (conserva|verde|rosie|boabe in)|muraturi|\bmasline\b|\bpate\b|\bcompot\b|\bgogosari\b|castraveti (murati|in)|\bdoza\b"),
    ("peste", r"\b(peste|somon|macrou|crap|pastrav|dorada|biban|hering|calamar|creveti|scrumbie|salau|icre)\b"),
    ("mezeluri", r"\b(salam|parizer|sunca|crenvurst|crenvursti|cremwurst|cabanos|bacon|pastrama|jumari|kaiser|mortadela|sunculita|toba|mezel|mezeluri|chorizo|prosciutto|lebar|sorici)\b|piept (de pui )?(afumat|fiert)"),
    ("pui", r"\b(pui|piept|pulpe|pulpa|aripi|aripioare|curcan|ciocanele|carne de pasare|ficat)\b"),
    ("carne", r"\b(porc|vita|ceafa|cotlet|muschi|ciolan|carne|mici|carnati|frigarui|coaste|antricot|costita|spata|slanina|jambon|tocatura|hamburger)\b"),
    ("oua", r"\boua\b|\bou\b"),
    ("unt", r"\bunt\b"),
    ("iaurt", r"\biaurt\b|\bskyr\b|\bdesert (lactat|din lapte)\b|\bmuller\b|\bdanone\b|\bactimel\b|grecesc|\bkefir\b|\bgriesh|\bzuzu\b|\bdorna\b"),
    ("branza", r"\bbranza\b|\bcascaval\b|telemea|mozzarella|parmezan|\bbrie\b|camembert|cottage|\bfeta\b|emmental|\bgouda\b|\bburduf\b|\burda\b|philadelphia|hochland|mascarpone|ricotta|bulgarasi|halloumi|cheddar"),
    ("lapte", r"\blapte\b|\bsmantana\b|\bfrisca\b|\bsana\b|lapte batut|\bcrema de lapte\b"),
    ("paine", r"\bpaine\b|\bfranzela\b|\bchifle\b|\bbaghete?\b|\blipie\b|\bpita\b|\bbrioche\b|\bpanettone\b|\bsimit\b|\bcovrig\b"),
    ("legume", r"\b(rosii|castraveti|ardei|cartofi|ceapa|usturoi|morcov|morcovi|varza|salata|spanac|broccoli|conopida|dovlecel|vinete|ciuperci|telina|patrunjel|marar|sfecla|legume|radacinoase|ridichi|mazare|loboda|rucola)\b"),
    ("fructe", r"\b(banane|banana|mere|pere|portocale|lamai|lamaie|clementine|mandarine|kiwi|struguri|capsuni|avocado|ananas|piersici|prune|cirese|visine|pepene|mango|rodie|grepfrut|fructe|afine|zmeura|nectarine|caise|lime)\b"),
]
CAT_RULES = [(k, re.compile(r)) for k, r in CAT_RULES]
PROC = re.compile(r"aroma|arome|\bgust\b|\bmousse\b|\bpiure\b|\bgel\b|detergent|\binstant\b|dropsuri|\bsuc\b|\bhipp\b")
HINTS = {"intretinerea casei": "curatenie", "ingrijire personala": "igiena", "petshop": "animale", "articole bebe": "bebe"}


def categorize(name, hint=None):
    n = norm(name)
    for key, rx in CAT_RULES:
        if rx.search(n):
            if key in ("fructe", "legume") and PROC.search(n):
                continue
            return key
    return hint


def deal(src, name, price, old=None, card=False, to=None, start=None, hint=None, note=None):
    """Any discounted product, for the 'shelves' section (not only recipe ingredients)."""
    name = re.sub(r"^\(vrac\) ?", "", re.sub(r"\s+", " ", name or "")).strip()[:160]
    if not name or not price or price <= 0:
        return None
    cat = categorize(name, hint)
    if not cat:
        return None
    d = {"id": src[0] + hashlib.sha1(f"{src}|{name}|{price}".encode()).hexdigest()[:8],
         "n": name, "p": round(price, 2), "cat": cat, "src": src}
    if old and old > price:
        d["o"] = round(old, 2)
    if card:
        d["c"] = 1
    if note:
        d["note"] = note
    if start and start > TODAY.isoformat():
        d["from"] = start
    d["to"] = to or (TODAY + dt.timedelta(days=7)).isoformat()
    return d


def trim_deals(deals, cap=150):
    seen = {}
    for d in deals:
        seen.setdefault((d["cat"], norm(d["n"]), d["p"]), d)
    by = {}
    for d in seen.values():
        by.setdefault(d["cat"], []).append(d)
    score = lambda d: -(1 - d["p"] / d["o"]) if d.get("o") else 0
    out = []
    for group in by.values():
        out += sorted(group, key=lambda d: (score(d), d["p"]))[:cap]
    return sorted(out, key=lambda d: (d["cat"], score(d), d["p"]))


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


def afg_items(text):
    until = re.search(r"valabil\w+ p[âa]n[ăa] la (\d{1,2}) (\w+)", text, re.I)
    to = ro_date(until[1], until[2]) if until else None
    pattern = (r"\n([^\n]+?)\s*\n+\s*PREȚ\s*\n\s*ÎNTREG\s*\n+\s*(\d+)\s*LEI\s*(\d{2})\s*\n+"
               r"\s*PREȚ CU\s*\n\s*ACT FOR GOOD\s*\n+\s*(\d+)\s*\n+\s*LEI\s*(\d{2})")
    for m in re.finditer(pattern, "\n" + text):
        yield (m[1], float(f"{m[4]}.{m[5]}"), float(f"{m[2]}.{m[3]}"), to)


def parse_actforgood(text):
    for n, p, o, to in afg_items(text):
        yield offer("c-afg", n, p, old=o, card=True, to=to)


def weekly_items(cards, text):
    period = re.search(r"(\d{1,2})(?: +([A-Za-z]+))? *- *(\d{1,2}) +(" + "|".join(MONTHS) + ")", text, re.I)
    to = ro_date(period[3], period[4]) if period else None
    for c in cards:
        body = re.split(r"\+\s*0\.50|Garan", c["text"])[0]
        prices = [float(f"{a}.{b}") for a, b in re.findall(r"(\d+)\s*\n\s*(\d{2}) ?LEI", body)]
        if not prices:
            continue
        has_card = "ACT FOR GOOD" in body.upper()
        old = prices[0] if len(prices) > 1 else None
        yield (c["title"], prices[-1], old, has_card and len(prices) > 1, to)


def parse_weekly(cards, text):
    for t, p, o, c, to in weekly_items(cards, text):
        yield offer("c-week", t, p, old=o, card=c, to=to)


def load_more(page, rounds=60):
    """Press 'Vezi mai multe produse' until the list stops growing."""
    stuck = 0
    for _ in range(rounds):
        button = page.get_by_role("button", name="Vezi mai multe produse")
        if not button.count():
            break
        before = page.locator(".product").count()
        try:
            button.first.click(timeout=5000)
        except Exception:
            break
        page.wait_for_timeout(1500)
        stuck = stuck + 1 if page.locator(".product").count() == before else 0
        if stuck >= 2:
            break


def carrefour(page):
    def act_for_good():
        load(page, "https://carrefour.ro/corporate/actforgood")
        scroll(page, 4)
        items = list(afg_items(page.inner_text("body")))
        if not items:
            raise Blocked("Act for Good page has no readable prices")
        return ([offer("c-afg", n, p, old=o, card=True, to=to) for n, p, o, to in items]
                + [deal("c-afg", n, p, old=o, card=True, to=to) for n, p, o, to in items])

    def weekly():
        base = "https://carrefour.ro/campanii/oferte-saptamanale"
        load(page, base + "?l1Category=bacanie-lichide", ".product .product_title")
        tabs = page.eval_on_selector_all("li.nav-categories_item", "els => els.map(e => e.getAttribute('data-name'))")
        out, last_to = [], None
        for name in tabs:
            try:
                page.locator(f'li.nav-categories_item[data-name="{name}"] button').first.click()
                page.wait_for_timeout(3500)
                page.wait_for_selector(".product .product_title", timeout=20000)
                load_more(page)
                cards = page.eval_on_selector_all(".product", """els => els.map(e => ({
                    title: e.querySelector('.product_title')?.innerText || '', text: e.innerText }))""")
                items = list(weekly_items(cards, page.inner_text("body")))
                print(f"   carrefour tab {name}: {len(cards)} cards, {len(items)} with price")
                hint = HINTS.get(norm(name))
                for t, p, o, c, to in items:
                    last_to = to or last_to
                    out += [offer("c-week", t, p, old=o, card=c, to=to), deal("c-week", t, p, old=o, card=c, to=to or last_to, hint=hint)]
            except Exception as error:
                print(f"   carrefour tab {name} failed: {str(error).splitlines()[0][:150]}")
        if not out:
            raise Blocked("Carrefour weekly offers: nothing readable")
        return out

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


def kaufland_deals(tiles, headings, src):
    ranges = Counter()
    for h in headings:
        m = re.search(r"(\d{2})\.(\d{2})\.(\d{4}) *[-–] *(\d{2})\.(\d{2})\.(\d{4})", h)
        if m:
            ranges[(f"{m[3]}-{m[2]}-{m[1]}", f"{m[6]}-{m[5]}-{m[4]}")] += 1
    start, to = ranges.most_common(1)[0][0] if ranges else (None, None)
    for t in tiles:
        name = f"{t['title']} {t['sub']}".replace("\n", " ")
        yield deal(src, name, money(t["price"]), old=money(t["old"]), card=t["card"], to=to, start=start)


def kaufland(page):
    def week(which, src):
        def run():
            load(page, f"https://www.kaufland.ro/oferte/prezentare-generala-oferte.html?kloffer-week={which}", ".k-product-tile")
            scroll(page, 14)
            tiles = page.eval_on_selector_all(".k-product-tile", """els => els.map(e => {
                const q = s => e.querySelector(s)?.innerText || '';
                const tag = e.querySelector('.k-price-tag');
                return { title: q('.k-product-tile__title'), sub: q('.k-product-tile__subtitle'),
                  unit: q('.k-product-tile__unit-price'),
                  price: tag?.querySelector(':scope > .k-price-tag__price')?.innerText || '',
                  old: q('.k-price-tag__old-price-line-through'),
                  card: !!tag?.classList.contains('k-price-tag--xtra') }; })""")
            headings = page.eval_on_selector_all("h2,h3", "els => els.map(e => e.innerText)")
            return list(parse_kaufland(tiles, headings, src)) + list(kaufland_deals(tiles, headings, src))
        return run

    return {"k-now": week("current", "k-now"), "k-next": week("next", "k-next")}

# ---------------------------------------------------------------- Lidl
# Category pages (/h/...) list every product with its price, old price, Lidl Plus
# price and the dates it is in stores (also next week's). robots.txt only forbids
# /q/search, /cc.js and paths starting with a digit.

LIDL_PAGES = [
    ("fructe-si-legume/h10071012", "legume"), ("carne-proaspata/h10095752", "carne"),
    ("peste-si-fructe-de-mare/h10071050", "peste"), ("lactate-branzeturi-si-oua/h10095761", "iaurt"),
    ("brutarie/h10096086", "paine"), ("bacanie/h10096095", "conserve"),
    ("uleiuri-condimente-si-sosuri/h10096110", "sosuri"), ("alimente-gata-preparate/h10071020", "conserve"),
    ("cereale-si-produse-tartinabile/h10096153", "cereale"), ("dulciuri-si-gustari/h10096205", "dulciuri"),
    ("bauturi/h10071022", "suc"), ("cafea-ceai-si-cacao/h10071683", "cafea"),
    ("vin-bere-si-bauturi-spirtoase/h10096268", "vin"), ("ingrijire-si-infrumusetare/h10096275", "igiena"),
    ("alimente-pentru-animale-de-companie/h10071025", "animale"), ("alimente-congelate-alimente-congelate/h10071049", "congelate"),
    ("articole-pentru-caini/h10104080", "animale"), ("produse-pentru-pisici/h10103149", "animale"),
    ("bucatarie-si-sala-de-mese/h10067556", "bazar"), ("jucarii/h10067573", "bazar"),
    ("decoratiuni/h10067559", "bazar"),
    ("iluminat/h10067561", "bazar"), ("birou/h10067555", "bazar"), ("scoala-si-creatie/h10067577", "bazar"),
    ("flori-si-plante/h10071024", "bazar"),
]
LIDL_TILE = ".product-grid-box"
LIDL_JS = r"""() => [...document.querySelectorAll(".product-grid-box")].map(e => {
    let imp = {}; try { imp = JSON.parse(decodeURIComponent(e.getAttribute('data-gridbox-impression') || '{}')); } catch (_) {}
    const text = e.innerText.replace(/\s+/g, ' ').trim();
    return { id: String(imp.id || text.slice(0, 60)), brand: imp.brand || '', name: imp.name || '', text }; })"""


def ro_num(s):
    return float(s.replace(".", "").replace(",", ".")) if "," in s else float(s)


def lidl_dates(text):
    m = re.search(r"între (\d\d)\.(\d\d)\. ?[-–] ?(\d\d)\.(\d\d)\.", text)
    if not m:
        return None, None
    year = TODAY.year
    start = dt.date(year, int(m[2]), int(m[1]))
    end = dt.date(year, int(m[4]), int(m[3]))
    if end < start:
        end = end.replace(year=year + 1)
    if (TODAY - end).days > 180:  # the list shows January dates in December
        start, end = start.replace(year=year + 1), end.replace(year=year + 1)
    return start.isoformat(), end.isoformat()


def parse_lidl(t, hint=None, src="l-offers"):
    """One Lidl product tile -> (deal, offer). Either may be None."""
    text = t["text"]
    m = re.search(r"pentru (\d+(?:\.\d+)?) RON", text)
    price = float(m[1]) if m else None
    if not price:
        return None, None
    name = f"{t['brand']} {t['name']}".strip() if t["name"] else re.split(r" pentru \d", text)[0]
    if t["brand"] and t["name"].lower().startswith(t["brand"].lower()):
        name = t["name"]
    old = card = note = None
    card = "cu Lidl Plus" in text
    m = re.search(r"([\d.,]+) ?Lei -(\d+)% ?([\d.,]+) ?Lei", text)
    if m:
        old = ro_num(m[1])
    else:
        m = re.search(r"Fără Lidl Plus ([\d.,]+) lei", text)
        if m:
            old = ro_num(m[1])
    if card and re.search(r"Lidl Plus \d\+\d", text):
        note = re.search(r"Lidl Plus (\d\+\d)", text)[1] + " cu Lidl Plus"
    name = re.sub(r"\s*\bîn magazin\b", "", re.sub(r"^[-–]\s+", "", name), flags=re.I).strip()
    pr = f"{price:.2f}".replace(".", ",")
    m = re.search(re.escape(pr) + r" ?Lei\**(.*?)(?: în magazin|$)", text, flags=re.I)
    size = ""
    if m:
        size = re.split(r"\s*/?\s*(?:1|100) ?(?:kg|l|g|ml|buc\.?|rol[ăa])\s*=|\s*Fără Lidl", m[1], flags=re.I)[0].strip(" /")
    if size and norm(size).replace(" ", "") in norm(name).replace(" ", ""):
        size = ""
    full = re.sub(r"\s+", " ", f"{name} {size}").strip()
    start, to = lidl_dates(text)
    d = deal(src, full, price, old=old, card=card, to=to, start=start, hint=hint, note=note)
    bare = re.sub(r"\s+", " ", f"{t['name']} {size}").strip() if t["name"] else full
    key = classify(full) or classify(bare)  # rules match the start of the name, brands come first on Lidl
    o = offer(src, full, price, old=old, card=card, to=to, start=start, note=note, key=key) if key else None
    return d, o


def lidl_declared(page):
    m = re.search(r"produse afișate\s+(\d+)\s*/\s*(\d+)", page.inner_text("body"))
    return int(m[2]) if m else None


def lidl_collect(page, seconds=150):
    """The list only keeps the tiles near the screen, so read it while scrolling.
    Several passes until every product the page announces has been read."""
    seen, t0 = {}, time.time()
    for _ in range(3):
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(600)
        still = 0
        while time.time() - t0 < seconds and still < 8:
            before = len(seen)
            for t in page.evaluate(LIDL_JS):
                seen.setdefault(t["id"], t)
            try:
                button = page.locator("button:has-text('Afișează mai mult')").first
                if button.is_visible(timeout=300):
                    button.click()
                    page.wait_for_timeout(1500)
            except Exception:
                pass
            page.mouse.wheel(0, 600)
            page.wait_for_timeout(450)
            still = still + 1 if len(seen) == before else 0
        for t in page.evaluate(LIDL_JS):
            seen.setdefault(t["id"], t)
        declared = lidl_declared(page)
        if declared is None or len(seen) >= declared:
            break
    return list(seen.values()), lidl_declared(page)


def lidl(page):
    started = time.time()

    def one(slug, hint):
        def run():
            if time.time() - started > 14 * 60:
                raise Blocked("time budget used up, keeping the old data")
            try:
                load(page, f"https://www.lidl.ro/h/{slug}", LIDL_TILE)
            except Blocked:
                if hint == "bazar":  # a non-food page may simply be empty this week
                    print(f"   lidl {slug.split('/')[0]}: empty")
                    return []
                raise
            try:
                page.click("#onetrust-reject-all-handler", timeout=2500)
            except Exception:
                pass
            tiles, declared = lidl_collect(page)
            src = "l-" + slug.split("/")[0][:24]
            out = []
            for t in tiles:
                d, o = parse_lidl(t, hint, src)
                out += [d, o]
            print(f"   lidl {slug.split('/')[0]}: {len(tiles)} tiles of {declared} declared")
            if declared and len(tiles) < declared * 0.9:
                print(f"::warning::lidl {slug.split('/')[0]}: read {len(tiles)} of {declared} products")
            return out
        return run

    return {"l-" + slug.split("/")[0][:24]: one(slug, hint) for slug, hint in LIDL_PAGES}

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


MEGA_SUBS = {"Lactate-si-oua/c/002": ["Lactate-si-oua/Lapte-proaspat/c/002001", "Lactate-si-oua/Branzeturi/c/002002",
             "Lactate-si-oua/Iaurt-sana-si-smantana/c/002003", "Lactate-si-oua/Unt-si-margarina/c/002004",
             "Lactate-si-oua/Oua/c/002005"]}
MEGA_ROOTS = [("Fructe-si-legume-proaspete/c/001", None), ("Lactate-si-oua/c/002", None),
              ("Mezeluri-carne-si-ready-meal/c/003", None), ("Produse-congelate/c/004", None),
              ("Paine-cafea-cereale-si-mic-dejun/c/005", None), ("Dulciuri-si-snacks/c/006", None),
              ("Ingrediente-culinare/c/007", None), ("Apa-si-sucuri/c/008", None),
              ("Bauturi-si-tutun/c/009", None), ("Natural-and-sanatos/c/010", None),
              ("Mama-si-ingrijire-copil/c/011", "bebe"), ("Cosmetice-si-ingrijire-personala/c/012", "igiena"),
              ("Curatenie-si-nealimentare/c/013", "curatenie"), ("Animale-de-companie/c/014", "animale")]
OFFERS_Q = "q=%3Arelevance%3Aoffers%3Atrue&sort=relevance"
BLOCKS_JS = """els => els.map(e => {
    const q = s => e.querySelector('[data-testid="' + s + '"]')?.innerText || '';
    return { brand: q('product-brand'), name: q('product-name'), price: q('product-block-price'),
      old: q('product-block-old-price'), unit: q('product-block-price-per-unit'),
      extra: q('product-block-supplementary-price'), tags: q('tag-promo') || e.innerText }; })"""


def mega_deal(b, hint):
    price = int(re.sub(r"\D", "", b["price"]) or 0) / 100
    old = int(re.sub(r"\D", "", b["old"]) or 0) / 100 or None
    name = f"{b['brand']} {b['name']}".strip()
    unit = norm(b["unit"]).replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?) ?lei ?/ ?kg", unit)
    if "+/-" in b["extra"] and m:  # sold by weight: show the price per kg
        price, old, name = float(m[1]), None, name + " (pret la kg)"
    note = None
    multi = re.search(r"(connect\s*-\s*\d+\s*%\s*la al \w+|\d\s*\+\s*\d\s*\w*|de la \d+ buc[^\n]*)", b["tags"], re.I)
    card = re.search(r"CONNECT\s*-\s*(\d+)\s*%", b["tags"], re.I)
    if multi:
        k = re.search(r"-\s*(\d+)\s*%\s*la al (\d+)", multi[1], re.I)
        note, card = (f"al {k[2]}-lea -{k[1]}%" if k else re.sub(r"\s+", " ", multi[1]).strip()[:40]), None
    elif card and not old:
        old, price = price, round(price * (100 - int(card[1])) / 100, 2)
    if not old and not note:
        return None
    return deal("m-deals", name, price, old=old, card=bool(card), hint=hint, note=note)


def mega_deals(page):
    started, found, failed = time.monotonic(), [], 0

    def crawl(path, hint, filtered=True):
        nonlocal failed
        got, first = [], None
        for n in range(1, 13):
            if time.monotonic() - started > 25 * 60:
                print("   mega deals: time budget used, stopping")
                break
            url = f"https://www.mega-image.ro/{path}?" + (OFFERS_Q if filtered else "") + (f"&pageNumber={n}" if n > 1 else "")
            try:
                load(page, url, '[data-testid="product-block"]')
                scroll(page, 4)
                blocks = page.eval_on_selector_all('[data-testid="product-block"]', BLOCKS_JS)
            except Exception as error:
                if n == 1:
                    failed += 1
                break
            sig = (blocks[0]["name"], blocks[0]["price"]) if blocks else None
            if not blocks or sig == first:
                break
            first = first or sig
            got += blocks
            if len(blocks) < 20:
                break
            page.wait_for_timeout(2000)
        return got

    for path, hint in MEGA_ROOTS:
        blocks = crawl(path, hint)
        if not blocks:  # the filter may not exist on this level: use the sub-categories instead
            try:
                load(page, "https://www.mega-image.ro/" + path, '[data-testid="product-block"]')
                subs = page.eval_on_selector_all('a[href*="/c/"]', "e => [...new Set(e.map(x => x.getAttribute('href').split('?')[0]))]")
                subs = [h.strip("/") for h in subs if re.fullmatch(r"/[^/]+/[^/]+/c/\d{6}", h) and h.strip("/").startswith(path.split("/")[0])]
            except Exception:
                subs = []
            subs = MEGA_SUBS.get(path) or subs
            print(f"   mega {path}: no offers at top level, trying {len(subs)} sub-categories")
            for sub in subs[:12]:
                blocks += crawl(sub, hint)
        print(f"   mega {path}: {len(blocks)} discounted products")
        for b in blocks:
            found += [mega_deal(b, hint)] + list(parse_mega([b]))
        page.wait_for_timeout(2000)
    if failed > len(MEGA_ROOTS) // 2:
        raise Blocked(f"{failed} of {len(MEGA_ROOTS)} Mega categories failed")
    return found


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
                found += list(parse_mega(blocks)) + [mega_deal(b, None) for b in blocks]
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

    return {"m-cat": categories, "m-deals": lambda: mega_deals(page)}

# ---------------------------------------------------------------- merge

def day_label(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {SHORT[d.month - 1]}"


def describe(key, offers, deals=()):
    if key == "lidl":
        ends = Counter(x["to"] for x in list(offers) + list(deals) if not x.get("from") and x.get("to"))
        return "Oferte Lidl" + (f" până pe {day_label(ends.most_common(1)[0][0])}" if ends else "") + " · prețuri cu Lidl Plus"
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


HOSTS = {"carrefour": "carrefour.ro", "kaufland": "kaufland.ro", "mega": "mega-image.ro", "lidl": "lidl.ro"}


def guard(route, host):
    """No images; and never fetch from the store's own site anything robots.txt forbids."""
    r = route.request
    if re.search(r"\.(png|jpe?g|webp|gif|woff2?|mp4)(\?.*)?$", r.url):
        return route.abort()
    if r.resource_type in ("xhr", "fetch", "document") and urllib.parse.urlsplit(r.url).netloc.endswith(host):
        try:
            ok = allowed(r.url)
        except Exception:
            ok = True
        if not ok:
            print("   skipped (robots.txt):", r.url[:110])
            return route.abort()
    route.continue_()


def make_guard(host):
    return lambda route: guard(route, host)


def merge_deals(store, fresh, ok_sources):
    today = TODAY.isoformat()
    if len(ok_sources) < len(store["_sources"]):
        seen = {(d["cat"], norm(d["n"])) for d in fresh}
        fresh += [d for d in store.get("deals", []) if d.get("src") not in ok_sources
                  and d.get("to", today) >= today and (d["cat"], norm(d["n"])) not in seen]
    return fresh


def main():
    from playwright.sync_api import sync_playwright

    data = json.loads(DATA.read_text(encoding="utf-8"))
    refreshed, report = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        agent = browser.new_page().evaluate("navigator.userAgent")  # not disguised
        for key, factory in (("carrefour", carrefour), ("kaufland", kaufland), ("mega", mega), ("lidl", lidl)):
            context = browser.new_context(user_agent=f"{agent} {BOT}", locale="ro-RO",
                                          viewport={"width": 1280, "height": 900})
            context.route("**/*", make_guard(HOSTS[key]))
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
            fresh_deals = [o for o in fresh if "cat" in o]
            fresh = [o for o in fresh if "k" in o]
            store.setdefault("deals", [])
            deals = trim_deals(merge_deals(store, fresh_deals, ok)) if ok else []
            offers = trim(merge(key, store, fresh, ok)) if ok else []
            del store["_sources"]
            if len(offers) >= MIN_OFFERS[key]:
                store["offers"] = offers
                if deals:
                    store["deals"] = deals
                store["updated"] = TODAY.isoformat()
                store["info"] = describe(key, offers, deals)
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
                f"{json.dumps(f)}:{json.dumps(v, ensure_ascii=False)}" for f, v in s.items() if f not in ("offers", "deals"))
            + ',"offers":[\n' + ",\n".join(json.dumps(o, ensure_ascii=False, separators=(",", ":")) for o in s["offers"])
            + '\n],"deals":[\n' + ",\n".join(json.dumps(o, ensure_ascii=False, separators=(",", ":")) for o in s.get("deals", []))
            + "\n]}" for k, s in data["stores"].items())
        DATA.write_text('{\n"updated":' + json.dumps(data["updated"]) + ',\n"stores":{\n' + rows + "\n}\n}\n",
                        encoding="utf-8")
    summary = "## Prețuri\n| Magazin | Stare | Produse |\n|---|---|---|\n" + "\n".join(report)
    print(summary)
    if (path := __import__("os").environ.get("GITHUB_STEP_SUMMARY")):
        Path(path).write_text(summary, encoding="utf-8")
    if len(refreshed) < len(MIN_OFFERS):
        Path("failed.flag").write_text(",".join(sorted(set(MIN_OFFERS) - set(refreshed))))


if __name__ == "__main__":
    sys.exit(main())
