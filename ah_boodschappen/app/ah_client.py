"""Koppeling met Albert Heijn.

Twee implementaties met dezelfde methodes:
- DemoClient: nepdata, werkt overal, voor testen van de flow.
- RealClient: onofficiele AH mobiele API (api.ah.nl). AH heeft geen publieke API.
  Endpoints hieronder komen uit open-source projecten die de AH-app nabootsen.
  Ze zijn NIET door mij getest (vanuit de bouwomgeving was AH niet bereikbaar).
  Alles wat onzeker is staat gemarkeerd met VERIFY. Gaat een call mis, dan
  krijg je een duidelijke foutmelding in de app, niet een stille fout.

Gedeelde datavormen (dicts):
  product: {id, title, price, unit, category, vegetarian}
  order:   {date: "YYYY-MM-DD", items: [{product: product, quantity: int}]}
  recipe:  {id, title, active_minutes, oven_minutes, servings, vegan, image,
            ingredients: [{name, quantity_text, vegan}]}
  slot:    {id, date, start, end, fee}
"""
from __future__ import annotations

import gzip
import html
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path

# Op de Beelink werkt IPv6 naar buiten niet goed: elke verbinding wachtte eerst op een
# IPv6-timeout. Alleen IPv4 gebruiken maakt AH-calls snel en betrouwbaar.
import socket as _socket
_orig_getaddrinfo = _socket.getaddrinfo


def _ipv4_first(host, port, family=0, type=0, proto=0, flags=0):
    res = _orig_getaddrinfo(host, port, family, type, proto, flags)
    v4 = [r for r in res if r[0] == _socket.AF_INET]
    return v4 or res


_socket.getaddrinfo = _ipv4_first

DATA_DIR = Path(os.environ.get("AH_DATA_DIR") or Path(__file__).resolve().parent.parent / "data")
TOKEN_FILE = DATA_DIR / "tokens.json"


class AHError(RuntimeError):
    pass


# --------------------------------------------------------------------------- demo

_DEMO_PRODUCTS = [
    (1, "AH Halfvolle melk 1,5L", 1.39, "Zuivel"),
    (2, "AH Volkoren brood heel", 2.29, "Brood"),
    (3, "AH Bananen 5 stuks", 1.49, "Groente en fruit"),
    (4, "AH Jong belegen kaas plakken", 3.49, "Kaas"),
    (5, "AH Griekse yoghurt", 1.99, "Zuivel"),
    (6, "Alpro Haverdrink", 2.29, "Zuivel en plantaardig"),
    (7, "AH Eieren scharrel 10 st", 3.29, "Eieren"),
    (8, "AH Appels Elstar 1kg", 2.49, "Groente en fruit"),
    (9, "AH Koffiebonen", 6.99, "Koffie"),
    (10, "AH Pindakaas", 2.79, "Beleg"),
    (11, "AH Hummus naturel", 1.89, "Beleg"),
    (12, "AH Wc-papier 8 rollen", 4.99, "Huishouden"),
    (13, "AH Tomaten trostomaten", 1.99, "Groente en fruit"),
    (14, "AH Komkommer", 0.89, "Groente en fruit"),
    (15, "Ben & Jerry's Cookie Dough", 5.49, "Diepvries"),
]
_DEMO_INGREDIENT_PRODUCTS = {
    "kikkererwten": (101, "AH Kikkererwten 400g", 0.99, "Conserven"),
    "kokosmelk": (102, "AH Kokosmelk 400ml", 1.49, "Wereldkeuken"),
    "spinazie": (103, "AH Spinazie 300g", 1.79, "Groente en fruit"),
    "ui": (104, "AH Uien 1kg", 1.19, "Groente en fruit"),
    "knoflook": (105, "AH Knoflook", 0.79, "Groente en fruit"),
    "rijst": (106, "AH Basmatirijst 1kg", 2.49, "Pasta en rijst"),
    "pasta": (107, "AH Penne 500g", 1.19, "Pasta en rijst"),
    "tomatenblokjes": (108, "AH Tomatenblokjes 400g", 0.79, "Conserven"),
    "feta": (109, "AH Fetakaas 200g", 2.19, "Kaas"),
    "parmezaan": (110, "AH Parmigiano Reggiano 100g", 3.29, "Kaas"),
    "tofu": (111, "AH Tofu naturel 375g", 2.29, "Vegetarisch"),
    "broccoli": (112, "AH Broccoli", 1.49, "Groente en fruit"),
    "zoete aardappel": (113, "AH Zoete aardappel 1kg", 2.99, "Groente en fruit"),
    "zwarte bonen": (114, "AH Zwarte bonen 400g", 0.99, "Conserven"),
    "tortilla": (115, "AH Tortilla wraps 8 st", 1.89, "Wereldkeuken"),
    "avocado": (116, "AH Avocado 2 st", 2.49, "Groente en fruit"),
    "linzen": (117, "AH Rode linzen 400g", 1.69, "Pasta en rijst"),
    "paprika": (118, "AH Paprika rood 3 st", 2.29, "Groente en fruit"),
    "courgette": (119, "AH Courgette", 0.99, "Groente en fruit"),
    "noedels": (120, "AH Mie noedels", 1.39, "Wereldkeuken"),
    "pindasaus": (121, "AH Satesaus", 1.99, "Wereldkeuken"),
    "gember": (122, "AH Gember", 0.69, "Groente en fruit"),
    "limoen": (123, "AH Limoen", 0.49, "Groente en fruit"),
    "mozzarella": (124, "AH Mozzarella", 1.29, "Kaas"),
    "tomaten": (13, "AH Tomaten trostomaten", 1.99, "Groente en fruit"),
}


