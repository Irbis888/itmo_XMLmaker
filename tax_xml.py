"""Локальная подготовка учебных сведений КНД 1184045."""
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from lxml import etree as ET


ORG = "Университет ИТМО"
INN, KPP = "7813045547", "781301001"
SIGNER = ("Главный", "Бухгалтер", "Бухгалтерович")
ROUTE = "0087"
# Учебный представитель и фиктивный идентификатор электронной доверенности.
AUTHORITY = "00000000-0000-4000-8000-000000000001"
SCHEMA_PATH = Path(__file__).resolve().with_name("UT_SVOPLOBUCH_1_280_00_05_01_01.xsd")
IDENTIFIERS = ("Паспорт гражданина РФ", "Паспорт иностранного гражданина", "ИНН")


class FieldError(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def checked_date(field, value):
    try:
        day = datetime.strptime(value, "%d.%m.%Y").date()
    except ValueError:
        raise FieldError(field, "Введите существующую дату в формате ДД.ММ.ГГГГ.") from None
    if not 1900 <= day.year or day > date.today():
        raise FieldError(field, "Проверьте год и дату. Дата должна быть не позже сегодняшней.")
    return day


def checked_text(field, value, limit):
    if not 1 <= len(value) <= limit:
        raise FieldError(field, f"Заполните поле. Допустимо до {limit} знаков.")
    if not value.isprintable():
        raise FieldError(field, "Удалите служебные символы.")
    return value


def valid_inn(value):
    if not re.fullmatch(r"(?!00)[0-9]{12}", value):
        return False
    digits = list(map(int, value))
    for pos, weights in [(10, (7,2,4,10,3,5,9,4,6,8)), (11, (3,7,2,4,10,3,5,9,4,6,8))]:
        if sum(a*b for a, b in zip(digits, weights)) % 11 % 10 != digits[pos]:
            return False
    return True


@dataclass(frozen=True)
class Person:
    surname: str
    name: str
    middle: str
    born: str
    method: int
    number: str
    issued: str

    def checked(self):
        checked_text("surname", self.surname, 60)
        checked_text("name", self.name, 60)
        if self.middle:
            checked_text("middle", self.middle, 60)
        born = checked_date("born", self.born)
        number = self.number
        issued = ""
        if self.method == 2:
            if not valid_inn(number):
                raise FieldError("number", "Проверьте 12 цифр ИНН и отсутствие опечаток.")
        else:
            if self.method == 0:
                digits = "".join(number.split())
                if not re.fullmatch("[0-9]{10}", digits):
                    raise FieldError("number", "Введите 4 цифры серии и 6 цифр номера паспорта РФ.")
                number = f"{digits[:2]} {digits[2:4]} {digits[4:]}"
            else:
                checked_text("number", number, 25)
            day = checked_date("issued", self.issued)
            if day < born:
                raise FieldError("issued", "Дата выдачи паспорта раньше даты рождения.")
            issued = day.strftime("%d.%m.%Y")
        return Person(self.surname, self.name, self.middle, born.strftime("%d.%m.%Y"),
                      self.method, number, issued)

    def add_to(self, parent, tag):
        node = ET.SubElement(parent, tag, ДатаРожд=self.born)
        fio = ET.SubElement(node, "ФИО", Фамилия=self.surname, Имя=self.name)
        if self.middle:
            fio.set("Отчество", self.middle)
        if self.method == 2:
            node.set("ИНН", self.number)
        else:
            ET.SubElement(node, "СведДок", КодВидДок=("21", "10")[self.method],
                          СерНомДок=self.number, ДатаДок=self.issued)


@dataclass(frozen=True)
class Expense:
    year: int
    number: str
    amount: str
    self_paid: bool
    correction: int

    def checked(self):
        if not re.fullmatch("[0-9]{1,12}", self.number):
            raise FieldError("number", "Введите номер из учёта ИТМО, от 1 до 12 цифр.")
        amount = "".join(self.amount.split()).replace(",", ".")
        if not re.fullmatch(r"[0-9]{1,13}(\.[0-9]{1,2})?", amount):
            raise FieldError("amount", "Введите сумму в рублях, например 125 000,50.")
        return Expense(self.year, self.number, f"{Decimal(amount):.2f}", self.self_paid,
                       self.correction)


def make_file(expense, payer, student, schema, uid, today):
    file_id = f"UT_SVOPLOBUCH_{ROUTE}_{ROUTE}_{INN}{KPP}_{today:%Y%m%d}_{uid}"
    root = ET.Element("Файл", ИдФайл=file_id, ВерсПрог="ИТМО Вычеты 1.0", ВерсФорм="5.01")
    root.addprevious(ET.Comment(" Учебный файл. Тестовый маршрут, вымышленные подписант и доверенность. "))
    doc = ET.SubElement(root, "Документ", КНД="1184045", ДатаДок=today.strftime("%d.%m.%Y"),
                        КодНО=ROUTE, ОтчГод=str(expense.year))
    ET.SubElement(ET.SubElement(doc, "СвНП"), "НПЮЛ", НаимОрг=ORG, ИННЮЛ=INN, КПП=KPP)
    signer = ET.SubElement(doc, "Подписант", ПрПодп="2")
    ET.SubElement(signer, "ФИО", Фамилия=SIGNER[0], Имя=SIGNER[1], Отчество=SIGNER[2])
    ET.SubElement(signer, "СвПред", НаимДок=AUTHORITY)
    record = ET.SubElement(doc, "СведОплОбрУсл", НомерСвед=expense.number,
                           НомКорр=str(expense.correction), ПрФормОбуч="1",
                           ПрОбуч=str(int(expense.self_paid)), СуммаРасх=expense.amount)
    payer.add_to(record, "НППлатОбрУсл")
    if not expense.self_paid:
        student.add_to(record, "Обучаемый")
    header = b'<?xml version="1.0" encoding="windows-1251"?>\n'
    payload = header + ET.tostring(root.getroottree(), encoding="windows-1251",
                                   pretty_print=True, xml_declaration=False)
    schema.assertValid(ET.fromstring(payload))
    return file_id + ".xml", payload
