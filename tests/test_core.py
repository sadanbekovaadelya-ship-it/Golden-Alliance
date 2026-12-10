"""Быстрые проверки ядра: оценка новостей и расчёт индекса. Работают без интернета.

Запуск из папки проекта:  python -m unittest discover -s tests -v
Рабочая база data/gold.db не затрагивается.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "core"))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="gold_test_")   # на случай, если ядро обратится к базе

import engine  # noqa: E402


def news(title, text=""):
    return dict(id=title, title=title, text=text, source="test", date=datetime(2026, 12, 9, 12, 0))


class EngineTests(unittest.TestCase):
    def test_gold_rise_is_positive(self):
        ev = engine.analyze(news("Золото подорожало до рекордного значения"))
        self.assertTrue(ev["relevant"])
        self.assertGreater(ev["impact"], 0)

    def test_power_outage_is_negative(self):
        ev = engine.analyze(news("Часть Бишкека останется без света: график отключений электроэнергии"))
        self.assertTrue(ev["relevant"])
        self.assertLess(ev["impact"], 0)

    def test_offtopic_is_dropped(self):
        for title in ("Сборная Кыргызстана выиграла матч чемпионата по футболу",
                      "В школах объявили карантин из-за гриппа и ОРВИ"):
            self.assertFalse(engine.analyze(news(title))["relevant"], title)

    def test_impact_is_within_scale(self):
        ev = engine.analyze(news("Резкий скачок цен: золото рекордно обвалилось, дизельное топливо дефицит"))
        self.assertLessEqual(abs(ev["impact"]), 5)

    def test_empty_index_is_zero(self):
        value, contribs = engine.index_at([], {}, datetime(2026, 12, 9))
        self.assertEqual(value, 0)
        self.assertEqual(contribs, [])

    def test_index_stays_in_range(self):
        evs = [engine.analyze(news(f"Отключение электроэнергии в районе {i}, веерные отключения")) for i in range(40)]
        value, _ = engine.index_at(evs, {}, datetime(2026, 12, 9, 18, 0))
        self.assertGreaterEqual(value, -5)
        self.assertLessEqual(value, 5)

    def test_category_weights_sum_to_one(self):
        from rules import CAT_WEIGHT
        self.assertAlmostEqual(sum(CAT_WEIGHT.values()), 1.0)


if __name__ == "__main__":
    unittest.main()
