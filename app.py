"""Text-to-SQL app: ask a question in English, Gemini writes the SQL, SQLite runs it.

Works on the built-in STUDENT demo table OR on your own uploaded CSV / Excel file.
If a question contains a vague term (e.g. "intelligent students") the model asks a
clarifying question first instead of guessing.
"""
import os
import re
import sqlite3
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from data_loader import (
    SAMPLE_SCHEMA,
    connect_readonly,
    excel_sheet_names,
    import_dataframe,
    read_upload,
    sanitize_identifier,
    schema_to_text,
)
from sql import DB_NAME, create_database

load_dotenv()

MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
MAX_CLARIFICATIONS = 3

PROMPT_TEMPLATE = """You are an expert at converting English questions into SQL queries.
The SQL database is SQLite and has a single table:
<<SCHEMA>>

Use ONLY this table and these column names, exactly as written.

You must reply in exactly ONE of these three formats:

1) If the question is clear, reply with ONLY the SQL query:
SELECT ...;

2) If the question uses a vague or subjective term that is NOT defined by the
user and cannot be answered from the columns alone (for example: intelligent,
smart, good, bad, weak, strong, best performing, poor, average, high, low, pass, fail),
do NOT guess a threshold. Reply with ONLY one short question starting with
CLARIFY: asking the user to define it. Example:
CLARIFY: How do you define "intelligent"? For example, which column and what value?

3) If the question cannot be answered from this table at all (it is unrelated to
the data, or needs a column that is not listed above), reply with ONLY one short
polite sentence starting with CANNOT_ANSWER: giving the reason. Example:
CANNOT_ANSWER: The table does not have that information, so I cannot answer that.

A question is CLEAR (use format 1) when it uses explicit values or a precise
operation, such as "a column above 80", "rows where a column equals a value",
"top 3 rows by a column", "highest value of a column", "how many rows".

Examples:
<<EXAMPLES>>

Rules for SQL answers:
- Plain text only. Do NOT wrap in ``` fences and do NOT write the word 'sql'.
- No explanation.
- Only a single SQL statement. By default it must be a SELECT
  (unless a WRITE MODE section below says otherwise).
- For ANY comparison on text columns ignore upper/lower case by adding
  COLLATE NOCASE (for example: WHERE city = 'delhi' COLLATE NOCASE).
  For LIKE patterns, SQLite is already case-insensitive for English letters.
- If the user has already answered your clarifying question, use their definition
  and return SQL (never ask the same thing again).
"""

WRITE_MODE_PROMPT = """
WRITE MODE IS ON. In addition to SELECT, you may now reply with ONE single
INSERT, UPDATE or DELETE statement when the user asks to add, change or remove data.
- Never use DROP, ALTER, CREATE, ATTACH, PRAGMA, TRUNCATE or REPLACE.
- Always include a WHERE clause for UPDATE and DELETE unless the user clearly
  wants every row changed.
Examples:
<<WRITE_EXAMPLES>>
"""


def build_prompt(schema: dict, allow_writes: bool = False) -> str:
    # Examples are inserted before the schema so that uploaded data can never
    # accidentally be treated as a template placeholder.
    text = PROMPT_TEMPLATE.replace("<<EXAMPLES>>", schema["examples"])
    text = text.replace("<<SCHEMA>>", schema_to_text(schema))
    if allow_writes:
        text += WRITE_MODE_PROMPT.replace("<<WRITE_EXAMPLES>>", schema["write_examples"])
    return text


