"""Offline checks with text copied from the store pages. Run: python scraper/test_parsers.py"""
import update as u

# names -> ingredient
cases = {
    "Pulpe superioare de pui, dezosate, Copioso, per 100g": "pui_pulpe_dez",
    "Pulpe superioare cu os fără antibiotice, Puiul de Crăiești per 100g": "pui_pulpe",
    "Pulpe inferioare de pui, cu os si piele": "pui_pulpe",
    "Piept de pui dezosat": "pui_piept",
    "Ficat de pui Frangosul 500g": "ficat",
    "Trunchi de macrou 0% glazură": "macrou",
    "Iaurt grecesc autentic 1kg": "iaurt",
    "Cartofi dulci per kg, calitatea I": "cartofi_dulci",
    "Pulpă de roșii cu busuioc Cirio 400g": "rosii",
    "Lapte UHT 1.5% grăsime Carrefour Bio 1L": "lapte",
    "Parizer cu piept de pui 100gr": None,
    "Ulei pentru barbă Carrefour Men 50ml": None,
    "Smântână din lapte de vacă Artesana 320g": None,
    "Ferma de pui, LEGO Minecraft": None,
    "Chips de cartofi cu sare la doză Dozz 60g": None,
    "Pizza cu șuncă Edenia 410g": None,
    "Salata de ton Rio Mare 160g": None,
    "Paste din orez Shan Shi 250g": None,
    "Pulpă de pui superioară Refrigerată tavă": "pui_pulpe",
    "Brânză Emmental": "cascaval",
    "Iaurt 2.5% grasime 900g": None,
    "Orez mexican 450 g": None,
}
for name, want in cases.items():
    assert u.classify(name) == want, (name, u.classify(name), want)

afg = ("Ofertă valabilă până la 31 decembrie 2026, în limita stocului.\n-15%\n"
       "Ficat de pui Frangosul 500g\n\nPREȚ\nÎNTREG\n\n7LEI69\n\nPREȚ CU\nACT FOR GOOD\n\n6\n\nLEI 49\n")
o = [x for x in u.parse_actforgood(afg) if x][0]
assert (o["k"], o["g"], o["p"], o["o"], o["c"], o["to"]) == ("ficat", 500, 6.49, 7.69, 1, "2026-12-31"), o

cards = [{"title": "Orez Romanesc 1 kg Riso Scotti", "text": "- 20 %\nOrez Romanesc 1 kg Riso Scotti\n9\n49 LEI\n7\n59 LEI\nCOMANDA ONLINE"}]
o = list(u.parse_weekly(cards, "2 - 15 Decembrie"))[0]
assert (o["g"], o["p"], o["o"], o["to"]) == (1000, 7.59, 9.49, "2026-12-15") and "c" not in o, o

tiles = [{"title": "Kolios", "sub": "Iaurt grecesc autentic\n1kg", "unit": "1 kg", "price": "15,99 ", "old": "28,99", "card": False},
         {"title": "REGALINA", "sub": "Ouă L cod 2\n15 buc", "unit": "Produs montan", "price": "17,99", "old": "", "card": True}]
a, b = u.parse_kaufland(tiles, ["Vinuri 09.12.2026 - 15.12.2026"], "k-next")
assert (a["g"], a["p"], a["o"], a["to"]) == (1000, 15.99, 28.99, "2026-12-15"), a
assert (b["k"], b["g"], b["c"]) == ("oua", 825, 1), b

tiles = [{"title": "Regalina ouă", "sub": "cofrag 20 buc", "unit": "cod 2", "price": "22,99", "old": "", "card": False},
         {"title": "Muller Milch Protein", "sub": "26g proteină si banane 400 ml", "unit": "400 ml", "price": "7,99", "old": "", "card": False}]
a, b = u.parse_kaufland(tiles, [], "k-next")
assert (a["k"], a["g"]) == ("oua", 1100) and (b["k"], b["g"]) == ("iaurt", 400), (a, b)

