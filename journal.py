import re
import sqlite3
from dataclasses import dataclass
from datetime import date

from tax_xml import ET, INN, KPP, Expense, Person


@dataclass(frozen=True)
class Record:
    expense: Expense
    payer: Person
    student: Person | None
    filename: str
    payload: bytes

    @classmethod
    def from_xml(cls, payload, schema):
        root = ET.fromstring(payload, ET.XMLParser(resolve_entities=False, no_network=True))
        schema.assertValid(root)
        document = root.find("Документ")
        org = document.find("СвНП/НПЮЛ")
        if org is None or (org.get("ИННЮЛ"), org.get("КПП")) != (INN, KPP):
            raise ValueError("Выберите XML со сведениями Университета ИТМО.")
        rows = document.findall("СведОплОбрУсл")
        if len(rows) != 1 or rows[0].get("ПрФормОбуч") != "1":
            raise ValueError("Можно открыть файл с одной записью об очном обучении.")
        row = rows[0]
        e = Expense(int(document.get("ОтчГод")), row.get("НомерСвед"), row.get("СуммаРасх"),
                    row.get("ПрОбуч") == "1", int(row.get("НомКорр"))).checked()
        if not (2024 <= e.year <= date.today().year and 0 <= e.correction <= 999):
            raise ValueError("Проверьте год и номер корректировки в XML.")
        file_id = root.get("ИдФайл")
        if not re.fullmatch(r"UT_SVOPLOBUCH_[0-9]{4}_[0-9]{4}_[0-9]{19}_[0-9]{8}_[A-Za-z0-9_-]{1,36}", file_id):
            raise ValueError("Проверьте идентификатор файла обмена в XML.")
        student = row.find("Обучаемый")
        if (student is None) != e.self_paid:
            raise ValueError("Проверьте признак оплаты за себя и сведения об обучающемся.")
        return cls(e, read_person(row.find("НППлатОбрУсл")),
                   read_person(student) if student is not None else None, file_id + ".xml", payload)


def read_person(node):
    fio, doc = node.find("ФИО"), node.find("СведДок")
    inn = node.get("ИНН")
    if inn and doc is None:
        method, number, issued = 2, inn, ""
    elif not inn and doc is not None and doc.get("КодВидДок") in ("21", "10"):
        method = 0 if doc.get("КодВидДок") == "21" else 1
        number, issued = doc.get("СерНомДок"), doc.get("ДатаДок")
    else:
        raise ValueError("Форма поддерживает один идентификатор на человека — ИНН или паспорт.")
    return Person(fio.get("Фамилия"), fio.get("Имя"), fio.get("Отчество", ""),
                  node.get("ДатаРожд"), method, number, issued)


class Journal:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS versions (
            year INTEGER NOT NULL, number INTEGER NOT NULL, correction INTEGER NOT NULL,
            caption TEXT NOT NULL, payload BLOB NOT NULL,
            PRIMARY KEY (year, number, correction))""")

    def next_number(self, year):
        n = self.db.execute("SELECT COALESCE(MAX(number),0)+1 FROM versions WHERE year=?", (year,)).fetchone()[0]
        if n > 999999999999:
            raise ValueError("За этот год исчерпаны 12-значные номера сведений.")
        return str(n)

    def latest(self):
        return self.db.execute("""SELECT year, number, correction, caption, payload FROM versions AS v
            WHERE correction = (SELECT MAX(correction) FROM versions
                                WHERE year=v.year AND number=v.number)
            ORDER BY year DESC, number DESC""").fetchall()

    def register(self, record, base=None, *, importing=False):
        e = record.expense
        key = (e.year, int(e.number))
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            latest = self.db.execute("""SELECT correction, payload FROM versions WHERE year=? AND number=?
                                      ORDER BY correction DESC LIMIT 1""", key).fetchone()
            if latest and latest[1] == record.payload:
                return
            if importing:
                existing = self.db.execute("""SELECT payload FROM versions
                                           WHERE year=? AND number=? AND correction=?""",
                                           (*key, e.correction)).fetchone()
                if existing:
                    if existing[0] == record.payload:
                        return
                    raise ValueError("В журнале уже есть другой XML с тем же годом, номером и версией. Сверьте файлы.")
            elif base is None:
                if latest or e.number != self.next_number(e.year) or e.correction != 0:
                    raise ValueError("Нумерация за этот год обновилась. Вернитесь на шаг назад и снова откройте проверку.")
            elif (not latest or latest[1] != base.payload or key != (base.expense.year, int(base.expense.number))
                  or latest[0] == 999 or e.correction not in (latest[0]+1, 999)):
                raise ValueError("В журнале уже есть другая версия. Откройте актуальную запись в журнале.")
            payer = f"{record.payer.surname} {record.payer.name}"
            student = f"{record.student.surname} {record.student.name}" if record.student else "за себя"
            self.db.execute("INSERT INTO versions VALUES (?,?,?,?,?)",
                            (*key, e.correction, f"{payer} · {student}", record.payload))