def clean_sql(text: str) -> str:
    """Remove markdown fences / stray 'sql' label the model may add."""
    text = text.strip()
    text = re.sub(r"^```(?:sql)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def parse_model_output(text: str) -> tuple[str, str]:
    """Return ("clarify", question), ("cannot", reason) or ("sql", query)."""
    cleaned = clean_sql(text)
    cannot = re.match(r"^CANNOT_ANSWER\s*:\s*(.+)$", cleaned, flags=re.IGNORECASE | re.DOTALL)
    if cannot:
        return "cannot", cannot.group(1).strip()
    match = re.match(r"^CLARIFY\s*:\s*(.+)$", cleaned, flags=re.IGNORECASE | re.DOTALL)
    if match:
        return "clarify", match.group(1).strip()
    return "sql", cleaned


def is_safe_select(query: str) -> bool:
    """Allow only a single read-only SELECT statement."""
    q = query.strip().rstrip(";").strip()
    if ";" in q:
        return False
    if not q.lower().startswith("select"):
        return False
    forbidden = r"\b(insert|update|delete|drop|alter|create|replace|attach|pragma|truncate)\b"
    return re.search(forbidden, q, flags=re.IGNORECASE) is None


def is_safe_write(query: str) -> bool:
    """Allow only a single INSERT / UPDATE / DELETE statement (no DDL)."""
    q = query.strip().rstrip(";").strip()
    if ";" in q:
        return False
    if not re.match(r"^(insert|update|delete)\b", q, flags=re.IGNORECASE):
        return False
    forbidden = r"\b(drop|alter|create|replace|attach|pragma|truncate)\b"
    return re.search(forbidden, q, flags=re.IGNORECASE) is None


def build_contents(question: str, qa: list[dict], allow_writes: bool = False,
                   schema: dict | None = None) -> str:
    text = build_prompt(schema or SAMPLE_SCHEMA, allow_writes)
    text += f"\n\nQuestion: {question}\n"
    for item in qa:
        text += f"Your clarifying question: {item['q']}\nUser's answer: {item['a']}\n"
    if len(qa) >= MAX_CLARIFICATIONS:
        text += "\nDo NOT ask any more clarifying questions. Reply with SQL now.\n"
    return text + "Reply now:"


def get_gemini_response(question: str, qa: list[dict], api_key: str,
                        allow_writes: bool = False, schema: dict | None = None) -> str:
    from google import genai  # imported here so the app still loads without a key

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=build_contents(question, qa, allow_writes, schema),
    )
    return response.text or ""


def read_sql_query(query: str, db_name: str = DB_NAME) -> pd.DataFrame:
    connection = connect_readonly(db_name)
    try:
        return pd.read_sql_query(query, connection)
    finally:
        connection.close()


def execute_write(query: str, db_name: str = DB_NAME) -> int:
    """Run one INSERT/UPDATE/DELETE with a normal (writable) connection. Returns rows affected."""
    if not is_safe_write(query):
        raise ValueError("Only a single INSERT, UPDATE or DELETE statement is allowed.")
    connection = sqlite3.connect(db_name)
    try:
        cursor = connection.execute(query)
        connection.commit()
        return cursor.rowcount
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


# --------------------------------------------------------------------------- state
def reset_state(question: str) -> None:
    st.session_state.question = question
    st.session_state.qa = []
    st.session_state.pending = None
    st.session_state.sql = None
    st.session_state.df = None
    st.session_state.error = None
    st.session_state.message = None
    st.session_state.pending_write = None
    st.session_state.write_result = None


def clear_query_state() -> None:
    reset_state("")
    st.session_state.question = None


def process(api_key: str, allow_writes: bool, source: dict) -> None:
    """Ask Gemini and store the outcome (clarification, or SQL + result) in session state."""
    st.session_state.pending = None
    st.session_state.sql = None
    st.session_state.df = None
    st.session_state.error = None
    st.session_state.message = None
    st.session_state.pending_write = None
    st.session_state.write_result = None

    try:
        with st.spinner("Asking Gemini..."):
            raw = get_gemini_response(
                st.session_state.question, st.session_state.qa, api_key,
                allow_writes, source["schema"],
            )
    except Exception as exc:
        st.session_state.error = f"Gemini request failed: {exc}"
        return

    kind, value = parse_model_output(raw)
    if kind == "cannot":
        st.session_state.message = value
        return
    if kind == "clarify":
        if len(st.session_state.qa) < MAX_CLARIFICATIONS:
            st.session_state.pending = value
            return
        st.session_state.error = (
            "I still could not pin down what you mean. Please ask again with a specific "
            "value, for example: 'rows where price is above 85'."
        )
        return

    sql = value
    if is_safe_write(sql):
        if allow_writes:
            st.session_state.pending_write = sql  # waits for the user's confirmation
        else:
            st.session_state.sql = sql
            st.session_state.error = (
                "This query would change data, so it was not run. Turn on "
                "'Allow data changes' in the sidebar if you want that."
            )
        return

    st.session_state.sql = sql
    if not is_safe_select(sql):
        st.session_state.error = "Blocked: only a single SELECT (or, in write mode, INSERT/UPDATE/DELETE) is allowed."
        return
    try:
        st.session_state.df = read_sql_query(sql, source["db"])
    except Exception as exc:
        st.session_state.error = f"SQL error: {exc}"


