"""Отчёты для выгрузки: заявки и результаты экспертной оценки в Excel, Word или CSV."""
import csv
import io

from data import list_requests, STATUS, PRIORITY
from expert_system import store

FORMATS = {"xlsx": "Excel (.xlsx)", "docx": "Word (.docx)", "csv": "CSV (.csv)"}
KINDS = {"requests": "Заявки жителей", "expert": "Результаты экспертной оценки"}


def build_table(kind):
    """Возвращает (заголовок, шапка, строки, заключение)."""
    if kind == "expert":
        sid = store.last_session_id()
        res = store.load_session(sid) if sid else None
        head = ["Место", "№ заявки", "Заявка", "Адрес", "Балл", "Приоритет", "Рекомендации"]
        if not res:
            return KINDS[kind], head, [], "Расчётов пока нет."
        rows = [[i["rank"], i["rid"], i["title"], i["addr"], round(i["total"], 2), i["priority"],
                 " ".join(f["advice"] for f in i["fired"]) or "—"] for i in res["items"]]
        return f"{KINDS[kind]} от {res['created_at']}", head, rows, res["conclusion"]
    items, _ = list_requests(limit=100000)
    head = ["№", "Обращение", "Категория", "Адрес", "Мастер", "Статус", "Приоритет", "Создана"]
    rows = [[r["id"], r["title"], r["cat"], r["addr"], r["master"] or "", STATUS[r["status"]], PRIORITY[r["prio"]], r["created"]] for r in items]
    return KINDS[kind], head, rows, f"Всего заявок: {len(rows)}"


def _safe(v):
    """Текст, начинающийся с =, +, -, @, не должен выполняться в таблице как формула."""
    return "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v


def make_file(kind, fmt):
    """Возвращает (имя файла, содержимое в байтах)."""
    title, head, rows, note = build_table(kind)
    buf = io.BytesIO()
    if fmt == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font
        wb = Workbook(); ws = wb.active; ws.title = "Отчёт"
        ws.append(head)
        for row in rows:
            ws.append([_safe(v) for v in row])
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(60, max(len(str(c.value or "")) for c in col) + 2)
        ws.append([]); ws.append([_safe(note)])
        wb.save(buf)
    elif fmt == "docx":
        from docx import Document
        from docx.enum.section import WD_ORIENT
        from docx.shared import Pt
        doc = Document()
        sec = doc.sections[0]
        sec.orientation = WD_ORIENT.LANDSCAPE
        sec.page_width, sec.page_height = sec.page_height, sec.page_width
        doc.styles["Normal"].font.size = Pt(10)
        doc.add_heading(title, 1); doc.add_paragraph(note)
        table = doc.add_table(rows=1, cols=len(head)); table.style = "Light Grid Accent 1"
        for i, h in enumerate(head):
            table.rows[0].cells[i].text = h
        for row in rows:
            for cell, v in zip(table.add_row().cells, row):
                cell.text = str(v)
        doc.save(buf)
    else:
        text = io.StringIO(); w = csv.writer(text, delimiter=";")
        w.writerow(head)
        w.writerows([[_safe(v) for v in row] for row in rows])
        buf.write(("\ufeff" + text.getvalue()).encode("utf-8"))
    return f"{'zayavki' if kind == 'requests' else 'expert'}_report.{fmt}", buf.getvalue()
