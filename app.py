"""Новостной индекс влияния на «Альянс Алтын» — сервер.

Запуск:  python app.py   →  http://127.0.0.1:8000

При старте и затем каждый час собирает живые новости, показатели и погоду (collector.py),
хранит их в data/gold.db (storage.py). Оценку каждой новости и индекс считает движок
на правилах из core/ (rules.py — словари и веса, engine.py — оценка и индекс).
Внешний ИИ не используется: всё работает без сторонних сервисов, кроме самих источников данных.
"""
import json
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = Path(__file__).parent
sys.path.insert(0, str(BASE / "core"))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

import auth  # noqa: E402
import collector  # noqa: E402
import engine  # noqa: E402
import evaluate  # noqa: E402
import storage  # noqa: E402
from rules import CATEGORIES, DEPARTMENTS, INDICATORS  # noqa: E402

INTERVAL_MIN = 60
SNOW_ALERT_CM = 3  # снег за 3 дня, при котором прогноз по перевалу становится событием

status = {"running": False, "last_run": None, "new": 0, "errors": []}
_run_lock = threading.Lock()


# ---------------- сбор ----------------

def collect():
    if not _run_lock.acquire(blocking=False):
        return
    status["running"] = True
    errors = []
    try:
        series, ind_err = collector.fetch_indicators()
        storage.save_indicators(series)
        errors += ind_err
        weather = collector.fetch_weather()
        if weather:
            storage.set_kv("weather", {"data": weather, "at": collector.now_local().isoformat(timespec="minutes")})
        news, news_err = collector.fetch_news()
        errors += news_err
        new = storage.save_news(news, collector.now_local().isoformat(timespec="minutes"))
        status.update(new=new, errors=errors, last_run=collector.now_local().isoformat(timespec="minutes"))
    finally:
        status["running"] = False
        _run_lock.release()


def _loop():
    while True:
        try:
            collect()
        except Exception as e:  # сбой сети не должен ронять сервер
            status["errors"] = [f"сбор: {e}"]
        time.sleep(INTERVAL_MIN * 60)


# ---------------- расчёт ----------------

def _weather_events(now):
    """Прогноз снега на перевале превращается в событие, которое оценивает тот же движок."""
    w = storage.get_kv("weather")
    out = []
    for p in (w or {}).get("data", []):
        if p["id"] == "pass" and p["snow3"] >= SNOW_ALERT_CM:
            out.append({
                "id": "weather-pass", "source": "Open-Meteo (прогноз)", "link": "", "date": now - timedelta(minutes=1),
                "title": f"Прогноз: снегопад на перевале {p['label'].split()[-1]} — до {p['snow3']:g} см за 3 дня",
                "text": f"Минимальная температура до {p['min3']}°C, ветер {p['wind']} м/с. Возможен гололед и ограничение движения по трассе Бишкек — Талас.",
            })
    return out


def _labeled():
    raw = json.loads((BASE / "data" / "labeled_news.json").read_text(encoding="utf-8"))
    return [dict(id=r["id"], title=r["title"], text=r["text"], source=r["source"], label=r.get("label"),
                 split=r.get("split")) for r in raw]


QUALITY = evaluate.report(_labeled())


def _tiles(indicators, now):
    names = {i["id"]: i for i in INDICATORS}
    meta = {"gold": ("Золото", "$/унц"), "brent": ("Нефть Brent", "$/барр."), "usd": ("Доллар", "сом")}
    tiles = []
    for ind_id in ("gold", "usd", "brent"):
        rows = [(d, v) for d, v in indicators.get(ind_id, []) if d <= now]
        if not rows:
            continue
        last = rows[-1][1]
        prev = rows[-2][1] if len(rows) > 1 else last
        st = engine._indicator_state(rows, now)
        tiles.append({
            "id": ind_id, "label": meta[ind_id][0], "unit": meta[ind_id][1], "value": last,
            "day": round((last - prev) / prev * 100, 2) if prev else 0,
            "norm": round(st[1], 1) if st else None, "in_index": ind_id in names and st is not None,
            "spark": [v for _, v in rows[-30:]],
        })
    return tiles


