"""Het brein: bestelpatroon, recepten kiezen, ingredienten mappen, slot kiezen."""
from __future__ import annotations

import json
import random
import re
from collections import defaultdict
from datetime import date, timedelta
import os
from pathlib import Path
from statistics import median

DATA_DIR = Path(os.environ.get("AH_DATA_DIR") or Path(__file__).resolve().parent.parent / "data")
STATE_FILE = DATA_DIR / "state.json"

DAIRY_WORDS = ("kaas", "feta", "mozzarella", "parmezaan", "parmigiano", "ricotta", "burrata",
               "halloumi", "geitenkaas", "mascarpone", "boter", "room", "yoghurt", "melk",
               "creme fraiche", "crème fraîche", "kwark", "zuivel")
EGG_WORDS = ("ei", "eieren", "eidooier", "eiwit")
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


# --------------------------------------------------------------------------- state

def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"favorites": [], "recipe_history": []}


def save_state(state: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False))


# --------------------------------------------------------------------------- patroon

def staples_from_history(orders: list[dict], cfg: dict, today: date | None = None) -> list[dict]:
    """Welke producten zijn deze week weer aan de beurt?

    Per product: hoe vaak gekocht, gemiddeld interval in weken, en hoe lang geleden.
    Aan de beurt als het interval (bijna) verstreken is.
    """
    today = today or date.today()
    min_times = cfg["pattern"]["min_times_bought"]
    seen: dict = defaultdict(lambda: {"dates": [], "qty": [], "product": None})
    days = cfg["pattern"].get("lookback_days")
    if days:  # alleen bestellingen van de laatste maand (of wat in config staat)
        orders = [o for o in orders if o.get("date") and
                  (today - date.fromisoformat(o["date"])).days <= days]
    for o in orders[: cfg["pattern"]["lookback_orders"]]:
        d = date.fromisoformat(o["date"])
        for it in o["items"]:
            p = it["product"]
            rec = seen[p["id"]]
            rec["dates"].append(d)
            rec["qty"].append(it["quantity"])
            rec["product"] = p
    n_orders = max(1, min(len(orders), cfg["pattern"]["lookback_orders"]))
    min_share = cfg["pattern"].get("min_share", 0.25)
    out = []
    for pid, rec in seen.items():
        p = rec["product"]
        if len(rec["dates"]) < min_times or len(set(rec["dates"])) / n_orders < min_share:
            continue
        if cfg["diet"]["groceries"] == "vegetarian" and not p.get("vegetarian", True):
            continue
        ds = sorted(set(rec["dates"]))
        gaps = [(b - a).days for a, b in zip(ds, ds[1:])] or [7]
        interval = max(7, round(median(gaps) / 7) * 7)
        since = (today - ds[-1]).days
        if since + 3 >= interval:
            out.append({**p, "quantity": int(median(rec["qty"])), "source": "patroon",
                        "reason": f"{len(ds)}x gekocht, elke {interval // 7} wk"})
    return sorted(out, key=lambda x: (x["category"], x["title"]))


# --------------------------------------------------------------------------- recepten

def _is_dairy(name: str) -> bool:
    n = name.lower()
    return any(w in n for w in DAIRY_WORDS)


def _is_egg(name: str) -> bool:
    words = name.lower().replace("-", " ").split()
    return any(w in EGG_WORDS or w in ("eitje", "eitjes") or "eieren" in w
               or w.endswith("scharrelei") or w.startswith("eidooier") for w in words)


def recipe_ok(r: dict, cfg: dict) -> tuple[bool, str]:
    """Vegan avondeten, met (optioneel) zuivel als uitzondering. Max actieve tijd."""
    if r["active_minutes"] and r["active_minutes"] > cfg["max_active_minutes"]:
        return False, "te lang"
    if r["vegan"]:
        return True, "vegan"
    diet = cfg["diet"]
    for ing in r["ingredients"]:
        if ing.get("vegan") is True:
            continue
        name = ing["name"]
        if diet["dinner_allow_dairy"] and _is_dairy(name):
            continue
        if diet["dinner_allow_egg"] and _is_egg(name):
            continue
        if ing.get("vegan") is None and not (_is_dairy(name) or _is_egg(name)):
            continue  # onbekend, geen dierlijk woord: neem aan plantaardig
        return False, f"bevat {name}"
    return True, "vegan + zuivel"


