"""Загрузка истории с 1 января 2021 года в data/gold.db.

    python history.py               # всё сразу: показатели, погода, новости
    python history.py indicators    # золото и Brent (Yahoo Finance)
    python history.py weather       # снегопады на перевале и морозы у рудника (Open-Meteo, архив)
    python history.py news          # новости кыргызстанских СМИ (архив GDELT), можно прерывать и запускать снова

Новости из GDELT: берутся заголовки изданий Кыргызстана (sourcecountry:KG), окнами по неделе, не больше 250 заголовков
на окно. GDELT пускает один запрос раз в 5 секунд, поэтому весь период грузится около часа; прогресс хранится в базе,
повторный запуск продолжает с того места, где остановились. Покрытие неполное: это максимум, что отдаёт открытый архив.
"""
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import collector
import storage

START = datetime(2021, 1, 1, tzinfo=collector.BISHKEK)
SYMBOLS = (("gold", "GC=F"), ("brent", "BZ=F"))
SNOW_DAY_CM = 5      # снегопад на перевале становится событием от этого значения за сутки
FROST_C = -25        # сильный мороз у рудника: минимум суток не выше


def log(*a):
    print(*a, flush=True)


# ---------------- показатели ----------------

def load_indicators():
    now = int(time.time())
    for ind_id, symbol in SYMBOLS:
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
               f"?period1={int(START.timestamp())}&period2={now}&interval=1d")
        res = json.loads(collector._get(url, timeout=60))["chart"]["result"][0]
        rows = {}
        for ts, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]):
            if c is not None:
                rows[datetime.fromtimestamp(ts, collector.BISHKEK).date().isoformat()] = round(c, 2)
        storage.save_indicators({ind_id: sorted(rows.items())})
        log(f"{ind_id}: {len(rows)} дней, с {min(rows)} по {max(rows)}")


# ---------------- погода ----------------

def _archive(point, fields, end):
    url = ("https://archive-api.open-meteo.com/v1/archive"
           f"?latitude={point['lat']}&longitude={point['lon']}&start_date={START.date().isoformat()}"
           f"&end_date={end}&daily={fields}&wind_speed_unit=ms&timezone=Asia%2FBishkek")
    return json.loads(collector._get(url, timeout=90))["daily"]


def load_weather():
    end = (datetime.now(collector.BISHKEK).date() - timedelta(days=2)).isoformat()
    items = []
    pas = next(p for p in collector.WEATHER_POINTS if p["id"] == "pass")
    d = _archive(pas, "snowfall_sum,temperature_2m_min,wind_speed_10m_max", end)
    for day, snow, tmin, wind in zip(d["time"], d["snowfall_sum"], d["temperature_2m_min"], d["wind_speed_10m_max"]):
        if snow is not None and snow >= SNOW_DAY_CM:
            items.append(dict(
                id=f"wx-pass-{day}", source="Open-Meteo (архив)", link="", published=f"{day}T12:00",
                title=f"Снегопад на перевале Тоо-Ашуу: {snow:g} см за сутки",
                text=f"Минимальная температура {tmin}°C, ветер до {wind} м/с. Возможен гололед и ограничение движения по трассе Бишкек — Талас."))
    time.sleep(2)
    jer = next(p for p in collector.WEATHER_POINTS if p["id"] == "jerooy")
    d = _archive(jer, "temperature_2m_min", end)
    for day, tmin in zip(d["time"], d["temperature_2m_min"]):
        if tmin is not None and tmin <= FROST_C:
            items.append(dict(
                id=f"wx-jerooy-{day}", source="Open-Meteo (архив)", link="", published=f"{day}T12:00",
                title=f"Сильный мороз у рудника Джеруй: {tmin:g}°C",
                text="Сильные морозы осложняют работу техники и электроснабжение на руднике."))
    n = storage.save_news(items, datetime.now().isoformat(timespec="minutes"))
    log(f"погода: {len(items)} событий (снегопады ≥ {SNOW_DAY_CM} см и морозы ≤ {FROST_C}°C), записано {n}")


# ---------------- новости (GDELT) ----------------

def _tidy(title):
    t = re.sub(r"\s+([,.:;!?»)%])", r"\1", title)
    t = re.sub(r"([«(])\s+", r"\1", t)
    return re.sub(r"\s+", " ", t).strip()


def _gdelt(query, start, end):
    url = ("https://api.gdeltproject.org/api/v2/doc/doc?query=" + urllib.parse.quote(query) +
           f"&mode=artlist&maxrecords=250&format=json&sort=datedesc"
           f"&startdatetime={start:%Y%m%d%H%M%S}&enddatetime={end:%Y%m%d%H%M%S}")
    for attempt in range(40):
        try:
            raw = collector._get(url, timeout=60)
            return json.loads(raw).get("articles", []) if raw.strip() else []
        except urllib.error.HTTPError as e:
            if e.code == 429:                     # лимит GDELT: один запрос в 5 секунд
                time.sleep(8)
                continue
            raise
        except (json.JSONDecodeError, TimeoutError, urllib.error.URLError):
            time.sleep(10)
    raise RuntimeError("GDELT не отвечает")


def _save(arts):
    items = []
    for a in arts:
        title = _tidy(a.get("title", ""))
        if not re.search("[а-яА-Я]", title):          # правила оценки русскоязычные
            continue
        seen = datetime.strptime(a["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        items.append(dict(
            id=hashlib.sha1(a["url"].encode()).hexdigest()[:16], title=title, text="", link=a["url"],
            source="GDELT · " + a.get("domain", ""),
            published=seen.astimezone(collector.BISHKEK).replace(tzinfo=None).isoformat(timespec="minutes")))
    storage.save_news(items, datetime.now().isoformat(timespec="minutes"))
    return len(items)


def load_news():
    """Недельные окна `sourcecountry:KG` (все издания Кыргызстана), по 250 самых свежих заголовков недели,
    от свежих недель к старым. Загруженные недели хранятся в базе и пропускаются при повторном запуске.
    Около 20 секунд на неделю: весь период с 2021 года занимает порядка полутора часов."""
    done = set(storage.get_kv("gdelt_weeks", []))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    first = datetime(2021, 1, 1)
    weeks, s = [], first
    while s < now:
        weeks.append(s)
        s += timedelta(days=7)
    total = 0
    for start in reversed(weeks):
        key = start.strftime("%Y-%m-%d")
        if key in done and start + timedelta(days=7) < now:      # неполную текущую неделю перегружаем
            continue
        end = min(start + timedelta(days=7), now)
        t0 = time.time()
        n = _save(_gdelt("sourcecountry:KG", start, end))
        done.add(key)
        storage.set_kv("gdelt_weeks", sorted(done))
        total += n
        log(f"неделя {key}: {n} заголовков за {time.time() - t0:.0f} с (всего {total}, недель {len(done)}/{len(weeks)})")
        time.sleep(6)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("all", "indicators"):
        load_indicators()
    if what in ("all", "weather"):
        load_weather()
    if what in ("all", "news"):
        load_news()
    log("готово")