START_DAY = date(2021, 1, 1)
_analysis = {}                     # id новости -> оценка (правила не меняются, пока сервер работает)
_hist = {"key": None, "data": None}
_hist_lock = threading.Lock()


def all_events(now):
    """Все оценённые новости за всю накопленную историю (+ прогноз снега как событие), по возрастанию даты."""
    out = []
    for r in storage.load_news(days=None):
        ev = _analysis.get(r["id"])
        if ev is None:
            ev = engine.analyze(dict(id=r["id"], title=r["title"], text=r["text"] or "", source=r["source"],
                                     link=r["link"], date=datetime.fromisoformat(r["published"])))
            _analysis[r["id"]] = ev
        out.append(ev)
    out += [engine.analyze(n) for n in _weather_events(now)]
    out.sort(key=lambda e: e["date"])
    return out


def build_history():
    """Индекс по дням с 1 января 2021 года. Пересчитывается только когда в базе что-то изменилось."""
    now = collector.now_local()
    stats = storage.news_stats()
    indicators = storage.load_indicators()
    key = (stats["total"], stats["last"], now.date().isoformat(), tuple(len(v) for v in indicators.values()),
           bool(_weather_events(now)))
    with _hist_lock:
        if _hist["key"] != key:
            series = engine.daily_history(all_events(now), indicators, START_DAY, now.date())
            _hist.update(key=key, data={"days": [d for d, _ in series], "values": [v for _, v in series]})
        weeks_total = (now.date() - START_DAY).days // 7 + 1
        return {**_hist["data"], "coverage": stats, "weeks_done": len(storage.get_kv("gdelt_weeks", [])),
                "weeks_total": weeks_total}


def build_digest():
    now = collector.now_local()
    indicators = storage.load_indicators()

    all_ev = all_events(now)
    events = [e for e in all_ev if e["date"] >= now - timedelta(days=200)]       # для индекса важны недавние
    value, contribs, cat_scores = engine.summarize(events, indicators, now)
    series = engine.build_timeline(events, indicators, now, days=30)
    relevant = [e for e in events if e["relevant"] and e["date"] >= now - timedelta(days=90)]
    w = storage.get_kv("weather") or {}
    return {
        "generated": now.isoformat(timespec="minutes"),
        "index": round(value, 2),
        "series": series,
        "categories": [{"name": c, "value": cat_scores[c]} for c in CATEGORIES],
        "contribs": contribs[:12],
        "cats": CATEGORIES,
        "departments": DEPARTMENTS,
        "counts": {"total": len(all_ev), "relevant": sum(1 for e in all_ev if e["relevant"]),
                   "today": sum(1 for e in all_ev if e["date"].date() == now.date())},
        "events": [dict(id=e["id"], title=e["title"], text=e["text"], source=e["source"], link=e.get("link", ""),
                        date=e["date"].isoformat(timespec="minutes"), R=e["R"], impact=e["impact"], tone=e["tone"],
                        cats=e["cats"], depts=e["depts"], explanation=e["explanation"]) for e in relevant],
        "tiles": _tiles(indicators, now),
        "weather": w.get("data", []),
        "quality": QUALITY,
        "status": {**status, "sources": [f["name"] for f in collector.FEEDS]},
    }


# ---------------- веб ----------------

def _bootstrap():
    """На сервере: дозагружает историю с 2021 года (показатели, погода, архив новостей). Всё повторяемо и
    продолжается с места остановки. Включается переменной окружения LOAD_HISTORY=1."""
    try:
        import history
        history.load_indicators()
        history.load_weather()
        history.load_news()
    except Exception as e:                      # сбой архива не должен ронять сайт
        status["errors"] = [f"история: {e.__class__.__name__}"]


@asynccontextmanager
async def lifespan(_app):
    auth.ensure_seed_user()
    threading.Thread(target=_loop, daemon=True).start()
    if os.environ.get("LOAD_HISTORY") == "1":
        threading.Thread(target=_bootstrap, daemon=True).start()
    yield