def pick_recipes(recipes: list[dict], cfg: dict, state: dict, seed: int | None = None) -> tuple[list, list]:
    """Kies N recepten. Favorieten krijgen voorrang, maar niet wat vorige week op tafel stond."""
    ok = []
    for r in recipes:
        good, why = recipe_ok(r, cfg)
        if good:
            ok.append({**r, "label": why, "favorite": r["id"] in state["favorites"]})
    recent = set(sum(state["recipe_history"][-1:], []))
    rnd = random.Random(seed if seed is not None else date.today().isocalendar()[1])
    fresh = [r for r in ok if r["id"] not in recent]
    rnd.shuffle(fresh)
    n = cfg["recipes_per_week"]
    favs = [r for r in fresh if r["favorite"]][:1]  # max 1 favoriet per week, rest nieuw
    chosen = favs + [r for r in fresh if r not in favs][: n - len(favs)]
    alternatives = [r for r in ok if r not in chosen]
    return chosen, alternatives


# --------------------------------------------------------------------------- ingredienten

def in_pantry(name: str, pantry: list[str]) -> bool:
    n = name.lower().strip()
    return any(p == n or p in n.split() or n.startswith(p) for p in pantry)


_SKIP_WORDS = {"middelgroot", "middelgrote", "groot", "grote", "klein", "kleine", "vers", "verse",
               "diepvries", "biologisch", "biologische", "ongezouten", "fijne", "fijn"}


def _search_term(name: str) -> str:
    """'middelgrote ui' -> 'ui', 'verse sugarsnaps' -> 'sugarsnaps'. AH zoekt dan beter."""
    base = name.lower().split(" in ")[0]  # 'kidneybonen in blik' -> 'kidneybonen'
    words = [w for w in base.split() if w not in _SKIP_WORDS and not any(ch.isdigit() for ch in w)
             and w not in ("l", "ml", "g", "kg", "&", "voor", "en")]
    return " ".join(words) or name


_UNITS = {"g": ("g", 1), "gr": ("g", 1), "gram": ("g", 1), "kg": ("g", 1000), "kilo": ("g", 1000),
          "ml": ("ml", 1), "cl": ("ml", 10), "dl": ("ml", 100), "l": ("ml", 1000), "liter": ("ml", 1000),
          "st": ("st", 1), "stuk": ("st", 1), "stuks": ("st", 1)}
_SPOONS = {"el", "tl", "snuf", "snufje", "scheut", "scheutje", "mespunt", "takje", "takjes", "handje", "handvol"}


def _num(txt: str) -> float | None:
    txt = txt.replace("&#189;", "½").replace(",", ".")
    m = re.match(r"\s*(\d+(?:\.\d+)?)?\s*(½|¼|¾)?", txt)
    if not m or not (m.group(1) or m.group(2)):
        return None
    return float(m.group(1) or 0) + {"½": .5, "¼": .25, "¾": .75, None: 0}[m.group(2)]


def ingredient_amount(ing: dict) -> tuple[float | None, str | None, str]:
    """(hoeveelheid in basiseenheid, eenheid g/ml/st/misc, label) uit '500 g aardappelen'."""
    text = ing.get("quantity_text", "")
    amount = ing.get("quantity")
    if amount is None:
        amount = _num(text)
    m = re.match(r"\s*[\d.,½¼¾&#;]+\s*([a-zA-Z]+)", text)
    word = (m.group(1).lower() if m else "")
    if word in _UNITS:
        unit, f = _UNITS[word]
        return (amount * f if amount is not None else None), unit, word
    if word in _SPOONS:
        return amount, "misc", word
    containers = {"blik", "blikje", "pak", "pakje", "zak", "zakje", "bos", "bosje", "bol", "pot", "potje",
                  "fles", "teen", "tenen", "plak", "plakken", "stengel", "stengels", "krop", "bak", "bakje"}
    return amount, "st", (word if word in containers else "")


def package_size(sales_unit: str) -> tuple[float | None, str | None]:
    """'500 g' -> (500, 'g'), '2 x 125 g' -> (250, 'g'), '3 st' -> (3, 'st'), 'per stuk' -> (1, 'st')."""
    t = (sales_unit or "").lower().replace(",", ".")
    if "per stuk" in t:
        return 1, "st"
    m = re.search(r"(?:(\d+)\s*x\s*)?(\d+(?:\.\d+)?)\s*(kg|gram|gr|g|ml|cl|dl|liter|l|stuks|stuk|st)(?![a-z])", t)
    if not m:
        return None, None
    unit, f = _UNITS[m.group(3)]
    return float(m.group(2)) * f * int(m.group(1) or 1), unit