def _r(rid, title, active, oven, vegan, ingredients):
    return {
        "id": rid, "title": title, "active_minutes": active, "oven_minutes": oven,
        "servings": 2, "vegan": vegan, "image": "",
        "ingredients": [{"name": n, "quantity_text": q, "vegan": v} for n, q, v in ingredients],
    }


_DEMO_RECIPES = [
    _r(1001, "Kikkererwtencurry met spinazie", 25, 0, True, [
        ("kikkererwten", "1 blik", True), ("kokosmelk", "1 blik", True), ("spinazie", "300 g", True),
        ("ui", "1", True), ("knoflook", "2 tenen", True), ("kerriepoeder", "2 el", True),
        ("rijst", "200 g", True), ("zout", "snuf", True)]),
    _r(1002, "Pasta met tomaat en feta uit de oven", 10, 25, False, [
        ("pasta", "300 g", True), ("tomaten", "500 g", True), ("feta", "200 g", False),
        ("knoflook", "2 tenen", True), ("olijfolie", "3 el", True)]),
    _r(1003, "Zoete-aardappeltaco's met zwarte bonen", 20, 25, True, [
        ("zoete aardappel", "500 g", True), ("zwarte bonen", "1 blik", True), ("tortilla", "6", True),
        ("avocado", "1", True), ("limoen", "1", True), ("komijn", "1 tl", True)]),
    _r(1004, "Rode-linzendahl", 30, 0, True, [
        ("linzen", "200 g", True), ("tomatenblokjes", "1 blik", True), ("kokosmelk", "1 blik", True),
        ("ui", "1", True), ("gember", "1 stuk", True), ("rijst", "200 g", True)]),
    _r(1005, "Tofu-noedels met pindasaus", 20, 0, True, [
        ("tofu", "375 g", True), ("noedels", "250 g", True), ("pindasaus", "1 pot", True),
        ("broccoli", "1", True), ("sojasaus", "2 el", True)]),
    _r(1006, "Ovengroenten met mozzarella", 15, 30, False, [
        ("courgette", "1", True), ("paprika", "2", True), ("ui", "1", True),
        ("mozzarella", "1 bol", False), ("olijfolie", "2 el", True)]),
    _r(1007, "Risotto met parmezaan", 45, 0, False, [
        ("rijst", "250 g", True), ("parmezaan", "50 g", False), ("ui", "1", True)]),
    _r(1008, "Shakshuka", 25, 0, False, [
        ("eieren", "4", False), ("tomatenblokjes", "1 blik", True), ("paprika", "2", True)]),
    _r(1009, "Broccoli-pasta met citroen", 20, 0, True, [
        ("pasta", "300 g", True), ("broccoli", "1", True), ("knoflook", "2 tenen", True),
        ("chilivlokken", "snuf", True)]),
    _r(1010, "Courgettecurry met tofu", 25, 0, True, [
        ("courgette", "2", True), ("tofu", "375 g", True), ("kokosmelk", "1 blik", True),
        ("rijst", "200 g", True), ("limoen", "1", True)]),
]


