"""Тесты экспертного модуля: python -m unittest tests.test_expert -v (из папки smart_yard)."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import data
from expert_system import ahp, scoring, store
from expert_system.engine import CRITERIA, EXPERTS, calc_weights, evaluate
from expert_system.demo import demo_pairwise


class TestMath(unittest.TestCase):
    def test_ahp_known(self):
        w, lam, ci, cr = ahp.analyze_matrix([[1, 2, 6], [1 / 2, 1, 3], [1 / 6, 1 / 3, 1]])
        self.assertAlmostEqual(w[0], 0.6, 4); self.assertAlmostEqual(lam, 3.0, 4); self.assertAlmostEqual(cr, 0.0, 4)

    def test_weights(self):
        W = calc_weights(demo_pairwise())
        self.assertAlmostEqual(sum(W["weights"]), 1.0, 9)
        self.assertTrue(all(cr <= 0.1 for cr in W["expert_cr"]) and W["agg_cr"] <= 0.1)

    def test_scoring(self):
        self.assertEqual(scoring.normalize(3, "cost"), 8)
        self.assertEqual(scoring.rank_desc([5, 7, 7, 1]), [3.0, 1.5, 1.5, 4.0])
        self.assertAlmostEqual(scoring.kendall_w([[1, 2, 3]] * 3), 1.0)
        with self.assertRaises(ValueError): scoring.normalize(11, "benefit")


class TestApp(unittest.TestCase):
    def setUp(self):                      # свежая БД для каждого теста
        self.tmp = tempfile.TemporaryDirectory()
        data.DB_PATH = os.path.join(self.tmp.name, "t.db")
        from app import create_app
        self.app = create_app(); self.app.config["TESTING"] = True; self.app.config["CSRF_ENABLED"] = False

    def tearDown(self):
        self.tmp.cleanup()

    def test_flow(self):
        c = self.app.test_client()
        self.assertEqual(c.get("/expert/").status_code, 302)             # без входа — на страницу входа
        self.assertEqual(c.post("/expert/calc").status_code, 302)
        c.post("/admin/login", data={"user": "admin", "password": "admin123"})
        self.assertEqual(c.get("/expert/").status_code, 200)
        r = c.post("/expert/calc", follow_redirects=True)                # оценок ещё нет
        self.assertIn("Не все оценки", r.get_data(as_text=True))
        c.post("/expert/demo")
        r = c.post("/expert/calc")
        self.assertEqual(r.status_code, 302)
        page = c.get(r.headers["Location"]).get_data(as_text=True)
        for text in ("Заключение", "Таблица результатов", "Рекомендации по заявкам", "Объяснение результата"):
            self.assertIn(text, page)
        self.assertIn("[R1]", page)
        self.assertIn("Первой выполнить", page)
        self.assertEqual(c.get("/expert/history").status_code, 200)
        self.assertEqual(c.get("/expert/scores?e=1").status_code, 200)
        self.assertEqual(c.get("/expert/weights?e=2").status_code, 200)

    def test_db_matches_engine(self):
        with self.app.app_context():
            reqs = store.candidates(); store.fill_demo(reqs)
            sc = store.get_scores(reqs)
            res = evaluate(reqs, store.get_pairwise(), sc, store.context())
            sid = store.save_session(reqs, sc, res)
            back = store.load_session(sid)
            self.assertEqual([i["rid"] for i in res["items"]], [i["rid"] for i in back["items"]])
            self.assertAlmostEqual(res["items"][0]["total"], back["items"][0]["total"])
            # ручной пересчёт итогового балла первой заявки
            it = res["items"][0]; w = res["weights"]
            exp = sum(wj * (m if CRITERIA[j][2] == "benefit" else 11 - m) for j, (wj, m) in enumerate(zip(w, it["mean"])))
            self.assertAlmostEqual(it["total"], exp, 9)
            print("\nweights", [round(x, 3) for x in w], "W", round(res["kendall_w"], 3), "CRs", [round(x, 3) for x in res["expert_cr"]])
            for i in res["items"]:
                print(i["rank"], i["rid"], i["title"], round(i["total"], 3), i["priority"], i["db_prio"], [f["rule_id"] for f in i["fired"]])
            print(res["conclusion"])

    def test_bad_scores(self):
        c = self.app.test_client(); c.post("/admin/login", data={"user": "admin", "password": "admin123"})
        r = c.post("/expert/scores?e=0", data={}, follow_redirects=True)
        self.assertIn("ничего не сохранено", r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
