TalkToSQL 

Ask questions about a database in plain English and get answers back as a table.

Type something like "Who has the highest marks?" and the app asks Google Gemini to write the SQL, checks that query is safe, runs it on a local SQLite database, and shows you the result. It works on a small built-in student table, or on any CSV or Excel file you upload.

What it can do
Answer questions in plain English. "How many students are in each class?" becomes a GROUP BY query and you see the result in a table.
Ask you what you mean. If you say "show intelligent students", the app doesn't invent a cutoff. It asks how you define "intelligent", then uses your answer. It asks at most 3 times, then tells you to rephrase with a specific value.
Ask about irrelevant information , or about a column that doesn't exist, and you get a polite message instead of an error.
Work on your own data. Upload a .csv or .xlsx file in the sidebar and start asking questions about it straight away.
Let you change data, carefully. Write mode (add, edit, delete rows) is off by default. When you turn it on, every change is shown to you first and only runs after you click Confirm.
Quick start

You need Python 3.9 or newer and a free Gemini API key from https://aistudio.google.com/apikey.

bash
# 1. Create and activate a virtual environment
python -m venv venv
venv\Scripts\activate          # Windows
source venv/bin/activate       # Mac / Linux

# 2. Install the dependencies
pip install -r requirements.txt

# 3. Add your API key
copy .env.example .env         # Windows
cp .env.example .env           # Mac / Linux

Open the new .env file and paste your key after GOOGLE_API_KEY= (no quotes, no spaces). Never commit this file. It's already listed in .gitignore.

bash
# 4. Create the sample database and run the tests
python sql.py
python test_project.py
python test_ui.py

# 5. Start the app
streamlit run app.py

The app opens at http://localhost:8501.

Gemini model names get retired from time to time. If you see a "404 model not found" error, set GEMINI_MODEL in your .env to a current model name from AI Studio and restart the app.

Your original file is never modified. Uploaded data lives in a temporary database for your session only, and in write mode Reset data to original brings your file back as you uploaded it.

# How it works

Here's what happens between typing a question and seeing a table. 

1.You pick your data. Use the built-in student table, or upload a CSV or Excel file. Uploaded files get tidied up (clean column names, empty rows dropped) and loaded into a small SQLite database.

2.You ask a question, like "Who scored above 85?"

3.The app briefs Gemini. It sends the table name, the column names, a few sample rows, some worked examples, and your question. Gemini never gets your whole file, just that short summary.

4.Gemini answers in one of three ways:
-->It asks you a question back, if you used a vague word like "intelligent" or "weak". You answer, and your answer goes back to Gemini. This can happen up to 3 times.
-->It says it can't answer, if the question has nothing to do with your data. You see a short message and nothing is run.
-->It writes an SQL query.

5.The app checks the query before running anything. Only one statement is allowed at a time, and destructive commands like DROP, ALTER and CREATE are blocked in every mode.

6.What happens next depends on what the query does:
-->It reads data (SELECT): the query runs on a read-only connection and the result appears as a table.
-->It changes data (INSERT, UPDATE, DELETE): with write mode off, which is the default, it's refused and nothing changes. With write mode on, you see the query first and choose Confirm or Cancel. Only Confirm runs it, and then you're told how many rows changed
 
# Safety features:
- The prompt tells Gemini to write a single SELECT unless write mode is on.
- A code filter checks every query. Reading allows one SELECT only. Writing allows one INSERT, UPDATE or DELETE only. Several statements in one go (a; b) are always rejected, and so are DROP, ALTER, CREATE, ATTACH, PRAGMA and friends.
- A read-only connection is used for all reading, so even a query that slipped through couldn't change anything.
Confirmation is required for every change in write mode. Switching write mode off throws away any change that was waiting.
Tests

Neither test file needs an API key or internet.
- python test_project.py runs the unit tests: database creation, query results, both safety filters, reply parsing, the read-only connection, case-insensitive matching, write mode, and file loading (CSV encodings, separators, Excel sheets, messy headers, size limits).
- python test_ui.py drives the real app with a fake Gemini and fake uploads: the demo table, CSV upload, the Excel sheet picker, clarification questions, write mode with confirm and reset, broken files, and switching between data sources. It works in a temporary folder, so your own student.db is left alone.

# Project layout

```
app.py             The Streamlit app: prompt, Gemini call, safety checks, UI
data_loader.py     Reads CSV/Excel, cleans names, loads into SQLite, describes the table
sql.py             Creates student.db with the sample data
test_project.py    Unit tests
test_ui.py         End-to-end UI tests
requirements.txt   Python dependencies
.env.example       Template for your API key (copy it to .env)
```

Built with Python, Streamlit, the google-genai library, SQLite, pandas, openpyxl (for Excel files) and python-dotenv.
