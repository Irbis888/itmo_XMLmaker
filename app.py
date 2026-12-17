import sys
import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal
from html import escape
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QIODevice, QSaveFile, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSpinBox, QStackedWidget, QTextBrowser,
    QVBoxLayout, QWidget,
)

from tax_xml import (
    ET, Expense, FieldError, IDENTIFIERS, INN, KPP, ORG, Person, ROUTE,
    SCHEMA_PATH, SIGNER, make_file,
)
from journal import Journal, Record


STYLE = """
QWidget { color: #172f49; font-family: 'Segoe UI'; font-size: 15px; }
QWidget#main, QScrollArea, QWidget#page { background: #ffffff; }
QFrame#rail { background: #eaf1f8; border-right: 1px solid #d5e0eb; }
QLabel#brand { font-size: 22px; font-weight: 700; color: #194879; }
QLabel#title { font-size: 27px; font-weight: 650; }
QLabel#muted { color: #455f78; }
QLabel#step { padding: 9px 10px; color: #51677c; }
QLabel#step[active="true"] { background: #fff; color: #135899; border-radius: 6px; font-weight: 700; }
QLabel#error { color: #9c2c19; }
QLineEdit, QComboBox, QSpinBox { background: white; border: 1px solid #97aabd; border-radius: 5px; padding: 5px 8px; min-height: 23px; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 2px solid #2164ae; }
QListView#choices { background: white; color: #172f49; border: 1px solid #97aabd; selection-background-color: #dcecff; selection-color: #102e4c; }
QListView#choices::item { background: white; color: #172f49; padding: 5px 8px; }
QListView#choices::item:selected, QListView#choices::item:hover { background: #dcecff; color: #102e4c; }
QPushButton { background: white; border: 1px solid #9db1c5; border-radius: 6px; padding: 7px 14px; }
QPushButton:hover { background: #eaf2fa; }
QPushButton#primary { color: white; background: #165a99; border-color: #165a99; font-weight: 600; }
QPushButton#primary:hover { background: #104879; }
QPushButton:focus { border: 2px solid #152f4a; }
QTextBrowser, QPlainTextEdit { background: #f7fafc; border: 1px solid #d2dfe9; border-radius: 6px; padding: 6px; }
"""


def label(text, style=""):
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(True)
    w.setObjectName(style)
    return w


def line(hint=""):
    w = QLineEdit()
    w.setPlaceholderText(hint)
    return w


def combo(options):
    w = QComboBox()
    view = QListView()
    view.setObjectName("choices")
    w.setView(view)
    w.addItems(options)
    return w


class FormPage(QWidget):
    def __init__(self, hint):
        super().__init__()
        self.setObjectName("page")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(2, 0, 8, 8)
        self.box.setSpacing(16)
        self.box.addWidget(label(hint, "muted"))
        self.form = QFormLayout()
        self.form.setSpacing(12)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.box.addLayout(self.form)
        self.box.addStretch()

    def add(self, caption, field):
        name = label(caption)
        name.setBuddy(field)
        field.setAccessibleName(caption)
        self.form.addRow(name, field)


class ExpensePage(FormPage):
    def __init__(self):
        super().__init__("Введите сумму из учёта ИТМО. Для исправления откройте прежнюю запись в журнале.")
        self.year = QSpinBox()
        self.year.setRange(2024, date.today().year)
        self.year.setValue(date.today().year)
        self.number = label("Приложение присвоит номер за выбранный год")
        self.amount = line("Например, 125 000,50")
        self.who = combo(["За другого человека", "За себя"])
        self.correction = label("0 — первичные сведения")
        self.add("Год оплаты", self.year)
        self.add("Номер сведений", self.number)
        self.add("Расходы за год, ₽", self.amount)
        self.add("За кого заплатили", self.who)
        self.add("Форма обучения", label("Очная"))
        self.add("Номер корректировки", self.correction)
        self.demo = QPushButton("Заполнить вымышленный пример")
        self.box.insertWidget(2, self.demo, alignment=Qt.AlignmentFlag.AlignLeft)

    def read(self, number="1", correction=0):
        return Expense(self.year.value(), number, self.amount.text(),
                       self.who.currentIndex() == 1, correction).checked()


