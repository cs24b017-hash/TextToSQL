"""Creates the SQLite database (student.db) with sample data.

Run:  python sql.py
Safe to run multiple times: it rebuilds the table from scratch each time.
"""
import sqlite3

DB_NAME = "student.db"

STUDENTS = [
    ("Krish", "Data Science", "A", 90),
    ("Sudhanshu", "Data Science", "B", 100),
    ("Darius", "Data Science", "A", 86),
    ("Vikash", "DEVOPS", "A", 50),
    ("Dipesh", "DEVOPS", "A", 35),
]


def create_database(db_name: str = DB_NAME) -> int:
    """Create the STUDENT table and fill it. Returns the number of rows inserted."""
    connection = sqlite3.connect(db_name)
    try:
        cursor = connection.cursor()
        cursor.execute("DROP TABLE IF EXISTS STUDENT")
        cursor.execute(
            """
            CREATE TABLE STUDENT (
                NAME    VARCHAR(25),
                CLASS   VARCHAR(25),
                SECTION VARCHAR(25),
                MARKS   INT
            )
            """
        )
        cursor.executemany(
            "INSERT INTO STUDENT (NAME, CLASS, SECTION, MARKS) VALUES (?, ?, ?, ?)",
            STUDENTS,
        )
        connection.commit()
        return cursor.execute("SELECT COUNT(*) FROM STUDENT").fetchone()[0]
    finally:
        connection.close()


if __name__ == "__main__":
    count = create_database()
    print(f"Database '{DB_NAME}' created with {count} rows. The records are:")
    connection = sqlite3.connect(DB_NAME)
    for row in connection.execute("SELECT * FROM STUDENT"):
        print(row)
    connection.close()