app = FastAPI(title="Новостной индекс влияния · Альянс Алтын", lifespan=lifespan)

# ---------------- авторизация ----------------
# Без входа доступны только страница входа, сам вход и то, что нужно её оформлению.
PUBLIC_PATHS = {"/login", "/api/login", "/api/logout", "/static/style.css", "/static/login.js"}
PUBLIC_PREFIXES = ("/static/assets/", "/static/fonts/")


def _client_ip(request: Request):
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    user = auth.read_session(request.cookies.get(auth.COOKIE))
    request.state.user = user
    if user or path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"error": "Требуется вход"}, status_code=401)
    return RedirectResponse("/login", status_code=302)


@app.post("/api/login")
async def login(request: Request):
    ip = _client_ip(request)
    if auth.blocked(ip):
        return JSONResponse({"error": "Слишком много попыток. Подождите несколько минут."}, status_code=429)
    try:
        body = await request.json()
        name, password = str(body.get("login", "")), str(body.get("password", ""))
    except Exception:
        return JSONResponse({"error": "Неверный запрос"}, status_code=400)
    user = auth.authenticate(name, password) if name and password else None
    if not user:
        auth.register_fail(ip)
        return JSONResponse({"error": "Неверный логин или пароль"}, status_code=401)
    auth.clear_fails(ip)
    resp = JSONResponse({"ok": True, "login": user})
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    resp.set_cookie(auth.COOKIE, auth.make_session(user), max_age=auth.SESSION_TTL, httponly=True,
                    samesite="lax", secure=https, path="/")
    return resp


