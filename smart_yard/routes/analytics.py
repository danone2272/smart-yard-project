import csv
import io
from datetime import datetime
import charts
from flask import Blueprint, render_template, request, session, abort, Response
from collections import Counter
from data import kpi, analytics_data, list_requests, history_hours, requests_for_analysis, is_overdue, MONTHS, STATUS, PRIORITY

bp = Blueprint("analytics", __name__, url_prefix="/analytics")

def recommend(d):
    """Анализ нагрузки по правилам на реальных данных БД (не нейросеть).
    Сюда же можно подключить настоящую ИИ-модель: функция получает dict d и возвращает список строк."""
    if not d["active"]:
        return ["Активных заявок нет — нагрузка нулевая."]
    out = []
    cat, n = d["by_cat"][0]
    out.append(f"Больше всего активных заявок — «{cat}»: {n} из {d['active']}.")
    house = max(d["houses"], key=lambda h: h["active"], default=None)
    if house and house["active"]:
        out.append(f"Самая высокая нагрузка на дом «{house['address']}»: {house['active']} активных заявок.")
    if d["unassigned"]:
        out.append(f"Без назначенного мастера: {d['unassigned']} активных заявок.")
    match = next((m for m in d["free"] if m["cat"] == cat), None)
    if match:
        out.append(f"Рекомендация: направить свободного мастера {match['name']} ({match['specialty']}) на заявки «{cat}».")
    elif d["free"]:
        out.append("Рекомендация: свободные мастера — " + ", ".join(m["name"] for m in d["free"]) + ". Профильного для «" + cat + "» среди них нет.")
    else:
        out.append("Все мастера заняты — стоит рассмотреть привлечение дополнительных специалистов.")
    return out

@bp.route("/")
def index():
    from ai.forecast import Forecaster, human
    from ai.patterns import find_patterns
    d = analytics_data(); allr = requests_for_analysis(); hist = history_hours()
    months = Counter(r["created_at"][:7] for r in allr)
    by_month = [(f"{MONTHS[int(k[5:7]) - 1]} {k[:4]}", n) for k, n in sorted(months.items())[-6:]]
    durations = [(c, n, human(m)) for c, n, m in Forecaster().fit(hist).categories()]
    overdue = sum(is_overdue(r["status"], r["prio"], r["created_at"]) for r in allr)
    patterns = find_patterns(allr, hist) if session.get("admin") else []
    kp = kpi()
    keys = sorted(months)[-6:]
    closed = Counter(r["done_at"][:7] for r in allr if r["status"] == "done" and r["done_at"])
    short = "янв фев мар апр май июн июл авг сен окт ноя дек".split()
    labels = [f"{short[int(k[5:7]) - 1]} {k[:4]}" for k in keys]
    graphs = dict(
        status=charts.donut([(STATUS[k], sum(r["status"] == k for r in allr)) for k in STATUS]),
        prio=charts.donut([(PRIORITY[k], sum(r["prio"] == k for r in allr)) for k in PRIORITY]),
        cats=charts.donut(sorted(Counter(r["cat"] or "Без категории" for r in allr).items(), key=lambda t: -t[1])),
        months=charts.columns([(label, months[k]) for label, k in zip(labels, keys)]),
        trend=charts.lines(labels, [("Поступило", [months[k] for k in keys]), ("Выполнено", [closed[k] for k in keys])]))
    return render_template("analytics.html", d=d, report=recommend(d) if request.args.get("run") else None, by_month=by_month,
                           durations=durations, overdue=overdue, patterns=patterns, kpi=kp, graphs=graphs, human=human)


@bp.route("/export.csv")
def export_csv():
    """Выгрузка всех заявок в CSV (открывается в Excel). Только для администратора."""
    if not session.get("admin"): abort(403)
    buf = io.StringIO(); w = csv.writer(buf, delimiter=";")
    w.writerow(["№", "Обращение", "Категория", "Адрес", "Мастер", "Статус", "Приоритет", "Создана", "Автор"])
    items, _ = list_requests(limit=100000)
    for r in items:
        w.writerow([r["id"], r["title"], r["cat"], r["addr"], r["master"] or "", STATUS[r["status"]], PRIORITY[r["prio"]], r["created"], r["author"]])
    name = f"zayavki_{datetime.now():%Y%m%d}.csv"
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": f"attachment; filename={name}"})