def _word_matches(word: str, title: str) -> bool:
    """'arachideolie' past bij 'AH Arachide olie', 'bosuitje' bij 'AH Bosui'."""
    t = title.lower()
    flat = re.sub(r"[^a-z0-9à-ÿ]", "", t)
    stem = word if len(word) <= 4 else word[:-1]
    if stem in flat:
        return True
    return any(len(tw) >= 4 and tw in word for tw in re.findall(r"[a-zà-ÿ]+", t)
               if tw not in ("biologisch", "biologische", "voordeelpak", "groot", "grote"))


def _best_hit(hits: list[dict], query: str, known_ids: set) -> dict | None:
    hits = [h for h in hits if h.get("vegetarian", True)]  # nooit vlees/vis bij een recept
    words = query.split()

    def score(h):
        return (sum(_word_matches(w, h["title"]) for w in words), h["id"] in known_ids)
    if not hits:
        return None
    best = max(hits, key=score)  # bij gelijke stand wint de eerste (AH-relevantie)
    return best if score(best)[0] > 0 else None


def find_product(client, query: str, known_ids: set) -> dict | None:
    """Zoek bij AH. Lukt het niet, probeer samengestelde woorden te splitsen:
    'volkorentortillawrap' -> 'volkorentortilla wrap', ..., 'volkoren tortillawrap'."""
    best = _best_hit(client.search_products(query, size=10), query, known_ids)
    if best:
        return best
    longest = max(query.split(), key=len, default="")
    if len(longest) < 9:
        return None
    tries = 0
    for i in range(len(longest) - 4, 3, -1):
        if tries >= 8:
            break
        q2 = query.replace(longest, f"{longest[:i]} {longest[i:]}")
        hits = client.search_products(q2, size=10)
        tries += 1
        if hits:
            best = _best_hit(hits, q2, known_ids)
            if best:
                return best
    return None


def map_ingredients(recipe: dict, client, pantry: list[str], known_ids: set) -> list[dict]:
    """Zet ingredienten om naar AH-producten. Sla voorraadkast over.
    Voorkeur voor producten die je eerder kocht."""
    out = []
    for ing in recipe["ingredients"]:
        if in_pantry(ing["name"], pantry):
            continue
        query = _search_term(ing["name"])
        try:
            best = find_product(client, query, known_ids)
        except Exception as e:  # noqa: BLE001
            out.append({"id": None, "title": ing["name"], "price": 0, "quantity": 1,
                        "source": recipe["title"], "reason": f"zoeken mislukt: {e}",
                        "category": "?", "recipe_id": recipe["id"]})
            continue
        if best is None:
            out.append({"id": None, "title": ing["name"], "price": 0, "quantity": 1,
                        "source": recipe["title"], "reason": "geen product gevonden, kies zelf in de AH-app",
                        "category": "?", "recipe_id": recipe["id"]})
            continue
        amount, unit, label = ingredient_amount(ing)
        pkg_amount, pkg_unit = package_size(best.get("unit", ""))
        out.append({**best, "quantity": 1, "source": recipe["title"],
                    "reason": f"{ing['name']} ({ing['quantity_text']})", "recipe_id": recipe["id"],
                    "ing_name": ing["name"], "amount": amount, "amount_unit": unit,
                    "amount_label": label, "pkg_amount": pkg_amount, "pkg_unit": pkg_unit,
                    "servings": recipe.get("servings") or 2})
    return out


def merge_items(*lists: list[dict]) -> list[dict]:
    """Ontdubbel op product-id. Patroon wint van recept (dan geen dubbele aankoop)."""
    merged: dict = {}
    for lst in lists:
        for it in lst:
            key = it["id"] if it["id"] is not None else f"?{it['title']}"
            if key in merged:
                prev = merged[key]
                if it["source"] not in prev["source"]:
                    prev["source"] += f" + {it['source']}"
                if prev.get("source_kind") == "recept" and it.get("source_kind") == "recept":
                    prev["quantity"] += it["quantity"]
            else:
                merged[key] = dict(it)
    return list(merged.values())


# --------------------------------------------------------------------------- slot