# --------------------------------------------------------------------------- data source
def restore_source(source: dict) -> None:
    """Put the data back to how it was when it was loaded."""
    if source["df"] is None:
        create_database()
    else:
        import_dataframe(source["df"], source["db"], source["table"])


def select_source() -> dict | None:
    """Sidebar: choose the demo table or upload a file. Returns the active source (or None)."""
    st.sidebar.header("Data source")
    choice = st.sidebar.radio(
        "Which data do you want to ask about?",
        ["Sample (STUDENT table)", "Upload CSV / Excel"],
        label_visibility="collapsed",
    )

    if choice.startswith("Sample"):
        if not os.path.exists(DB_NAME):
            create_database()
        key = "sample"
        if st.session_state.get("source_key") != key:
            st.session_state.source = {
                "key": key, "db": DB_NAME, "table": "STUDENT",
                "schema": SAMPLE_SCHEMA, "df": None,
            }
            st.session_state.source_key = key
            clear_query_state()
        return st.session_state.source

    uploaded = st.sidebar.file_uploader("Upload a .csv or .xlsx file", type=["csv", "xlsx"])
    if uploaded is None:
        st.sidebar.caption("Max 50,000 rows and 60 columns.")
        st.session_state.source_key = None
        return None

    data = uploaded.getvalue()
    sheet = None
    if uploaded.name.lower().endswith(".xlsx"):
        try:
            sheets = excel_sheet_names(data)
        except Exception as exc:
            st.sidebar.error(f"Could not read the Excel file: {exc}")
            st.session_state.source_key = None
            return None
        sheet = st.sidebar.selectbox("Sheet", sheets) if len(sheets) > 1 else sheets[0]

    key = ("upload", uploaded.name, len(data), sheet)
    if st.session_state.get("source_key") != key:
        try:
            df = read_upload(data, uploaded.name, sheet)
            table = sanitize_identifier(Path(uploaded.name).stem, "data", "t_")
            workdir = st.session_state.setdefault("workdir", tempfile.mkdtemp(prefix="text2sql_"))
            db_path = os.path.join(workdir, "uploaded.db")
            schema = import_dataframe(df, db_path, table)
        except Exception as exc:
            st.sidebar.error(str(exc))
            st.session_state.source_key = None
            return None
        st.session_state.source = {
            "key": key, "db": db_path, "table": table, "schema": schema, "df": df,
        }
        st.session_state.source_key = key
        clear_query_state()

    source = st.session_state.source
    for note in source["schema"]["notes"]:
        st.sidebar.info(note)
    return source