class PersonPage(FormPage):
    def __init__(self, hint):
        super().__init__(hint)
        for key, caption in [("surname", "Фамилия"), ("name", "Имя"), ("middle", "Отчество"),
                             ("born", "Дата рождения")]:
            w = line({"middle": "Если есть", "born": "ДД.ММ.ГГГГ"}.get(key, ""))
            setattr(self, key, w)
            self.add(caption, w)
        self.method = combo(IDENTIFIERS)
        self.add("Идентификация", self.method)
        self.number = line()
        self.issued = line("ДД.ММ.ГГГГ")
        self.add("Серия и номер", self.number)
        self.add("Дата выдачи", self.issued)
        self.method.currentIndexChanged.connect(self.change_method)
        self.change_method(0)

    def change_method(self, index):
        caption = "ИНН" if index == 2 else "Серия и номер"
        self.form.labelForField(self.number).setText(caption)
        self.number.setAccessibleName(caption)
        self.number.clear()
        self.issued.clear()
        self.number.setPlaceholderText(("00 00 000000", "Как в паспорте", "12 цифр")[index])
        self.form.setRowVisible(self.issued, index != 2)

    def read(self):
        return Person(self.surname.text().strip(), self.name.text().strip(), self.middle.text().strip(),
                      self.born.text().strip(), self.method.currentIndex(), self.number.text().strip(),
                      self.issued.text().strip()).checked()

    def fill(self, person):
        self.method.setCurrentIndex(person.method)
        for key in ("surname", "name", "middle", "born", "number", "issued"):
            getattr(self, key).setText(getattr(person, key))


def person_summary(p):
    fio = " ".join(filter(None, (p.surname, p.name, p.middle)))
    doc = f"{IDENTIFIERS[p.method]} · {p.number}"
    if p.issued:
        doc += f" · выдан {p.issued}"
    return f"{escape(fio)} · {p.born}<br>{escape(doc)}"


