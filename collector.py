"""Сбор живых данных: новости из RSS, ряды показателей, погода у рудника и на перевале.
Только стандартная библиотека. Если источник не отвечает, он пропускается — остальные работают."""
import hashlib
import html
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

BISHKEK = timezone(timedelta(hours=6))
UA = {"User-Agent": "Mozilla/5.0 (Gold news index prototype)"}

FEEDS = [
    {"name": "24.kg", "url": "https://24.kg/rss/"},
    {"name": "Kabar", "url": "https://kabar.kg/rss/"},
    {"name": "Kaktus.media", "url": "https://kaktus.media/?rss"},
    {"name": "Sputnik Кыргызстан", "url": "https://ru.sputnik.kg/export/rss2/archive/index.xml"},
    {"name": "Азаттык", "url": "https://rus.azattyk.org/api/zrqiteuuir"},
    {"name": "BBC Русская служба", "url": "https://feeds.bbci.co.uk/russian/rss.xml"},
]

# Точки погоды: район месторождения Джеруй (Таласская обл., координаты приблизительные)
# и перевал Тоо-Ашуу на трассе Бишкек — Талас, через который идёт снабжение и вахта.
WEATHER_POINTS = [
    {"id": "jerooy", "label": "Джеруй, рудник", "lat": 42.20, "lon": 71.30},
    {"id": "pass", "label": "Перевал Тоо-Ашуу", "lat": 42.33, "lon": 73.80},
]


def now_local():
    """Текущее время Бишкека без часового пояса — в таком виде даты ожидает движок."""
    return datetime.now(BISHKEK).replace(tzinfo=None, microsecond=0)


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _clean(text):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def _parse_date(s):
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(BISHKEK).replace(tzinfo=None)


def fetch_news(per_feed=40):
    """Новости из всех лент. Возвращает (новости, ошибки). Дубли по заголовку отсекаются."""
    items, errors, seen = [], [], set()
    for feed in FEEDS:
        try:
            root = ET.fromstring(_get(feed["url"]))
        except Exception as e:
            errors.append(f"{feed['name']}: {e.__class__.__name__}")
            continue
        for it in list(root.iter("item"))[:per_feed]:
            title = _clean(it.findtext("title"))
            link = (it.findtext("link") or "").strip()
            key = re.sub(r"\W+", "", title.lower())
            if not title or key in seen:
                continue
            seen.add(key)
            date = _parse_date(it.findtext("pubDate")) or now_local()
            items.append({
                "id": hashlib.sha1((link or title).encode()).hexdigest()[:16],
                "title": title,
                "text": _clean(it.findtext("description"))[:1500],
                "link": link,
                "source": feed["name"],
                "published": date.isoformat(timespec="minutes"),
            })
    return items, errors


# ---------------- показатели ----------------

def _yahoo_daily(symbol, days=45):
    """Дневные закрытия: [(дата 'YYYY-MM-DD', значение)]; последняя точка — текущая цена."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={days}d&interval=1d"
    res = json.loads(_get(url))["chart"]["result"][0]
    out = {}
    for ts, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]):
        if c is not None:
            out[datetime.fromtimestamp(ts, BISHKEK).date().isoformat()] = round(c, 2)
    price = res["meta"].get("regularMarketPrice")
    if price:
        out[datetime.now(BISHKEK).date().isoformat()] = round(price, 2)
    return sorted(out.items())


def fetch_indicators():
    """Ряды показателей для индекса: {id: [(дата, значение)]}. USD/KGS — только текущее значение
    (история копится в базе по дням)."""
    today = datetime.now(BISHKEK).date().isoformat()
    out, errors = {}, []
    for ind_id, symbol in (("gold", "GC=F"), ("brent", "BZ=F")):
        try:
            out[ind_id] = _yahoo_daily(symbol)
        except Exception as e:
            errors.append(f"{ind_id}: {e.__class__.__name__}")
    if not out.get("gold"):
        try:
            out["gold"] = [(today, round(float(json.loads(_get("https://api.gold-api.com/price/XAU"))["price"]), 2))]
        except Exception:
            pass
    try:
        out["usd"] = [(today, round(float(json.loads(_get("https://open.er-api.com/v6/latest/USD"))["rates"]["KGS"]), 2))]
    except Exception as e:
        errors.append(f"usd: {e.__class__.__name__}")
    return out, errors


def fetch_weather():
    """Погода в точках: сейчас, минимум и снег на 3 дня вперёд."""
    out = []
    for p in WEATHER_POINTS:
        url = (f"https://api.open-meteo.com/v1/forecast?latitude={p['lat']}&longitude={p['lon']}"
               "&current=temperature_2m,wind_speed_10m&daily=temperature_2m_min,snowfall_sum"
               "&forecast_days=3&wind_speed_unit=ms&timezone=Asia%2FBishkek")
        try:
            d = json.loads(_get(url))
        except Exception:
            continue
        snow = sum(x or 0 for x in d["daily"]["snowfall_sum"])
        out.append({
            "id": p["id"], "label": p["label"],
            "temp": round(d["current"]["temperature_2m"]),
            "wind": round(d["current"]["wind_speed_10m"]),
            "min3": round(min(x for x in d["daily"]["temperature_2m_min"] if x is not None)),
            "snow3": round(snow, 1),
        })
    return out
