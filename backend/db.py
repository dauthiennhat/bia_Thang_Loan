import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

try:
    import pyodbc
except ImportError:
    pyodbc = None

try:
    import psycopg2
except ImportError:
    psycopg2 = None

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

SQL_SERVER = os.getenv("SQL_SERVER", r"localhost\SQLEXPRESS")
SQL_DATABASE = os.getenv("SQL_DATABASE", "BidaThangLoanDB")
ODBC_DRIVER = os.getenv("ODBC_DRIVER", "ODBC Driver 17 for SQL Server")
SQLITE_PATH = Path(os.getenv("SQLITE_PATH", str(DATA_DIR / "bida_thang_loan.db")))
REQUESTED_ENGINE = os.getenv("DB_ENGINE", "auto").strip().lower()


def _mssql_conn_str() -> str:
    return (
        f"DRIVER={{{ODBC_DRIVER}}};"
        f"SERVER={SQL_SERVER};"
        f"DATABASE={SQL_DATABASE};"
        "Trusted_Connection=yes;"
        "TrustServerCertificate=yes;"
    )


def _detect_engine() -> str:
    # Ưu tiên Neon / PostgreSQL nếu có biến DATABASE_URL
    if DATABASE_URL.startswith("postgresql://") and psycopg2 is not None:
        return "postgres"
    if REQUESTED_ENGINE in ("postgres", "postgresql") and DATABASE_URL:
        return "postgres"
    if REQUESTED_ENGINE in ("mssql", "sqlite"):
        return REQUESTED_ENGINE
    if pyodbc is not None:
        try:
            drivers = [d for d in pyodbc.drivers() if "SQL Server" in d]
            if drivers:
                conn = pyodbc.connect(_mssql_conn_str(), timeout=2)
                conn.close()
                return "mssql"
        except Exception:
            pass
    return "sqlite"


ACTIVE_ENGINE = _detect_engine()


def tbl(name: str) -> str:
    return f"dbo.{name}" if ACTIVE_ENGINE == "mssql" else name


class _PgCursorWrapper:
    """Chuyển tự động dấu '?' (SQLite/MSSQL) sang '%s' (PostgreSQL)."""
    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql: str, params=()):
        pg_sql = sql.replace("?", "%s")
        return self._cur.execute(pg_sql, params or None)

    def executemany(self, sql: str, seq_of_params):
        pg_sql = sql.replace("?", "%s")
        return self._cur.executemany(pg_sql, seq_of_params)

    def __getattr__(self, name):
        return getattr(self._cur, name)


