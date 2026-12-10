"""SQLite-хранилище: сырые новости, дневные значения показателей, служебные данные.

Оценки не хранятся: движок пересчитывает их при каждом запросе, поэтому правка
весов или словарей в core/rules.py сразу применяется ко всей истории.
"""
import json
import os
import shutil
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

SEED_DB = Path(__file__).parent / "data" / "gold.db"          # база с историей, лежит в репозитории
# На хостинге с постоянным диском задайте DATA_DIR (например /var/data): база будет жить там и переживёт перезапуск.
DB_PATH = Path(os.environ.get("DATA_DIR") or SEED_DB.parent) / "gold.db"
_lock = threading.Lock()


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not DB_PATH.exists() and SEED_DB.exists() and SEED_DB != DB_PATH:
        shutil.copy(SEED_DB, DB_PATH)                          # первый запуск на новом диске: берём готовую историю
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS raw_news (
        id TEXT PRIMARY KEY, title TEXT, text TEXT, link TEXT, source TEXT, published TEXT, fetched TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS indicator (
        id TEXT, day TEXT, value REAL, PRIMARY KEY (id, day))""")
    c.execute("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, created TEXT)""")
    return c


def save_news(items, fetched):
    with _lock, _conn() as c:
        c.executemany(
            "INSERT OR IGNORE INTO raw_news VALUES (:id, :title, :text, :link, :source, :published, :fetched)",
            [{**n, "fetched": fetched} for n in items])
        return c.total_changes


def load_news(days=90):
    """Новости за последние `days` дней; days=None даёт всю накопленную историю."""
    since = "0000" if days is None else (datetime.now() - timedelta(days=days + 1)).date().isoformat()
    with _lock, _conn() as c:
        rows = c.execute("SELECT * FROM raw_news WHERE published >= ?", (since,)).fetchall()
    return [dict(r) for r in rows]


def news_stats():
    """Сколько новостей в базе, за какой период и по годам (для пометки покрытия на графике)."""
    with _lock, _conn() as c:
        total, first, last = c.execute("SELECT COUNT(*), MIN(published), MAX(published) FROM raw_news").fetchone()
        years = {r[0]: r[1] for r in c.execute(
            "SELECT substr(published, 1, 4), COUNT(*) FROM raw_news GROUP BY 1 ORDER BY 1")}
    return {"total": total, "first": first, "last": last, "by_year": years}


def save_indicators(series):
    with _lock, _conn() as c:
        c.executemany("INSERT OR REPLACE INTO indicator VALUES (?, ?, ?)",
                      [(k, day, v) for k, rows in series.items() for day, v in rows])


def load_indicators():
    """{id: [(datetime начала дня, value)]} по возрастанию дат."""
    out = {}
    with _lock, _conn() as c:
        for r in c.execute("SELECT id, day, value FROM indicator ORDER BY day"):
            out.setdefault(r["id"], []).append((datetime.fromisoformat(r["day"]), r["value"]))
    return out


def get_user(login):
    with _lock, _conn() as c:
        return c.execute("SELECT id, login, password_hash FROM users WHERE login = ?", (login,)).fetchone()


def add_user(login, password_hash):
    """Добавляет пользователя; если такой логин уже есть, ничего не делает (UNIQUE + OR IGNORE)."""
    with _lock, _conn() as c:
        c.execute("INSERT OR IGNORE INTO users (login, password_hash, created) VALUES (?, ?, ?)",
                  (login, password_hash, datetime.now().isoformat(timespec="seconds")))


def set_kv(key, value):
    with _lock, _conn() as c:
        c.execute("INSERT OR REPLACE INTO kv VALUES (?, ?)", (key, json.dumps(value, ensure_ascii=False)))


def get_kv(key, default=None):
    with _lock, _conn() as c:
        r = c.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return json.loads(r["value"]) if r else default