def pick_slot(slots: list[dict], cfg: dict, today: date | None = None) -> dict | None:
    """Eerstvolgende dinsdag. Voorkeur 8-12, dan 10-14. Goedkoopste binnen max fee."""
    today = today or date.today()
    target = WEEKDAYS.index(cfg["delivery"]["weekday"])
    days_ahead = (target - today.weekday()) % 7 or 7
    tuesday = (today + timedelta(days=days_ahead)).isoformat()
    windows = [tuple(w) for w in cfg["delivery"]["preferred_windows"]]
    candidates = []
    for s in slots:
        if s["date"] != tuesday:
            continue
        if (s["start"], s["end"]) in windows:
            rank = windows.index((s["start"], s["end"]))
            candidates.append((s["fee"] > cfg["delivery"]["max_fee_eur"], s["fee"], rank, s))
    if not candidates:
        return None
    candidates.sort(key=lambda c: c[:3])
    return candidates[0][3]


# --------------------------------------------------------------------------- alles samen

def build_proposal(client, cfg: dict) -> dict:
    state = load_state()
    errors = []

    def safe(label, fn, default):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            errors.append(f"{label}: {e}")
            return default

    orders = safe("bestelgeschiedenis", lambda: client.order_history(cfg["pattern"]["lookback_orders"],
                                                            cfg["pattern"].get("lookback_days")), [])
    known_ids = {it["product"]["id"] for o in orders for it in o["items"]}
    staples = [{**s, "source_kind": "patroon"} for s in staples_from_history(orders, cfg)]

    recipes = safe("recepten", lambda: client.search_recipes(cfg["max_active_minutes"]), [])
    chosen, alternatives = pick_recipes(recipes, cfg, state)
    alternatives = alternatives[:5]  # elk recept kost tientallen AH-zoekopdrachten
    for r in chosen + alternatives:
        for ing in r["ingredients"]:
            ing["amount"], ing["amount_unit"], ing["amount_label"] = ingredient_amount(ing)
            ing["in_pantry"] = in_pantry(ing["name"], cfg["pantry"])
        r["items"] = [{**i, "source_kind": "recept"}
                      for i in map_ingredients(r, client, cfg["pantry"], known_ids)]

    slots = safe("bezorgmomenten", client.delivery_slots, [])
    slot = pick_slot(slots, cfg)
    weekday_slots = [s for s in slots if slot and s["date"] == slot["date"]]

    return {
        "mode": client.name, "persons": cfg["persons"],
        "staples": staples, "recipes": chosen, "alternatives": alternatives,
        "slot": slot, "slots": weekday_slots or slots[:12],
        "pantry": cfg["pantry"], "favorites": state["favorites"], "errors": errors,
    }


def submit(client, items: list[dict], slot_id: str | None, recipe_ids: list[int],
           slot_label: str | None = None) -> dict:
    """Mandje vullen, (alleen in demo) slot reserveren, recepten favoriet maken. Nooit afrekenen."""
    result = {"ok": True, "cart": None, "slot": None, "favorites": None}
    real = [i for i in items if i.get("id") is not None and i.get("quantity", 0) > 0]
    try:
        client.add_to_cart(real)
        result["cart"] = f"{len(real)} producten staan in je AH-mandje"
    except Exception as e:  # noqa: BLE001
        result["ok"] = False
        result["cart"] = f"NIET GELUKT: {e}"
    if slot_id and getattr(client, "reserves_slot", False):
        try:
            client.reserve_slot(slot_id)
            result["slot"] = f"slot {slot_label or slot_id} gereserveerd"
        except Exception as e:  # noqa: BLE001
            result["ok"] = False
            result["slot"] = f"NIET GELUKT: {e}"
    elif slot_id:
        result["slot"] = f"kies bij het afronden in de AH-app: {slot_label or slot_id}"
    state = load_state()
    for rid in recipe_ids:
        if rid not in state["favorites"]:
            state["favorites"].append(rid)
        if getattr(client, "favorites_at_ah", False):
            try:
                client.favorite_recipe(rid)
            except Exception:  # noqa: BLE001
                pass
    if result["ok"]:  # alleen als het mandje gelukt is telt dit als de week van deze recepten
        state["recipe_history"].append(recipe_ids)
        state["recipe_history"] = state["recipe_history"][-12:]
    save_state(state)
    where = "bij AH en in deze app" if getattr(client, "favorites_at_ah", False) else "in deze app"
    result["favorites"] = f"{len(recipe_ids)} recepten bewaard als favoriet {where}"
    return result