@app.post("/api/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.get("/api/me")
def me(request: Request):
    return {"login": request.state.user}


@app.get("/login")
def login_page(request: Request):
    if request.state.user:
        return RedirectResponse("/", status_code=302)
    return FileResponse(BASE / "static" / "login.html")



@app.get("/api/digest")
def digest():
    return build_digest()


def _pretty(pattern):
    """Читаемый вид регулярного выражения для страницы с теорией."""
    return (pattern.replace("\\b", "").replace("\\w*", "…").replace("\\w+", "…").replace("\\s+", " ")
            .replace("(?:", "(").replace("\\", ""))


@app.get("/api/theory")
def theory():
    """Все параметры расчёта прямо из кода: страница с теорией не может разойтись с тем, что считает движок."""
    import rules as R
    return {
        "categories": [{"name": c, "weight": R.CAT_WEIGHT[c], "halflife": R.CAT_HALFLIFE[c]} for c in R.CATEGORIES],
        "z": R.Z, "impact_power": R.IMPACT_POWER, "same_subject_decay": R.SAME_SUBJECT_DECAY,
        "rel_threshold": R.REL_THRESHOLD, "offtopic_factor": R.OFFTOPIC_FACTOR, "window_days": engine.WINDOW_DAYS,
        "ind_share": R.IND_SHARE,
        "markers": {k: [{"word": _pretty(p), "w": w} for p, w in tbl]
                    for k, tbl in (("direct", R.DIRECT), ("industry", R.INDUSTRY), ("macro", R.MACRO))},
        "subjects": [{"id": s["id"], "name": s["name"], "rel": R.SUBJECT_REL_BY_ID.get(s["id"], R.SUBJECT_REL),
                      "base_m": s["base_m"], "k": s["k"], "pos_k": R.POS_K.get(s["id"], 1.0), "cats": s["cats"],
                      "depts": s["depts"], "match": _pretty(s["match"])} for s in R.SUBJECTS],
        "indicators": [{"name": i["name"], "sign": i["sign"], "scale": i["scale"], "cat": i["cat"]} for i in R.INDICATORS],
        "weight_by_age_days": [0, 1, 2, 3, 5, 7, 14, 30],
    }


@app.get("/api/analyze")
def analyze_text(title: str, text: str = ""):
    """Калькулятор для страницы с теорией: оценка введённой новости и её вклад в индекс по дням."""
    import math
    import rules as R
    ev = engine.analyze({"id": "calc", "title": title[:300], "text": text[:2000], "source": "ввод",
                         "date": collector.now_local()})
    out = {k: ev[k] for k in ("relevant", "R", "impact", "tone", "cats", "depts", "explanation", "main_cat")}
    if ev["relevant"] and ev["impact"]:
        c = ev["main_cat"]
        eff = math.copysign(abs(ev["impact"]) ** R.IMPACT_POWER / 5 ** (R.IMPACT_POWER - 1), ev["impact"])
        raw = R.CAT_WEIGHT[c] * eff
        out["contrib"] = {"cat": c, "weight": R.CAT_WEIGHT[c], "halflife": R.CAT_HALFLIFE[c], "eff": round(eff, 2),
                          "raw": round(raw, 3),
                          "points": [{"day": d, "points": round(raw * 2 ** (-d / R.CAT_HALFLIFE[c]) / R.Z * 5, 3)}
                                     for d in (0, 1, 2, 3, 5, 7, 14, 30)]}
    return out


@app.get("/api/departments")
def departments(days: int = 7):
    """Индекс по каждому подразделению: те же формулы, но только по событиям, которые его касаются.
    days — за сколько последних дней считать число событий (сам индекс учитывает затухание)."""
    import rules as R
    now = collector.now_local()
    days = max(1, min(days, 90))
    window = now - timedelta(days=engine.WINDOW_DAYS)
    events = [e for e in all_events(now) if e["relevant"] and e["impact"] != 0 and e["date"] >= window]
    out = []
    for dept in DEPARTMENTS:
        sub = [e for e in events if dept in e["depts"]]
        value, contribs = engine.index_at(sub, {}, now)
        by_id = {e["id"]: e for e in sub}
        top = []
        for c in sorted(contribs, key=lambda c: -abs(c["raw"]))[:3]:
            e = by_id.get(c["id"], {})
            top.append({"title": c["title"], "points": round(c["raw"] / R.Z * 5, 2), "cat": c["cat"],
                        "date": e["date"].isoformat(timespec="minutes") if e else "", "link": e.get("link", ""),
                        "source": e.get("source", "")})
        out.append({"name": dept, "value": round(value, 2), "top": top,
                    "count": sum(1 for e in sub if e["date"] >= now - timedelta(days=days)),
                    "neg": sum(1 for e in sub if e["date"] >= now - timedelta(days=days) and e["impact"] < 0),
                    "pos": sum(1 for e in sub if e["date"] >= now - timedelta(days=days) and e["impact"] > 0)})
    out.sort(key=lambda d: d["value"])
    return {"days": days, "departments": out}


@app.get("/api/history")
def history():
    return build_history()


@app.get("/api/explain")
def explain(start: str, end: str):
    """Что двигало индекс на отрезке [start, end] (даты YYYY-MM-DD)."""
    now = collector.now_local()
    d1 = min(date.fromisoformat(end), now.date())
    d0 = max(date.fromisoformat(start), START_DAY)
    d0 = min(d0, d1)
    return engine.explain_range(all_events(now), storage.load_indicators(), d0, d1)


REFRESH_COOLDOWN = 600      # сек: кнопку «Обновить» может нажать любой посетитель, поэтому не чаще раза в 10 минут
_last_refresh = [0.0]


@app.post("/api/refresh")
def refresh():
    if status["running"] or time.time() - _last_refresh[0] < REFRESH_COOLDOWN:
        return {"started": False}
    _last_refresh[0] = time.time()
    status["running"] = True
    threading.Thread(target=collect, daemon=True).start()
    return {"started": True}


app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


if __name__ == "__main__":
    import uvicorn

    # Локально: 127.0.0.1:8000 (python app.py 8001 — другой порт). На хостинге задан PORT: слушаем все адреса.
    hosted = "PORT" in os.environ
    port = int(os.environ["PORT"]) if hosted else int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    uvicorn.run(app, host="0.0.0.0" if hosted else "127.0.0.1", port=port)
