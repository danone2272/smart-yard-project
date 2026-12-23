"""Тесты ИИ-модулей.  python -m unittest tests.test_ai -v"""
import os
import tempfile
import unittest

import data
from ai import datasets, db as aidb, evaluation, reviews as rv
from ai.models import Dispatcher, Sentiment


class AiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd, cls.path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        data.DB_PATH = cls.path; data.init_db()

    @classmethod
    def tearDownClass(cls):
        os.remove(cls.path)

    def setUp(self):
        aidb.remove_demo_reviews(self.path)

    def test_dispatcher_categories_and_priority(self):
        d = Dispatcher().fit([])
        r = d.predict("Прорвало трубу в подвале, вода хлещет")
        self.assertEqual(r["category"], "Сантехника"); self.assertEqual(r["priority"], "high")
        self.assertTrue(r["why_cat"]); self.assertTrue(r["similar"]); self.assertFalse(r["uncertain"])
        self.assertEqual(d.predict("В лифте застряли люди")["category"], "Лифты")
        self.assertEqual(d.predict("Не горит фонарь во дворе")["category"], "Освещение")

    def test_unknown_text_is_flagged(self):
        d = Dispatcher().fit([])
        self.assertTrue(d.predict("???")["empty"])
        self.assertTrue(d.predict("Хочу пожаловаться на соседей сверху")["uncertain"])

    def test_three_datasets_quality(self):
        sets, _ = evaluation.dispatcher_report(self.path)
        self.assertEqual(len(sets), 3)
        by = {s["name"][0]: s for s in sets}
        self.assertGreaterEqual(by["1"]["cat_acc"], 0.9); self.assertGreaterEqual(by["2"]["cat_acc"], 0.85)
        self.assertGreater(by["2"]["cat_acc"], by["2"]["baseline"] * 3)
        self.assertGreaterEqual(by["3"]["cat_acc"], 0.6)       # трудный набор: ниже, но заметно лучше угадывания
        self.assertLess(by["3"]["cat_acc"], by["2"]["cat_acc"])

    def test_sentiment(self):
        s = Sentiment().fit()
        self.assertEqual(s.predict("Отлично сделали, спасибо")["label_id"], 1)
        self.assertEqual(s.predict("Ужасное качество, мастер не пришёл")["label_id"], 0)
        hard = evaluation.sentiment_report(self.path)[0][-1]                     # трудный набор: ниже типового — это ожидаемо
        self.assertLess(hard["acc"], 0.9); self.assertGreater(hard["acc"], 0.4)
        sets, notes = evaluation.sentiment_report(self.path)
        self.assertEqual(len(sets), 2); self.assertTrue(notes)                   # без отзывов в БД набор 1 пропущен
        self.assertGreaterEqual(sets[0]["acc"], 0.9)

    def test_demo_reviews_summary_and_evaluation(self):
        self.assertEqual(aidb.load_demo_reviews(self.path), 24)
        self.assertEqual(aidb.load_demo_reviews(self.path), 0)                   # повторно не дублируется
        con = aidb.connect(self.path); ms, revs = aidb.load_masters(con), aidb.load_reviews(con); con.close()
        summ = rv.summarize(Sentiment().fit(), revs, [m["name"] for m in ms])
        self.assertEqual(summ["Серик Бейсенов"]["level"], "good")
        self.assertEqual(summ["Дмитрий Ким"]["level"], "bad")
        self.assertEqual(summ["Алексей Иванов"]["level"], "warn")
        self.assertTrue(summ["Ербол Касымов"]["mismatches"])                     # 5 звёзд, но текст ругает
        self.assertEqual(len(evaluation.sentiment_report(self.path)[0]), 3)
        aidb.remove_demo_reviews(self.path)
        con = aidb.connect(self.path); self.assertEqual(aidb.load_reviews(con), []); con.close()

    def test_recommendation(self):
        d = Dispatcher().fit([]); con = aidb.connect(self.path); ms = aidb.load_masters(con); con.close()
        cands, w = d.recommend(ms, "Сантехника", "high")
        self.assertEqual(cands[0]["name"], "Алексей Иванов"); self.assertAlmostEqual(sum(w.values()), 1.0)
        cands, _ = d.recommend(ms, "Озеленение", "mid")                          # мастера нужной специальности нет
        self.assertTrue(all(c["match"] == 0 for c in cands))

    def test_assign_master(self):
        con = aidb.connect(self.path); new = next(r for r in aidb.load_requests(con) if r["status"] == "new"); con.close()
        aidb.assign_master(self.path, new["id"], "Алексей Иванов")
        con = aidb.connect(self.path); r = con.execute("SELECT master,status FROM requests WHERE id=?", (new["id"],)).fetchone(); con.close()
        self.assertEqual((r["master"], r["status"]), ("Алексей Иванов", "work"))
        with self.assertRaises(ValueError): aidb.assign_master(self.path, 99999, "Алексей Иванов")

    def test_datasets_are_disjoint(self):
        train = {t for t, _, _ in datasets.TRAIN_REQUESTS}
        self.assertFalse(train & {t for t, _, _ in datasets.TEST_TYPICAL + datasets.TEST_HARD})
        train = {t for t, _ in datasets.TRAIN_REVIEWS}
        self.assertFalse(train & {t for t, _ in datasets.REVIEWS_TYPICAL + datasets.REVIEWS_HARD})


if __name__ == "__main__":
    unittest.main()