class _PgConnWrapper:
    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return _PgCursorWrapper(self._conn.cursor())

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def _init_postgres_schema():
    conn = psycopg2.connect(DATABASE_URL)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS Shops (
                Id           SERIAL PRIMARY KEY,
                Username     TEXT NOT NULL UNIQUE,
                PasswordHash TEXT NOT NULL,
                OwnerName    TEXT NOT NULL DEFAULT '',
                CreatedAt    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS UserSessions (
                Token       TEXT PRIMARY KEY,
                ShopId      INTEGER NOT NULL REFERENCES Shops(Id) ON DELETE CASCADE,
                ExpiresAtMs BIGINT NOT NULL,
                CreatedAt   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS ShopSettings (
                ShopId      INTEGER PRIMARY KEY REFERENCES Shops(Id) ON DELETE CASCADE,
                ShopName    TEXT NOT NULL DEFAULT 'BI A THẮNG LOAN',
                Phone       TEXT NOT NULL DEFAULT '',
                Address     TEXT NOT NULL DEFAULT '',
                DefaultRate INTEGER NOT NULL DEFAULT 60000,
                UpdatedAt   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS BilliardTables (
                Id           TEXT PRIMARY KEY,
                ShopId       INTEGER NOT NULL REFERENCES Shops(Id) ON DELETE CASCADE,
                Name         TEXT NOT NULL,
                TableType    TEXT NOT NULL,
                HourlyRate   INTEGER NOT NULL DEFAULT 60000,
                Status       TEXT NOT NULL DEFAULT 'empty',
                StartTimeMs  BIGINT NULL,
                StartTimeAt  TEXT NULL,
                Note         TEXT NOT NULL DEFAULT '',
                DiscountVal  DOUBLE PRECISION NOT NULL DEFAULT 0,
                DiscountType TEXT NOT NULL DEFAULT 'vnd',
                SortOrder    INTEGER NOT NULL DEFAULT 0,
                CreatedAt    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS MenuItems (
                Id        TEXT PRIMARY KEY,
                ShopId    INTEGER NOT NULL REFERENCES Shops(Id) ON DELETE CASCADE,
                Name      TEXT NOT NULL,
                Category  TEXT NOT NULL,
                Price     INTEGER NOT NULL DEFAULT 0,
                Icon      TEXT NOT NULL DEFAULT '🥤',
                CreatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS TableOrders (
                Id         SERIAL PRIMARY KEY,
                ShopId     INTEGER NOT NULL,
                TableId    TEXT NOT NULL REFERENCES BilliardTables(Id) ON DELETE CASCADE,
                MenuItemId TEXT NULL REFERENCES MenuItems(Id) ON DELETE SET NULL,
                ItemName   TEXT NOT NULL,
                UnitPrice  INTEGER NOT NULL,
                Quantity   INTEGER NOT NULL CHECK (Quantity > 0),
                CreatedAt  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS Invoices (
                Id              SERIAL PRIMARY KEY,
                ShopId          INTEGER NOT NULL REFERENCES Shops(Id) ON DELETE CASCADE,
                Code            TEXT NOT NULL,
                InvoiceType     TEXT NOT NULL,
                TableId         TEXT NULL,
                TableName       TEXT NOT NULL,
                TableType       TEXT NULL,
                StartTimeMs     BIGINT NULL,
                EndTimeMs       BIGINT NOT NULL,
                StartTimeAt     TEXT NULL,
                EndTimeAt       TEXT NOT NULL DEFAULT '',
                DurationMinutes INTEGER NOT NULL DEFAULT 0,
                HourlyRate      INTEGER NOT NULL DEFAULT 0,
                TimeCost        INTEGER NOT NULL DEFAULT 0,
                DrinkCost       INTEGER NOT NULL DEFAULT 0,
                Discount        INTEGER NOT NULL DEFAULT 0,
                Total           INTEGER NOT NULL DEFAULT 0,
                Note            TEXT NOT NULL DEFAULT '',
                UNIQUE (ShopId, Code)
            );

            CREATE TABLE IF NOT EXISTS InvoiceItems (
                Id         SERIAL PRIMARY KEY,
                InvoiceId  INTEGER NOT NULL REFERENCES Invoices(Id) ON DELETE CASCADE,
                MenuItemId TEXT NULL,
                ItemName   TEXT NOT NULL,
                UnitPrice  INTEGER NOT NULL,
                Quantity   INTEGER NOT NULL
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def _init_sqlite_schema():
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(SQLITE_PATH))
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS Shops (
                Id           INTEGER PRIMARY KEY AUTOINCREMENT,
                Username     TEXT NOT NULL UNIQUE,
                PasswordHash TEXT NOT NULL,
                OwnerName    TEXT NOT NULL DEFAULT '',
                CreatedAt    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS UserSessions (
                Token       TEXT PRIMARY KEY,
                ShopId      INTEGER NOT NULL,
                ExpiresAtMs INTEGER NOT NULL,
                CreatedAt   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (ShopId) REFERENCES Shops(Id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS ShopSettings (
                ShopId      INTEGER PRIMARY KEY,
                ShopName    TEXT NOT NULL DEFAULT 'BI A THẮNG LOAN',
                Phone       TEXT NOT NULL DEFAULT '',
                Address     TEXT NOT NULL DEFAULT '',
                DefaultRate INTEGER NOT NULL DEFAULT 60000,
                UpdatedAt   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (ShopId) REFERENCES Shops(Id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS BilliardTables (
                Id           TEXT PRIMARY KEY,
                ShopId       INTEGER NOT NULL,
                Name         TEXT NOT NULL,
                TableType    TEXT NOT NULL,
                HourlyRate   INTEGER NOT NULL DEFAULT 60000,
                Status       TEXT NOT NULL DEFAULT 'empty',
                StartTimeMs  INTEGER NULL,
                StartTimeAt  TEXT NULL,
                Note         TEXT NOT NULL DEFAULT '',
                DiscountVal  REAL NOT NULL DEFAULT 0,
                DiscountType TEXT NOT NULL DEFAULT 'vnd',
                SortOrder    INTEGER NOT NULL DEFAULT 0,
                CreatedAt    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (ShopId) REFERENCES Shops(Id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS MenuItems (
                Id        TEXT PRIMARY KEY,
                ShopId    INTEGER NOT NULL,
                Name      TEXT NOT NULL,
                Category  TEXT NOT NULL,
                Price     INTEGER NOT NULL DEFAULT 0,
                Icon      TEXT NOT NULL DEFAULT '🥤',
                CreatedAt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (ShopId) REFERENCES Shops(Id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS TableOrders (
                Id         INTEGER PRIMARY KEY AUTOINCREMENT,
                ShopId     INTEGER NOT NULL,
                TableId    TEXT NOT NULL,
                MenuItemId TEXT NULL,
                ItemName   TEXT NOT NULL,
                UnitPrice  INTEGER NOT NULL,
                Quantity   INTEGER NOT NULL CHECK (Quantity > 0),
                CreatedAt  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (TableId) REFERENCES BilliardTables(Id) ON DELETE CASCADE,
                FOREIGN KEY (MenuItemId) REFERENCES MenuItems(Id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS Invoices (
                Id              INTEGER PRIMARY KEY AUTOINCREMENT,
                ShopId          INTEGER NOT NULL,
                Code            TEXT NOT NULL,
                InvoiceType     TEXT NOT NULL,
                TableId         TEXT NULL,
                TableName       TEXT NOT NULL,
                TableType       TEXT NULL,
                StartTimeMs     INTEGER NULL,
                EndTimeMs       INTEGER NOT NULL,
                StartTimeAt     TEXT NULL,
                EndTimeAt       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                DurationMinutes INTEGER NOT NULL DEFAULT 0,
                HourlyRate      INTEGER NOT NULL DEFAULT 0,
                TimeCost        INTEGER NOT NULL DEFAULT 0,
                DrinkCost       INTEGER NOT NULL DEFAULT 0,
                Discount        INTEGER NOT NULL DEFAULT 0,
                Total           INTEGER NOT NULL DEFAULT 0,
                Note            TEXT NOT NULL DEFAULT '',
                UNIQUE (ShopId, Code),
                FOREIGN KEY (ShopId) REFERENCES Shops(Id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS InvoiceItems (
                Id         INTEGER PRIMARY KEY AUTOINCREMENT,
                InvoiceId  INTEGER NOT NULL,
                MenuItemId TEXT NULL,
                ItemName   TEXT NOT NULL,
                UnitPrice  INTEGER NOT NULL,
                Quantity   INTEGER NOT NULL,
                FOREIGN KEY (InvoiceId) REFERENCES Invoices(Id) ON DELETE CASCADE
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


@contextmanager
def get_conn(commit: bool = True):
    if ACTIVE_ENGINE == "postgres":
        conn = _PgConnWrapper(psycopg2.connect(DATABASE_URL))
    elif ACTIVE_ENGINE == "mssql":
        conn = pyodbc.connect(_mssql_conn_str(), autocommit=False)
    else:
        conn = sqlite3.connect(str(SQLITE_PATH))
        conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def insert_returning_id(cur, table_name: str, columns: list[str], values: tuple) -> int:
    col_sql = ", ".join(columns)
    ph_sql = ", ".join(["?"] * len(columns))
    t = tbl(table_name)
    if ACTIVE_ENGINE == "postgres":
        cur.execute(
            f"INSERT INTO {t} ({col_sql}) VALUES ({ph_sql}) RETURNING Id",
            values,
        )
        return int(cur.fetchone()[0])
    if ACTIVE_ENGINE == "mssql":
        cur.execute(
            f"INSERT INTO {t} ({col_sql}) OUTPUT INSERTED.Id VALUES ({ph_sql})",
            values,
        )
        return int(cur.fetchone()[0])
    cur.execute(f"INSERT INTO {t} ({col_sql}) VALUES ({ph_sql})", values)
    return int(cur.lastrowid)


def check_health() -> dict:
    with get_conn(commit=False) as conn:
        cur = conn.cursor()
        if ACTIVE_ENGINE == "postgres":
            cur.execute("SELECT version(), current_database()")
            row = cur.fetchone()
            return {
                "ok": True,
                "engine": "postgres",
                "server": row[0],
                "database": row[1],
            }
        if ACTIVE_ENGINE == "mssql":
            cur.execute("SELECT @@SERVERNAME, DB_NAME(), 1")
            row = cur.fetchone()
            return {
                "ok": True,
                "engine": "mssql",
                "server": row[0],
                "database": row[1],
            }
        cur.execute("SELECT sqlite_version(), 1")
        row = cur.fetchone()
        return {
            "ok": True,
            "engine": "sqlite",
            "server": f"SQLite {row[0]}",
            "database": SQLITE_PATH.name,
        }


def init_database():
    if ACTIVE_ENGINE == "postgres":
        _init_postgres_schema()
    elif ACTIVE_ENGINE == "sqlite":
        _init_sqlite_schema()