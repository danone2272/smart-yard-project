"""Экспертная оценка заявок: веса критериев (AHP), оценки экспертов, расчёт, история, рекомендации."""
import charts
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, session
from routes.admin import login_required
from data import STATUS, PRIORITY
from expert_system import store, ahp
from expert_system.engine import CRITERIA, CRIT_NAMES, EXPERTS, calc_weights, evaluate
from expert_system.rules import RULES
from expert_system.demo import PAIRS

bp = Blueprint("expert", __name__, url_prefix="/expert")
SAATY = [("1/9", 1 / 9), ("1/8", 1 / 8), ("1/7", 1 / 7), ("1/6", 1 / 6), ("1/5", 1 / 5), ("1/4", 1 / 4), ("1/3", 1 / 3),
         ("1/2", 1 / 2), ("1", 1), ("2", 2), ("3", 3), ("4", 4), ("5", 5), ("6", 6), ("7", 7), ("8", 8), ("9", 9)]


def _expert_arg():
    e = request.args.get("e", 0, type=int)
    return e if 0 <= e < len(EXPERTS) else 0


def _graphs(res):
    """Диаграммы результата: веса критериев и итоговые баллы заявок."""
    if not res:
        return None
    return dict(weights=charts.donut([(n, round(w, 3)) for n, w in zip(CRIT_NAMES, res["weights"])], center=False),
                totals=charts.columns([(f"№{i['rid']}", round(i["total"], 2)) for i in res["items"][:12]], width=640))


def _common():
    return dict(CRITERIA=CRITERIA, CRIT_NAMES=CRIT_NAMES, EXPERTS=EXPERTS, STATUS=STATUS, PRIORITY=PRIORITY)


@bp.route("/")
def index():
    sid = store.last_session_id()
    pw = store.get_pairwise()
    reqs = store.candidates()
    filled = sum(v is not None for t in store.get_scores(reqs) for row in t for v in row)
    res = store.load_session(sid) if sid else None
    return render_template("expert.html", res=res, graphs=_graphs(res), W=calc_weights(pw),
                           RULES=RULES, filled=filled, total_cells=len(EXPERTS) * len(reqs) * len(CRITERIA),
                           n_req=len(reqs), **_common())


@bp.route("/scores", methods=["GET", "POST"])
def scores():
    e, reqs = _expert_arg(), store.candidates()
    if request.method == "POST":
        if not session.get("admin"):             # смотреть можно всем, сохранять — только админу
            return redirect(url_for("admin.login", next=request.path))
        vals, bad = {}, False
        for q in reqs:
            for c in range(len(CRITERIA)):
                v = request.form.get(f"s_{q['id']}_{c}", type=float)
                if v is None or not 1 <= v <= 10:
                    bad = True
                else:
                    vals[(q["id"], c)] = v
        if bad:
            flash("Все баллы должны быть числами от 1 до 10 — ничего не сохранено.")
        else:
            store.save_scores(e, vals)
            flash(f"Оценки «{EXPERTS[e]}» сохранены.")
        return redirect(url_for("expert.scores", e=e))
    sc = store.get_scores(reqs)[e]
    return render_template("expert_scores.html", e=e, reqs=reqs, sc=sc, **_common())


@bp.route("/weights", methods=["GET", "POST"])
def weights():
    e = _expert_arg()
    if request.method == "POST":
        if not session.get("admin"):             # смотреть можно всем, сохранять — только админу
            return redirect(url_for("admin.login", next=request.path))
        try:
            up = {pair: float(request.form[f"p{k}"]) for k, pair in enumerate(PAIRS)}
            m = ahp.matrix_from_upper(len(CRITERIA), up)
            ahp.validate_matrix(m)
        except (KeyError, ValueError):
            abort(400)
        store.save_pairwise(e, m)
        flash(f"Матрица «{EXPERTS[e]}» сохранена.")
        return redirect(url_for("expert.weights", e=e))
    pw = store.get_pairwise()
    cur = [min(SAATY, key=lambda o: abs(o[1] - pw[e][i][j]))[1] for i, j in PAIRS]
    one = ahp.analyze_matrix(pw[e])
    return render_template("expert_weights.html", e=e, SAATY=SAATY, cur=cur, PAIRS=PAIRS, W=calc_weights(pw),
                           one=one, pw=pw, **_common())


@bp.route("/demo", methods=["POST"])
@login_required
def demo():
    store.fill_demo(store.candidates())
    flash("Демо-оценки трёх экспертов заполнены. Замените их реальными оценками.")
    return redirect(url_for("expert.index"))


@bp.route("/calc", methods=["POST"])
@login_required
def calc():
    reqs = store.candidates()
    sc = store.get_scores(reqs)
    if any(v is None for t in sc for row in t for v in row):
        flash("Не все оценки выставлены: заполните форму оценок для каждого эксперта.")
        return redirect(url_for("expert.index"))
    try:
        res = evaluate(reqs, store.get_pairwise(), sc, store.context())
    except ValueError as ex:
        flash(str(ex))
        return redirect(url_for("expert.index"))
    sid = store.save_session(reqs, sc, res)
    return redirect(url_for("expert.view", sid=sid))


@bp.route("/history")
def history():
    flt = {k: request.args.get(k, "").strip() for k in ("q", "date_from", "date_to")}
    return render_template("expert_history.html", sessions=store.list_sessions(**flt), **flt)


@bp.route("/history/<int:sid>")
def view(sid):
    res = store.load_session(sid) or abort(404)
    return render_template("expert_view.html", res=res, graphs=_graphs(res), **_common())


@bp.route("/history/<int:sid>/delete", methods=["POST"])
@login_required
def delete(sid):
    store.delete_session(sid)
    return redirect(url_for("expert.history"))