def _prod(t):
    pid, title, price, cat = t
    return {"id": pid, "title": title, "price": price, "unit": "", "category": cat,
            "vegetarian": True}


class DemoClient:
    name = "demo"

    def __init__(self):
        self.cart: list[dict] = []
        self.favorites: set[int] = set()
        self.reserved_slot: str | None = None

    def logged_in(self) -> bool:
        return True

    def order_history(self, limit: int = 16, since_days: int | None = None) -> list[dict]:
        rnd = random.Random(42)
        weekly = [1, 2, 3, 6, 8, 13, 14]       # elke week
        biweekly = [4, 5, 10, 11]                # om de week
        monthly = [9, 12]                        # elke 4 weken
        orders, today = [], date.today()
        for i in range(limit):
            d = today - timedelta(weeks=i + 1)
            ids = list(weekly)
            if i % 2 == 0:
                ids += biweekly
            if i % 4 == 0:
                ids += monthly
            if rnd.random() < 0.1:
                ids.append(15)
            prods = {p[0]: p for p in _DEMO_PRODUCTS}
            orders.append({"date": d.isoformat(), "items": [
                {"product": _prod(prods[x]), "quantity": 2 if x in (1, 3) else 1} for x in ids]})
        return orders

    def search_products(self, query: str, size: int = 5) -> list[dict]:
        q = query.lower()
        hits = [_prod(v) for k, v in _DEMO_INGREDIENT_PRODUCTS.items() if k in q or q in k]
        hits += [_prod(p) for p in _DEMO_PRODUCTS if q in p[1].lower()]
        return hits[:size]

    def search_recipes(self, max_minutes: int, size: int = 40) -> list[dict]:
        return [dict(r) for r in _DEMO_RECIPES][:size]

    def delivery_slots(self) -> list[dict]:
        slots, today = [], date.today()
        for i in range(1, 15):
            d = today + timedelta(days=i)
            for start, end, fee in (("08:00", "12:00", 0.0), ("10:00", "14:00", 0.0),
                                    ("12:00", "16:00", 1.0), ("18:00", "22:00", 3.95)):
                if d.weekday() == 1 and start == "08:00" and i > 7:
                    fee = 1.0
                slots.append({"id": f"{d.isoformat()}T{start}", "date": d.isoformat(),
                              "start": start, "end": end, "fee": fee})
        return slots

    reserves_slot = True
    favorites_at_ah = True

    def add_to_cart(self, items: list[dict]) -> None:
        self.cart.extend(items)

    def reserve_slot(self, slot_id: str) -> dict:
        self.reserved_slot = slot_id
        return {"ok": True, "log": [f"demo: slot {slot_id} gereserveerd"]}

    def favorite_recipe(self, recipe_id: int) -> None:
        self.favorites.add(recipe_id)


# --------------------------------------------------------------------------- real

API = "https://api.ah.nl"
MAX_RECIPE_DETAILS = 15
LOGIN_URL = ("https://login.ah.nl/secure/oauth/authorize?client_id=appie"
             "&redirect_uri=appie://login-exit&response_type=code")
HEADERS = {
    "User-Agent": "Appie/8.22.3",
    "x-application": "AHWEBSHOP",
    "Content-Type": "application/json",
    "Accept": "application/json",
}


