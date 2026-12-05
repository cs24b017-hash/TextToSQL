"""End-to-end UI test with a FAKE Gemini and FAKE file uploads (no API key, no internet).

Run:  python test_ui.py
Uses a temporary folder, so your real student.db is never touched.
"""
import io
import os
import sqlite3
import sys
import tempfile
import types

import pandas as pd

PROJECT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROJECT)
os.chdir(tempfile.mkdtemp(prefix="ui_test_"))
os.environ["GOOGLE_API_KEY"] = "fake-key"

PROMPTS = []   # every prompt the app sent to the (fake) model


class FakeResponse:
    def __init__(self, text):
        self.text = text


class FakeModels:
    def generate_content(self, model, contents):
        PROMPTS.append(contents)
        q = contents.split("Reply now:")[0].split("Question:")[-1].lower()
        if "how many" in q:
            table = "student" if "table name: student" in contents.lower() else "sales"
            return FakeResponse(f"SELECT COUNT(*) FROM {table};")
        if "total price" in q:
            return FakeResponse("SELECT city, SUM(price) AS total FROM sales GROUP BY city;")
        if "expensive" in q:
            if "price above 15" in q:
                return FakeResponse("SELECT * FROM sales WHERE price > 15;")
            return FakeResponse('CLARIFY: How do you define "expensive"? e.g. price above what value?')
        if "delete delhi" in q:
            return FakeResponse("DELETE FROM sales WHERE city = 'Delhi' COLLATE NOCASE;")
        if "second sheet" in q:
            return FakeResponse("SELECT * FROM book LIMIT 5;")
        return FakeResponse("SELECT * FROM student;")


class FakeClient:
    def __init__(self, api_key):
        self.models = FakeModels()


fake_genai = types.ModuleType("google.genai")
fake_genai.Client = FakeClient
import google  # noqa: E402

google.genai = fake_genai
sys.modules["google.genai"] = fake_genai

from streamlit.delta_generator import DeltaGenerator  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

UPLOAD = {"file": None}


class FakeUpload:
    def __init__(self, name, data):
        self.name, self._data, self.size = name, data, len(data)

    def getvalue(self):
        return self._data


DeltaGenerator.file_uploader = lambda self, *a, **k: UPLOAD["file"]

SALES_CSV = b"City,Price,Item Name\nDelhi,10,pen\nHyderabad,20,book\ndelhi,30,bag\n"
at = AppTest.from_file(os.path.join(PROJECT, "app.py"), default_timeout=60).run()
assert not at.exception, at.exception


def ask(text):
    at.text_input[0].set_value(text)
    at.button[0].click().run()
    assert not at.exception, at.exception


def button(label):
    return [b for b in at.button if label in b.label][0]


def db_count(table):
    connection = sqlite3.connect(at.session_state["source"]["db"])
    try:
        return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        connection.close()


# 1. Demo table still works
ask("how many students")
assert at.code[0].value == "SELECT COUNT(*) FROM student;"
assert "Table name: STUDENT" in PROMPTS[-1]
print("1 OK: demo table works")

# 2. Upload mode with no file yet
at.sidebar.radio[0].set_value("Upload CSV / Excel").run()
assert any("Upload a .csv" in i.value for i in at.info) and len(at.text_input) == 0
print("2 OK: asks for a file, no question box yet")

# 3. Upload a CSV
UPLOAD["file"] = FakeUpload("sales.csv", SALES_CSV)
at.run()
assert not at.exception, at.exception
assert at.expander[0].label == "Data table: sales (3 rows)", at.expander[0].label
print("3 OK:", at.expander[0].label)

# 4. Question is answered from the uploaded table, and the prompt describes it
ask("total price by city")
assert not at.error, [e.value for e in at.error]
result = at.dataframe[-1].value
assert sorted(result["city"]) == ["Delhi", "Hyderabad", "delhi"] and result["total"].sum() == 60
assert "Table name: sales" in PROMPTS[-1] and "city (TEXT), price (INTEGER), item_name (TEXT)" in PROMPTS[-1]
assert "STUDENT" not in PROMPTS[-1]
print("4 OK: query ran on uploaded data; prompt describes it")

# 5. Clarification works on uploaded data
ask("show expensive items")
assert at.info and "expensive" in at.info[0].value
at.text_input[1].set_value("price above 15")
at.button[1].click().run()
assert not at.exception and len(at.dataframe[-1].value) == 2
print("5 OK: clarification flow on uploaded data")

# 6. Write mode on uploaded data: confirm, then reset restores the original upload
at.sidebar.checkbox[0].check().run()
ask("delete delhi rows")
assert any("CHANGE" in w.value for w in at.warning) and db_count("sales") == 3
button("Confirm").click().run()
assert db_count("sales") == 1 and any("2 row" in s.value for s in at.success)
button("Reset").click().run()
assert db_count("sales") == 3 and any("restored" in s.value for s in at.success)
print("6 OK: write + confirm + reset on uploaded data")
at.sidebar.checkbox[0].uncheck().run()

# 7. A broken upload shows an error and does not crash
UPLOAD["file"] = FakeUpload("empty.csv", b"")
at.run()
assert not at.exception and at.sidebar.error and any("Upload a .csv" in i.value for i in at.info)
print("7 OK: bad file ->", at.sidebar.error[0].value)

# 8. Excel with two sheets: sheet chooser appears, table named after the file
buffer = io.BytesIO()
with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
    pd.DataFrame({"A": [1]}).to_excel(writer, sheet_name="First", index=False)
    pd.DataFrame({"Title": ["x", "y"], "Pages": [100, 200]}).to_excel(writer, sheet_name="Second", index=False)
UPLOAD["file"] = FakeUpload("My Book.xlsx", buffer.getvalue())
at.run()
assert not at.exception and at.sidebar.selectbox[0].options == ["First", "Second"]
at.sidebar.selectbox[0].select("Second").run()
assert at.expander[0].label == "Data table: my_book (2 rows)", at.expander[0].label
print("8 OK: Excel sheet chooser ->", at.expander[0].label)

# 9. Back to the demo table: old question cleared
at.sidebar.radio[0].set_value("Sample (STUDENT table)").run()
assert not at.exception and not at.code and "STUDENT" in at.expander[0].label
print("9 OK: switching back to the demo table clears the old result")

print("All UI tests passed ✅")