blocks = [{"brand": "MEGA ", "name": "Piept de pui dezosat", "price": "3059Lei", "old": "", "unit": "33,99 Lei/kg", "extra": "+/- 0.900 Kg", "tags": ""},
          {"brand": "Cirio ", "name": "Rosii decojite 400g", "price": "8\n99\nLei", "old": "", "unit": "22.48 Lei/Kg", "extra": "", "tags": "CONNECT -30%"}]
a, b = u.parse_mega(blocks)
assert (a["g"], a["p"], a["w"]) == (1000, 33.99, 1), a
assert (b["g"], b["p"], b["o"], b["c"]) == (400, 6.29, 8.99, 1), b
second = [{"brand": "Delaco ", "name": "Cascaval 350g", "price": "2259Lei", "old": "", "unit": "64.54 Lei/Kg", "extra": "", "tags": "CONNECT -70% la al 2-lea"}]
a = list(u.parse_mega(second))[0]
assert (a["p"], "c" in a) == (22.59, False), a
print("toate verificările au trecut")

# categories and deals
cats = {"Iaurt bio cu căpșuni Olympus 125g": "iaurt", "Chipsuri cu sare Lay's 140g": "chipsuri", "Salam de pui Sibiu 200g": "mezeluri",
        "Piept de pui dezosat": "pui", "Bere Ursus Premium 0,5 l": "bere", "Detergent de vase Fairy 900 ml": "vase",
        "Hârtie igienică Regina 8 role": "hartie", "Cola fără zahăr 2 l": "racoritoare", "Suc de portocale 100% 1 l": "suc",
        "Ciocolată cu lapte Milka 100g": "dulciuri", "Paste penne 500g": "paste", "Pizza congelată Dr. Oetker": "congelate"}
for name, want in cats.items():
    assert u.categorize(name) == want, (name, u.categorize(name), want)
assert u.categorize("Bormaşină electrică") is None and u.categorize("Bormaşină", "curatenie") == "curatenie"
d = u.deal("c-week", "Iaurt bio cu căpșuni Olympus 125g", 2.5, old=3.5, card=True, to="2026-12-15")
assert (d["cat"], d["p"], d["o"], d["c"]) == ("iaurt", 2.5, 3.5, 1), d
assert len(u.trim_deals([d] * 5)) == 1
print("categorii ok")

# categorii: nealimentare si cazuri care au iesit gresit
for n, want in [("Ferma de pui, LEGO Minecraft", "bazar"), ("Vin Rosu El Castilla Garnacha 0.75L", "vin"),
                ("Asternut tofu pentru pisici cu aroma de lapte", "animale"), ("Pulpa de rosii Cirio 400 g", "sosuri"),
                ("Yummi Gummi Capsuni 70G", "dulciuri"), ("Pasta vegetala Bucegi cu ciuperci 200 g", "conserve"),
                ("Lapte de cocos Blue Dragon, 400ml", "sosuri"), ("Gaturi de curcan ecologic Topoloveni per 100g", "pui"),
                ("Set x 6 pahare vin Silhouette", "bazar")]:
    assert u.categorize(n) == want, (n, u.categorize(n), want)
print("categorii 2 ok")

for n, want in [("Rahat cu aroma de fructe Feleacul 500g", "dulciuri"), ("Hipp Hippis Piure mar, mango, piersica, 100 g", "bebe"),
                ("Bors Maggi cu gust de legume, 200g", "sosuri"), ("Detergent universal Igienol pentru pardoseli, cu lamaie, 1L", "curatenie"),
                ("Lamai netratate 500g calitatea I", "fructe"), ("Clementine cu frunze calitatea I", "fructe"),
                ("Mix de legume Carrefour La Piata 600g", "legume"), ("Pfanner portocale rosii 40% 2L", "suc"),
                ("Ananas bucati Giana 565g", "conserve")]:
    assert u.categorize(n) == want, (n, u.categorize(n), want)
print("categorii 3 ok")