# --------------------------------------------------------------------------- UI
def main() -> None:
    st.set_page_config(page_title="Text to SQL with Gemini", page_icon="🗄️")
    st.title("🗄️ Gemini App to Retrieve SQL Data")
    st.caption("Ask a question in plain English. Gemini writes the SQL, SQLite runs it.")

    api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not api_key or api_key == "your_api_key_here":
        st.error("GOOGLE_API_KEY is missing. Put it in a .env file (see .env.example) and restart.")
        st.stop()

    for key, default in (("question", None), ("qa", []), ("pending", None),
                         ("sql", None), ("df", None), ("error", None), ("message", None),
                         ("pending_write", None), ("write_result", None)):
        st.session_state.setdefault(key, default)

    source = select_source()

    st.sidebar.header("Settings")
    allow_writes = st.sidebar.checkbox(
        "Allow data changes (INSERT / UPDATE / DELETE)",
        value=False,
        help="Off = read-only (safest). On = Gemini may add, edit or delete rows, "
             "but you must confirm each change before it runs.",
    )
    if allow_writes:
        st.sidebar.warning("Write mode is ON. Every change asks for your confirmation first.")
        if source is not None and st.sidebar.button("Reset data to original"):
            restore_source(source)
            clear_query_state()
            st.session_state.write_result = "Data restored to the original."
            st.rerun()
    else:
        st.sidebar.caption("Read-only mode: only SELECT queries run.")
        st.session_state.pending_write = None

    if source is None:
        st.info("⬆️ Upload a .csv or .xlsx file in the sidebar to start asking questions about it.")
        st.stop()

    table, db = source["table"], source["db"]
    row_count = read_sql_query(f'SELECT COUNT(*) AS c FROM "{table}"', db)["c"][0]
    with st.expander(f"Data table: {table} ({row_count:,} rows)", expanded=False):
        st.dataframe(read_sql_query(f'SELECT * FROM "{table}" LIMIT 200', db), width="stretch")
        if row_count > 200:
            st.caption("Showing the first 200 rows.")
        if source["df"] is not None:
            st.caption("Column names were converted to SQL-friendly names (lowercase, underscores).")

    # --- New question -------------------------------------------------------
    placeholder = ("e.g. Show students with marks above 80" if source["key"] == "sample"
                   else "e.g. How many rows are there?")
    with st.form("question_form"):
        question = st.text_input("Your question:", placeholder=placeholder)
        asked = st.form_submit_button("Ask the question")
    if asked and question.strip():
        reset_state(question.strip())
        process(api_key, allow_writes, source)
        st.rerun()

    # --- Answer to a clarifying question -----------------------------------
    if st.session_state.pending:
        st.info(f"🤔 {st.session_state.pending}")
        with st.form("clarify_form", clear_on_submit=True):
            answer = st.text_input("Your answer:", placeholder="e.g. above 85")
            answered = st.form_submit_button("Submit answer")
        if answered and answer.strip():
            st.session_state.qa.append({"q": st.session_state.pending, "a": answer.strip()})
            process(api_key, allow_writes, source)
            st.rerun()

    # --- Confirm a data change ----------------------------------------------
    if st.session_state.pending_write:
        st.warning("⚠️ This query will CHANGE the database. Run it?")
        st.code(st.session_state.pending_write, language="sql")
        col_yes, col_no = st.columns(2)
        if col_yes.button("✅ Confirm and run"):
            statement = st.session_state.pending_write
            st.session_state.pending_write = None
            try:
                rows = execute_write(statement, db)
                st.session_state.sql = statement
                st.session_state.write_result = f"Done. {rows} row(s) changed."
            except Exception as exc:
                st.session_state.error = f"SQL error: {exc}"
            st.rerun()
        if col_no.button("❌ Cancel"):
            st.session_state.pending_write = None
            st.session_state.write_result = "Cancelled. Nothing was changed."
            st.rerun()

    # --- Show outcome --------------------------------------------------------
    if st.session_state.question:
        st.markdown(f"**Question:** {st.session_state.question}")
        for item in st.session_state.qa:
            st.markdown(f"- **Clarification:** {item['q']}  \n  **You said:** {item['a']}")
    if st.session_state.sql:
        st.subheader("Generated SQL")
        st.code(st.session_state.sql, language="sql")
    if st.session_state.write_result:
        st.success(st.session_state.write_result)
    if st.session_state.message:
        st.warning(f"🙅 {st.session_state.message}")
    if st.session_state.error:
        st.error(st.session_state.error)
    elif st.session_state.df is not None:
        st.subheader("Result")
        if st.session_state.df.empty:
            st.info("The query ran fine but returned no rows.")
        else:
            st.dataframe(st.session_state.df, width="stretch")


if __name__ == "__main__":
    main()