class RealClient:
    name = "ah"

    def __init__(self):
        self.tokens = json.loads(TOKEN_FILE.read_text()) if TOKEN_FILE.exists() else {}

    # ---- auth
    def logged_in(self) -> bool:
        return bool(self.tokens.get("refresh_token"))

    def _save(self, data: dict) -> None:
        self.tokens = {"access_token": data["access_token"],
                       "refresh_token": data.get("refresh_token", self.tokens.get("refresh_token"))}
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(json.dumps(self.tokens))
        TOKEN_FILE.chmod(0o600)

    def login_with_code(self, code: str) -> None:
        self._save(self._raw("POST", "/mobile-auth/v1/auth/token",
                             {"clientId": "appie", "code": code}, auth=False))

    def _refresh(self) -> None:
        self._save(self._raw("POST", "/mobile-auth/v1/auth/token/refresh",
                             {"clientId": "appie", "refreshToken": self.tokens["refresh_token"]},
                             auth=False))

    def _raw(self, method, path, body=None, auth=True, params=None):
        url = API + path + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
        headers = dict(HEADERS)
        if auth:
            if not self.logged_in():
                raise AHError("Niet ingelogd bij AH. Run: python -m app.login")
            headers["Authorization"] = f"Bearer {self.tokens.get('access_token', '')}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            raw = self._fetch(req)
            return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 401 and auth:
                raise _Unauthorized() from e
            raw = e.read()
            try:
                raw = gzip.decompress(raw)
            except OSError:
                pass
            err = AHError(f"AH {method} {path} gaf {e.code}: {raw.decode(errors='replace')[:800]}")
            err.status = e.code
            raise err from e
        except urllib.error.URLError as e:
            raise AHError(f"AH niet bereikbaar: {e.reason}") from e

    @staticmethod
    def _fetch(req, attempts: int = 3) -> bytes:
        """Netwerkhaperingen (TLS-timeout e.d.) opvangen met een paar nieuwe pogingen.
        HTTP-fouten van AH zelf worden niet herhaald."""
        for i in range(attempts):
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    return resp.read()
            except urllib.error.HTTPError:
                raise
            except (urllib.error.URLError, TimeoutError, OSError):
                if i == attempts - 1:
                    raise
                time.sleep(1 + i * 2)
        return b""

    def _call(self, method, path, body=None, params=None):
        try:
            return self._raw(method, path, body, params=params)
        except _Unauthorized:
            self._refresh()
            return self._raw(method, path, body, params=params)

    def _graphql(self, query: str, variables: dict) -> dict:
        res = self._call("POST", "/graphql", {"query": query, "variables": variables})
        if res.get("errors"):
            raise AHError(f"AH GraphQL fout: {res['errors'][0].get('message')}")
        return res.get("data", {})

    # ---- mapping
    @staticmethod
    def _map_product(p: dict) -> dict:
        price = p.get("currentPrice") or p.get("priceBeforeBonus") or 0
        cat = p.get("mainCategory") or ""
        return {"id": p.get("webshopId"), "title": p.get("title", ""), "price": price,
                "unit": p.get("salesUnitSize", ""), "category": cat,
                "vegetarian": not _looks_like_meat(cat + " " + p.get("title", ""))}

    # ---- data
    def search_products(self, query: str, size: int = 5) -> list[dict]:
        res = self._call("GET", "/mobile-services/product/search/v2",
                         params={"query": query, "size": size, "sortOn": "RELEVANCE"})
        return [self._map_product(p) for p in res.get("products", [])]

    def order_history(self, limit: int = 16, since_days: int | None = None) -> list[dict]:
        # Getest 2026-11-28: lijst via /order/v1/summaries, regels per bestelling.
        res = self._call("GET", "/mobile-services/order/v1/summaries")
        done = [o for o in (res if isinstance(res, list) else res.get("orders", []))
                if o.get("state") in (None, "DELIVERED", "COMPLETED")]
        if since_days:
            cutoff = (date.today() - timedelta(days=since_days)).isoformat()
            done = [o for o in done if (o.get("deliveryDate") or o.get("orderDate") or "9999") >= cutoff]
        orders = []
        for o in done[:limit]:
            oid = o.get("orderId") or o.get("id")
            detail = self._call("GET", f"/mobile-services/order/v1/{oid}/details-grouped-by-taxonomy")
            items = []
            for group in detail.get("groupedProductsInTaxonomy", []):
                for line in group.get("orderedProducts", group.get("products", [])):
                    prod = dict(line.get("product", line))
                    prod.setdefault("mainCategory", group.get("taxonomyName", ""))
                    items.append({"product": self._map_product(prod),
                                  "quantity": line.get("quantity") or line.get("amount") or 1})
            orders.append({"date": (o.get("deliveryDate") or o.get("orderDate") or "")[:10],
                           "items": items})
        return orders

    _RECIPE_SEARCH = """query($q: RecipeSearchParams!) { recipeSearch(query: $q) { result {
                          id title time { cook oven wait } serving { number }
                          images { url } tags { key value } } } }"""
    _RECIPE_DETAIL = """query($id: Int!) { recipe(id: $id) {
                          id href description preparation { steps }
                          ingredients { name { singular } quantity text } } }"""

    def search_recipes(self, max_minutes: int, size: int = 40) -> list[dict]:
        # Getest 2026-11-28. AH-zoekfilter op tijd werkt niet, dus filteren we hier.
        # "cook" is de bereidingstijd, "oven" en "wait" tellen niet mee.
        found: dict[int, dict] = {}
        for diet in ("veganistisch", "vegetarisch"):
            data = self._graphql(self._RECIPE_SEARCH, {"q": {
                "searchText": "", "size": size,
                "filters": [{"group": "speciale-wensen", "values": [diet]},
                            {"group": "menugang", "values": ["hoofdgerecht"]}]}})
            for r in data.get("recipeSearch", {}).get("result", []):
                found.setdefault(r["id"], r)
        candidates = []
        for r in found.values():
            t = r.get("time") or {}
            cook = t.get("cook") or 0
            if not cook or cook > max_minutes or "advertorial" in r["title"].lower():
                continue
            tags = {(x.get("value") or "").lower() for x in r.get("tags", [])}
            if "veganistisch" not in tags and "vegetarisch" not in tags \
                    and "zonder vlees/vis" not in tags:
                continue
            candidates.append((r, t, tags))
        random.shuffle(candidates)  # elke keer een andere selectie, en niet tientallen details ophalen
        out = []
        for r, t, tags in candidates[:MAX_RECIPE_DETAILS]:
            detail = self._graphql(self._RECIPE_DETAIL, {"id": r["id"]}).get("recipe") or {}
            imgs = r.get("images") or []
            out.append({
                "id": r["id"], "title": r["title"].strip(),
                "active_minutes": cook,
                "oven_minutes": (t.get("oven") or 0) + (t.get("wait") or 0),
                "servings": (r.get("serving") or {}).get("number", 2),
                "vegan": "veganistisch" in tags,
                "image": next((i["url"] for i in imgs if "612x450" in i.get("url", "")),
                               (imgs[len(imgs) // 2] if imgs else {}).get("url", "")),
                "url": ("https://www.ah.nl" + detail["href"]) if detail.get("href") else "",
                "description": detail.get("description") or "",
                "steps": [html.unescape(x) for x in (detail.get("preparation") or {}).get("steps") or []],
                "ingredients": [{"name": (i.get("name") or {}).get("singular", ""),
                                 "quantity_text": html.unescape(i.get("text", "")),
                                 "quantity": i.get("quantity"), "vegan": None}
                                for i in detail.get("ingredients", [])],
            })
        return out

    def delivery_slots(self) -> list[dict]:
        # Getest 2026-11-28: GraphQL orderDeliverySlots met het adres uit je profiel.
        # Volle slots worden overgeslagen; fee = bezorgkosten van AH.
        addr = self._graphql("query { member { address { street houseNumber houseNumberExtra "
                             "postalCode city countryCode } } }", {})["member"]["address"]
        if not addr:
            raise AHError("geen bezorgadres gevonden in je AH-account")
        addr = {k: v for k, v in addr.items() if v is not None}
        data = self._graphql("query($a: MemberAddressInput!) { orderDeliverySlots(address: $a) "
                             "{ slots { shiftCode startTime endTime isFullyBooked deliveryLocationId "
                             "serviceCharge { price { amount } } } } }", {"a": addr})
        slots = []
        for day in data.get("orderDeliverySlots", []):
            for s in day.get("slots", []):
                if s.get("isFullyBooked"):
                    continue
                start, end = _local(s["startTime"]), _local(s["endTime"])
                fee = ((s.get("serviceCharge") or {}).get("price") or {}).get("amount") or 0
                slots.append({"id": f"{start:%Y-%m-%d}|{s['shiftCode']}|{s.get('deliveryLocationId') or ''}",
                              "date": start.date().isoformat(),
                              "start": f"{start:%H:%M}", "end": f"{end:%H:%M}", "fee": float(fee)})
        return slots

    def _basket(self) -> dict[int, int]:
        data = self._graphql("query { basket { products { id quantity } } }", {})
        return {p["id"]: p["quantity"] for p in (data.get("basket") or {}).get("products", [])}

    def add_to_cart(self, items: list[dict]) -> None:
        """Zet producten in je AH-mandje (hetzelfde mandje als in de AH-app).
        Staat een product er al in, dan wordt het aantal nooit lager gezet."""
        current = self._basket()
        new = [{"id": i["id"], "quantity": i["quantity"]} for i in items if i["id"] not in current]
        more = [{"id": i["id"], "quantity": i["quantity"]} for i in items
                if i["id"] in current and i["quantity"] > current[i["id"]]]
        for name, batch in (("basketItemsAdd", new), ("basketItemsUpdate", more)):
            if not batch:
                continue
            res = self._graphql(f"mutation($i: [BasketMutation!]!) {{ {name}(items: $i) {{ status }} }}",
                                {"i": batch})
            status = (res.get(name) or {}).get("status")
            if status and any(w in str(status).upper() for w in ("FAIL", "ERROR")):
                raise AHError(f"AH gaf status {status} bij {name}")
        after = self._basket()
        missing = [i for i in items if i["id"] not in after]
        if missing:
            raise AHError(f"{len(missing)} van de {len(items)} producten staan niet in je mandje "
                          f"(bijv. {missing[0].get('title', missing[0]['id'])})")

    # Slot reserveren: alleen via de aparte knop, die jij zelf indrukt. AH documenteert dit
    # niet; we proberen een paar vormen. Een 400-antwoord betekent dat AH niets heeft aangemaakt.
    reserves_slot = False  # niet automatisch bij "Zet in mandje"

    def reserve_slot(self, slot_id: str) -> dict:
        day, shift, loc = (slot_id.split("|") + ["", ""])[:3]
        loc = int(loc) if loc.isdigit() else None
        variants = [
            {"deliveryDate": day, "shiftCode": shift, "deliveryLocationId": loc, "orderType": "DELIVERY"},
            {"slot": {"date": day, "shiftCode": shift, "deliveryLocationId": loc}},
            {"deliverySlot": {"date": day, "shiftCode": shift}, "deliveryLocationId": loc},
            {"date": day, "shiftCode": shift, "deliveryLocationId": loc, "deliveryType": "HOME"},
        ]
        log, ok = [], False
        for body in variants:
            try:
                res = self._call("POST", "/mobile-services/order/v1", body)
                log.append(f"poging {len(log) + 1}: OK, antwoord AH: {json.dumps(res)[:500]}")
                ok = True
                break
            except AHError as e:
                log.append(f"poging {len(log) + 1}: {e}")
                if getattr(e, "status", None) not in (400, 422):
                    break  # geen 'verkeerde vorm'-fout: niet verder gokken
        try:
            active = self._call("GET", "/mobile-services/order/v1/summaries/active",
                                params={"sortBy": "DEFAULT"})
            log.append(f"open bestelling nu: {json.dumps(active)[:500]}")
        except AHError as e:
            log.append(f"open bestelling nu: geen ({str(e)[:120]})")
        return {"ok": ok, "log": log}

    # AH-favorieten voor recepten: geen werkende koppeling gevonden. Alleen lokaal bewaren.
    favorites_at_ah = False

    def favorite_recipe(self, recipe_id: int) -> None:
        raise AHError("favorieten bij AH worden nog niet ondersteund")


class _Unauthorized(Exception):
    pass


_MEAT_WORDS = ("vlees", "vis", "kip", "rund", "varken", "gehakt", "worst", "ham",
               "spek", "zalm", "tonijn", "garnaal", "kipfilet", "salami", "bacon")


def _looks_like_meat(text: str) -> bool:
    t = text.lower()
    if "vegetarisch" in t or "vegan" in t or "plantaardig" in t:
        return False
    return any(w in t for w in _MEAT_WORDS)


def _local(iso_utc: str) -> datetime:
    """UTC-tijd van AH naar Nederlandse tijd (zomertijd: laatste zondag maart t/m oktober)."""
    t = datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
    def last_sunday(month):
        d = datetime(t.year, month, 31, 1, tzinfo=timezone.utc)
        return d - timedelta(days=(d.weekday() + 1) % 7)
    summer = last_sunday(3) <= t < last_sunday(10)
    return (t + timedelta(hours=2 if summer else 1)).replace(tzinfo=None)


def make_client(mode: str):
    return RealClient() if mode == "ah" else DemoClient()