class Window(QWidget):
    titles = ("Сведения об оплате", "Плательщик", "Обучающийся", "Проверка сведений")

    def __init__(self, schema, journal):
        super().__init__()
        self.schema = schema
        self.journal = journal
        self.base = None
        self.annulling = False
        self.snapshot = self.payload = self.filename = None
        self.setWindowTitle("ИТМО · Сведения об оплате обучения")
        self.setObjectName("main")
        self.resize(960, 670)
        self.setMinimumSize(720, 490)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        rail = QFrame(objectName="rail")
        rail.setFixedWidth(213)
        side = QVBoxLayout(rail)
        side.setContentsMargins(18, 30, 18, 24)
        side.addWidget(label("ИТМО", "brand"))
        side.addWidget(label("Вычет за обучение", "muted"))
        side.addSpacing(28)
        self.steps = []
        for caption in ("Оплата", "Плательщик", "Обучающийся", "Проверка"):
            step = label(caption, "step")
            side.addWidget(step)
            self.steps.append(step)
        side.addStretch()
        history = QPushButton("Журнал сведений")
        history.clicked.connect(self.open_journal)
        side.addWidget(history)
        self.new_button = QPushButton("Новые сведения")
        self.new_button.clicked.connect(self.start_new)
        side.addWidget(self.new_button)
        side.addWidget(label("Учебный режим\nКНД 1184045", "muted"))
        layout.addWidget(rail)
        body = QVBoxLayout()
        body.setContentsMargins(28, 26, 28, 22)
        body.setSpacing(14)
        layout.addLayout(body, 1)
        self.heading = label("", "title")
        body.addWidget(self.heading)
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        self.expense = ExpensePage()
        self.payer = PersonPage("Укажите человека, на которого оформляются сведения об оплате.")
        self.student = PersonPage("Введите данные человека, который проходил обучение.")
        for page in (self.expense, self.payer, self.student):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
        self.review = QTextBrowser()
        self.review.setAccessibleName("Сводка сведений перед сохранением")
        self.stack.addWidget(self.review)
        self.status = label("", "error")
        body.addWidget(self.status)
        buttons = QHBoxLayout()
        body.addLayout(buttons)
        self.back = QPushButton("Назад")
        self.raw = QPushButton("Показать XML")
        self.forward = QPushButton(objectName="primary")
        self.forward.setDefault(True)
        buttons.addWidget(self.back)
        buttons.addWidget(self.raw)
        buttons.addStretch()
        buttons.addWidget(self.forward)
        self.back.clicked.connect(self.previous)
        self.forward.clicked.connect(self.advance)
        self.raw.clicked.connect(self.show_raw)
        self.expense.demo.clicked.connect(self.load_demo)
        self.expense.who.currentIndexChanged.connect(
            lambda value: self.steps[2].setHidden(value == 1))
        self.go(0)

    def go(self, page):
        self.stack.setCurrentIndex(page)
        self.heading.setText(self.titles[page])
        self.status.clear()
        self.status.hide()
        self.back.setVisible(page > 0 and not self.annulling and not (self.base and self.base.expense.correction == 999))
        self.raw.setVisible(page == 3)
        self.forward.setText("Сохранить XML…" if page == 3 else "Далее")
        for i, step in enumerate(self.steps):
            step.setHidden(i == 2 and self.expense.who.currentIndex() == 1)
            step.setProperty("active", i == page)
            step.style().unpolish(step)
            step.style().polish(step)
        first = (self.expense.year, self.payer.surname, self.student.surname, self.review)[page]
        first.setFocus()

    def previous(self):
        index = self.stack.currentIndex()
        self.go(1 if index == 3 and self.expense.who.currentIndex() == 1 else index - 1)

    def advance(self):
        index = self.stack.currentIndex()
        if index == 3:
            self.save()
            return
        page = (self.expense, self.payer, self.student)[index]
        try:
            page.read()
        except FieldError as err:
            field = getattr(page, err.field)
            self.status.setText(f"{field.accessibleName()}. {err}")
            self.status.show()
            field.setFocus()
            return
        next_page = 3 if index == 1 and self.expense.who.currentIndex() == 1 else index + 1
        if next_page == 3:
            try:
                self.prepare()
            except (ValueError, ET.Error, sqlite3.Error) as err:
                QMessageBox.warning(self, "Проверка сведений", f"Не удалось сформировать XML по схеме ФНС.\n{err}")
                return
        self.go(next_page)

    def prepare(self):
        year = self.expense.year.value()
        number = self.base.expense.number if self.base else self.journal.next_number(year)
        correction = self.base.expense.correction if self.base else 0
        e, payer = self.expense.read(number, correction), self.payer.read()
        student = None if e.self_paid else self.student.read()
        unchanged = self.base and (e, payer, student) == (self.base.expense, self.base.payer, self.base.student)
        if self.annulling:
            e = replace(e, correction=999)
        elif self.base and not unchanged:
            if correction >= 998:
                raise ValueError("Для этой записи исчерпаны номера исправлений.")
            e = replace(e, correction=correction + 1)
        key = (e, payer, student, date.today())
        if unchanged and not self.annulling:
            self.filename, self.payload = self.base.filename, self.base.payload
        elif key != self.snapshot:
            self.filename, self.payload = make_file(e, payer, student, self.schema, uuid4().hex, key[-1])
        self.snapshot = key
        total = f"{Decimal(e.amount):,.2f}".replace(",", " ").replace(".", ",")
        correction = {0: "Первичные сведения", 999: "Аннулирование"}.get(e.correction, f"Корректировка № {e.correction}")
        details = [
            ("Оплата", f"<b>{total} ₽</b> за {e.year} год · № {e.number}<br>{correction} · Очная форма"),
            ("Плательщик", person_summary(payer)),
            ("Обучающийся", "Плательщик оплатил своё обучение." if e.self_paid else person_summary(student)),
            ("Организация", f"{ORG} · ИНН {INN} · КПП {KPP}"),
            ("Учебный подписант", " ".join(SIGNER) + f"<br>Представитель по учебной доверенности · тестовая инспекция {ROUTE}"),
        ]
        html = "".join(f"<h3>{title}</h3><p>{value}</p>" for title, value in details)
        self.review.setHtml("<style>h3 {color:#18598b; margin:9px 0 2px} p {margin:0 0 9px}</style>"
                            + html + "<p><b>XML прошёл проверку по схеме ФНС. Файл предназначен для демонстрации.</b></p>")

    def show_raw(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("XML · КНД 1184045 · Windows-1251")
        dialog.resize(870, 540)
        layout = QVBoxLayout(dialog)
        viewer = QPlainTextEdit()
        viewer.setReadOnly(True)
        viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        viewer.setStyleSheet("font: 14px Consolas;")
        viewer.setPlainText(self.payload.decode("windows-1251"))
        layout.addWidget(viewer)
        close = QDialogButtonBox()
        close.addButton("Закрыть", QDialogButtonBox.ButtonRole.RejectRole)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.exec()

    def save(self):
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку для учебного XML", str(SCHEMA_PATH.parent))
        if not folder:
            return
        dest = Path(folder) / self.filename
        try:
            e, payer, student, _ = self.snapshot
            record = Record(e, payer, student, self.filename, self.payload)
            self.journal.register(record, self.base)
            self.set_base(record)
            if dest.exists():
                if dest.read_bytes() != self.payload:
                    raise OSError("В папке есть другой файл с этим именем. Выберите другую папку.")
            else:
                out = QSaveFile(str(dest))
                if not out.open(QIODevice.OpenModeFlag.WriteOnly):
                    raise OSError(out.errorString())
                if out.write(self.payload) != len(self.payload):
                    out.cancelWriting()
                    raise OSError("Не удалось записать файл целиком.")
                if not out.commit():
                    raise OSError(out.errorString())
        except (ValueError, sqlite3.Error) as err:
            QMessageBox.warning(self, "Журнал сведений", str(err))
            return
        except OSError as err:
            QMessageBox.warning(self, "Сохранение XML", f"Версия сохранена в журнале. Выберите папку повторно.\n{err}")
            return
        box = QMessageBox(QMessageBox.Icon.Information, "Файл сохранён", str(dest), parent=self)
        new = box.addButton("Новые сведения", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Остаться на проверке", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() is new:
            self.reset_form()

    def set_base(self, record):
        self.base = record
        self.expense.year.setEnabled(record is None)
        self.expense.demo.setVisible(record is None)
        self.expense.number.setText(record.expense.number if record else "Автоматически за выбранный год")
        hint = "0 — первичные сведения"
        if record:
            n = record.expense.correction
            hint = f"Текущая версия {n}. При изменении будет {n+1}." if n < 998 else f"Текущая версия {n}."
        self.expense.correction.setText(hint)

    def reset_form(self):
        self.annulling = False
        self.set_base(None)
        self.expense.amount.clear()
        self.expense.who.setCurrentIndex(0)
        self.expense.year.setValue(date.today().year)
        for page in (self.payer, self.student):
            page.fill(Person("", "", "", "", 0, "", ""))
        self.review.clear()
        self.snapshot = self.payload = self.filename = None
        self.go(0)

    def may_replace(self):
        if self.base and self.payload == self.base.payload and self.stack.currentIndex() == 3:
            return True
        return not (self.expense.amount.text() or self.base) or QMessageBox.question(
            self, "Сменить запись", "Закрыть текущую форму и перейти к другой записи?") == QMessageBox.StandardButton.Yes

    def start_new(self):
        if self.may_replace():
            self.reset_form()

    def open_journal(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Журнал сведений")
        dialog.resize(780, 410)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("Выберите запись для исправления. Если XML был сохранён прежней версией приложения, сначала добавьте его в журнал."))
        items = QListWidget()
        items.setObjectName("choices")
        layout.addWidget(items)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        actions = []
        for title in ("Открыть запись", "Аннулировать…", "Добавить из XML…", "Закрыть"):
            b = QPushButton(title)
            buttons.addWidget(b)
            actions.append(b)
        edit, annul, load, close = actions

        def refresh(selected=None):
            items.clear()
            for year, number, version, caption, payload in self.journal.latest():
                state = "аннулировано" if version == 999 else f"версия {version}"
                items.addItem(f"{year} · № {number} · {state} · {caption}")
                item = items.item(items.count()-1)
                item.setData(Qt.ItemDataRole.UserRole, payload)
                if (year, number) == selected:
                    items.setCurrentItem(item)
            if items.count() and not items.selectedItems():
                items.setCurrentRow(0)
            edit.setEnabled(items.count() > 0)
            annul.setEnabled(items.count() > 0)

        def import_xml():
            path, _ = QFileDialog.getOpenFileName(dialog, "Сведения КНД 1184045", str(SCHEMA_PATH.parent), "XML (*.xml)")
            if path:
                try:
                    r = Record.from_xml(Path(path).read_bytes(), self.schema)
                    self.journal.register(r, importing=True)
                    refresh((r.expense.year, int(r.expense.number)))
                except (OSError, ValueError, ET.Error, sqlite3.Error) as err:
                    QMessageBox.warning(dialog, "Импорт XML", str(err))

        edit.clicked.connect(dialog.accept)
        items.itemDoubleClicked.connect(lambda _: dialog.accept())
        annul.clicked.connect(lambda: dialog.done(2))
        load.clicked.connect(import_xml)
        close.clicked.connect(dialog.reject)
        try:
            refresh()
            action = dialog.exec()
            if not action or not self.may_replace():
                return
            r = Record.from_xml(items.currentItem().data(Qt.ItemDataRole.UserRole), self.schema)
            if action == 2:
                if r.expense.correction == 999:
                    raise ValueError("Запись уже аннулирована.")
                if QMessageBox.question(self, "Аннулировать сведения", f"Подготовить аннулирование № {r.expense.number} за {r.expense.year} год?") != QMessageBox.StandardButton.Yes:
                    return
            self.reset_form()
            self.set_base(r)
            self.expense.year.setValue(r.expense.year)
            self.expense.amount.setText(r.expense.amount)
            self.expense.who.setCurrentIndex(int(r.expense.self_paid))
            self.payer.fill(r.payer)
            if r.student:
                self.student.fill(r.student)
            self.annulling = action == 2
            if self.annulling or r.expense.correction == 999:
                self.prepare()
                self.go(3)
        except (ValueError, ET.Error, sqlite3.Error) as err:
            QMessageBox.warning(self, "Журнал сведений", str(err))

    def load_demo(self):
        if (self.expense.amount.text() or self.payer.surname.text()
                or self.student.surname.text()):
            if QMessageBox.question(self, "Заполнить пример", "Заменить введённые данные вымышленным примером?") != QMessageBox.StandardButton.Yes:
                return
        self.expense.amount.setText("150 000,00")
        self.expense.year.setValue(date.today().year)
        self.expense.who.setCurrentIndex(0)
        self.payer.fill(Person("Примерова", "Анна", "Сергеевна", "12.03.1980", 0, "00 00 000001", "18.05.2025"))
        self.student.fill(Person("Примеров", "Иван", "Ильич", "10.04.2007", 0, "00 00 000002", "16.04.2021"))
        self.go(0)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 11))
    app.setStyleSheet(STYLE)
    try:
        schema = ET.XMLSchema(ET.parse(str(SCHEMA_PATH)))
    except (OSError, ET.Error):
        QMessageBox.critical(None, "Схема ФНС недоступна", f"Проверьте файл схемы в папке проекта.\n{SCHEMA_PATH}")
        return 1
    try:
        journal = Journal(SCHEMA_PATH.parent / "Журнал сведений.sqlite3")
    except sqlite3.Error as err:
        QMessageBox.critical(None, "Журнал сведений недоступен", str(err))
        return 1
    win = Window(schema, journal)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
