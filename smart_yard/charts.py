"""Диаграммы в виде SVG (без интернета и сторонних библиотек): круговая, столбчатая, линейная.
Данные — список пар (подпись, число). Значения всегда подписаны, при наведении есть подсказка."""
from math import cos, sin, pi

from markupsafe import Markup, escape


def _fmt(v):
    return str(int(v)) if float(v).is_integer() else f"{v:.2f}".replace(".", ",")


def _legend(items):
    """items: [(номер цвета, подпись, значение)]."""
    return "".join(f'<span><i style="background:var(--s{c})"></i>{escape(n)} <b>{v}</b></span>' for c, n, v in items)


def donut(pairs, top=5, center=True):
    """Кольцевая (круговая) диаграмма долей. Мелкие доли объединяются в «Другие»."""
    pairs = [(n, v) for n, v in pairs if v > 0]
    if len(pairs) > top + 1:
        pairs = pairs[:top] + [("Другие", sum(v for _, v in pairs[top:]))]
    total = sum(v for _, v in pairs)
    if not total:
        return Markup('<span class="mut">Данных пока нет</span>')
    parts, leg, a = [], [], -pi / 2
    for k, (name, v) in enumerate(pairs, 1):
        share = v / total
        b = a + share * 2 * pi
        tip = f"<title>{escape(name)}: {_fmt(v)} ({share:.0%})</title>"
        if len(pairs) == 1:
            parts.append(f'<circle cx="80" cy="80" r="58" fill="none" stroke="var(--s{k})" stroke-width="30">{tip}</circle>')
        else:
            p = lambda r, t: f"{80 + r * cos(t):.2f} {80 + r * sin(t):.2f}"
            big = int(share > .5)
            parts.append(f'<path d="M{p(73, a)}A73 73 0 {big} 1 {p(73, b)}L{p(43, b)}A43 43 0 {big} 0 {p(43, a)}Z" '
                         f'fill="var(--s{k})" stroke="var(--card)" stroke-width="2">{tip}</path>')
        leg.append((k, name, f"{_fmt(v)} · {share:.0%}"))
        a = b
    return Markup(f'<div class="donut"><svg viewBox="0 0 160 160" width="160" height="160" role="img">{"".join(parts)}'
                  f'<text x="80" y="87" text-anchor="middle" font-size="22" font-weight="700" fill="currentColor">{_fmt(total) if center else ""}</text></svg>'
                  f'<div class="legend col">{_legend(leg)}</div></div>')


def _axis(top, width, height, base):
    out = []
    for i in range(3):
        y = base - height * i / 2
        out.append(f'<line x1="34" x2="{width - 8}" y1="{y}" y2="{y}" stroke="var(--line)"/>'
                   f'<text x="28" y="{y + 4}" text-anchor="end" font-size="11" fill="var(--mut)">{_fmt(top * i / 2)}</text>')
    return "".join(out)


def _top(values):
    m = max(values, default=0)
    return max(2, int(m) + (int(m) % 2 or 2 if m % 2 else 0)) if m else 2


def columns(pairs, width=520):
    """Столбчатая диаграмма."""
    if not pairs:
        return Markup('<span class="mut">Данных пока нет</span>')
    top, h, base = _top([v for _, v in pairs]), 150, 180
    step = (width - 50) / len(pairs)
    w = min(44, step * .6)
    out = [_axis(top, width, h, base)]
    for i, (name, v) in enumerate(pairs):
        x, bh = 38 + i * step + (step - w) / 2, h * v / top
        r = min(4, bh)
        out.append(f'<path d="M{x} {base}v{-(bh - r)}q0 {-r} {r} {-r}h{w - 2 * r}q{r} 0 {r} {r}v{bh - r}z" fill="var(--s1)">'
                   f'<title>{escape(name)}: {_fmt(v)}</title></path>'
                   f'<text x="{x + w / 2}" y="{base - bh - 5}" text-anchor="middle" font-size="11" fill="currentColor">{_fmt(v)}</text>'
                   f'<text x="{x + w / 2}" y="{base + 16}" text-anchor="middle" font-size="11" fill="var(--mut)">{escape(name)}</text>')
    return Markup(f'<svg class="svgchart" viewBox="0 0 {width} 205" role="img">{"".join(out)}</svg>')


def lines(labels, series, width=520):
    """Линейный график. series: [(название, [значения])] — по одному значению на подпись."""
    if not labels:
        return Markup('<span class="mut">Данных пока нет</span>')
    top, h, base = _top([v for _, vals in series for v in vals]), 150, 180
    xs = [width / 2] if len(labels) == 1 else [60 + i * (width - 100) / (len(labels) - 1) for i in range(len(labels))]
    out = [_axis(top, width, h, base)]
    out += [f'<text x="{x}" y="{base + 16}" text-anchor="middle" font-size="11" fill="var(--mut)">{escape(t)}</text>' for x, t in zip(xs, labels)]
    for k, (name, vals) in enumerate(series, 1):
        pts = [(x, base - h * v / top) for x, v in zip(xs, vals)]
        out.append(f'<polyline points="{" ".join(f"{x},{y}" for x, y in pts)}" fill="none" stroke="var(--s{k})" stroke-width="2"/>')
        out += [f'<circle cx="{x}" cy="{y}" r="4.5" fill="var(--s{k})" stroke="var(--card)" stroke-width="2"><title>{escape(name)}, '
                f'{escape(t)}: {_fmt(v)}</title></circle>' for (x, y), t, v in zip(pts, labels, vals)]
    leg = _legend([(k, n, sum(v)) for k, (n, v) in enumerate(series, 1)])
    return Markup(f'<svg class="svgchart" viewBox="0 0 {width} 205" role="img">{"".join(out)}</svg><div class="legend">{leg}</div>')
