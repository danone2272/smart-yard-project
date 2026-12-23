"""Ядро: AHP + балльная оценка + вывод по правилам. Чистые функции, без БД и Flask."""
from itertools import combinations
from . import ahp, scoring
from .rules import RULES, Facts, DB_PRIO

# критерии оценки заявки: (ключ, название, тип, пояснение шкалы)
CRITERIA = [
    ("safety", "Безопасность", "benefit", "10 — серьёзная угроза жизни или здоровью жителей"),
    ("scale", "Масштаб", "benefit", "10 — затронуты жители всего дома или двора"),
    ("urgency", "Срочность", "benefit", "10 — устранить нужно немедленно"),
    ("cost", "Затраты и трудоёмкость", "cost", "10 — очень дорого и долго (чем меньше, тем лучше)"),
]
CRIT_NAMES = [c[1] for c in CRITERIA]
DIRS = [c[2] for c in CRITERIA]
EXPERTS = ["Эксперт 1 · управляющий УК", "Эксперт 2 · технический специалист", "Эксперт 3 · представитель жителей"]


def calc_weights(pairwise):
    """Веса критериев: у каждого эксперта и итоговые (геометрическое среднее матриц)."""
    per = [ahp.analyze_matrix(m) for m in pairwise]
    agg_w, lam, ci, agg_cr = ahp.analyze_matrix(ahp.aggregate_geometric(pairwise))
    return dict(expert_weights=[p[0] for p in per], expert_lambda=[p[1] for p in per],
                expert_cr=[p[3] for p in per], weights=agg_w, agg_cr=agg_cr)


def evaluate(requests, pairwise, scores, ctx):
    """requests — список dict заявок (id,title,cat,addr,master,prio);
    scores[e][a][c] — баллы 1..10; ctx — free_by_cat, master_active, house_active."""
    n_a, n_e, n_c = len(requests), len(scores), len(CRITERIA)
    if n_a < 3:
        raise ValueError("Для сравнения нужно минимум 3 активные заявки")
    if n_e < 3:
        raise ValueError("Нужно минимум 3 эксперта")
    for table in scores:
        for row in table:
            for s in row:
                if not scoring.SCALE_MIN <= s <= scoring.SCALE_MAX:
                    raise ValueError(f"Балл {s} вне шкалы 1..10")
    W = calc_weights(pairwise)
    w = W["weights"]
    warnings = [f"{EXPERTS[e]}: CR = {cr:.3f} > 0.10 — суждения несогласованны."
                for e, cr in enumerate(W["expert_cr"]) if cr > ahp.CR_LIMIT]
    means = [[scoring.mean_score(scores, a, c) for c in range(n_c)] for a in range(n_a)]
    stds = [[scoring.std_score(scores, a, c) for c in range(n_c)] for a in range(n_a)]
    totals = [scoring.weighted_total(means[a], w, DIRS) for a in range(n_a)]
    exp_tot = [[scoring.weighted_total(scores[e][a], w, DIRS) for e in range(n_e)] for a in range(n_a)]
    ranks = scoring.rank_desc(totals)
    kw = scoring.kendall_w([scoring.rank_desc([exp_tot[a][e] for a in range(n_a)]) for e in range(n_e)])
    if kw < 0.5:
        warnings.append(f"Согласованность экспертов низкая (W = {kw:.2f}).")

    facts = []
    for a, r in enumerate(requests):
        f = Facts(r["id"], r["title"], r["cat"] or "", r["addr"] or "", r["master"], r["prio"],
                  *means[a], stds=stds[a], total=totals[a])
        f.free_masters = ctx["free_by_cat"].get(f.cat, [])
        f.free_any = [m for v in ctx["free_by_cat"].values() for m in v]
        f.master_load = ctx["master_active"].get(f.master, 0)
        f.house_active = ctx["house_active"].get(f.addr, 0)
        facts.append(f)
    fired = [[] for _ in facts]
    for rule in RULES:                              # прямой вывод: от фактов к заключениям
        if rule.scope == "alt":
            for a, f in enumerate(facts):
                if rule.check(f):
                    fired[a].append(dict(rule_id=rule.rule_id, name=rule.name, if_text=rule.if_text,
                                         then_text=rule.then_text, detail=rule.detail(f), advice=rule.advice(f)))
                    if rule.sets_priority:
                        f.exp_priority = rule.sets_priority
        else:
            for a, b in combinations(range(n_a), 2):
                if rule.check(facts[a], facts[b]):
                    for x, y in ((a, b), (b, a)):
                        fired[x].append(dict(rule_id=rule.rule_id, name=rule.name, if_text=rule.if_text,
                                             then_text=rule.then_text, detail=rule.detail(facts[x], facts[y]),
                                             advice=rule.advice(facts[x], facts[y])))
    items = []
    for a, r in enumerate(requests):
        items.append(dict(rid=r["id"], title=r["title"], cat=r["cat"], addr=r["addr"], master=r["master"],
                          db_prio=r["prio"], rank=int(round(ranks[a])), total=totals[a], percent=totals[a] * 10,
                          priority=facts[a].exp_priority, mean=means[a], std=stds[a],
                          contrib=scoring.contributions(means[a], w, DIRS), expert_totals=exp_tot[a],
                          fired=fired[a]))
    items.sort(key=lambda i: (i["rank"], i["rid"]))
    top = items[0]
    conclusion = (f"Первой выполнить заявку №{top['rid']} «{top['title']}» "
                  f"(итоговый балл {top['total']:.2f} из 10, приоритет по оценке: {top['priority']}). "
                  "Рекомендуемый порядок: " + " → ".join(f"№{i['rid']}" for i in items) + ".")
    return dict(weights=w, expert_weights=W["expert_weights"], expert_cr=W["expert_cr"], agg_cr=W["agg_cr"],
                kendall_w=kw, warnings=warnings, conclusion=conclusion, items=items)
