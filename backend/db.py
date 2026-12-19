import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

try:
    import pyodbc
except ImportError:
    pyodbc = None

try:
    import psycopg2
    from psycopg2.pool import ThreadedConnectionPool
except ImportError:
    psycopg2 = None
    ThreadedConnectionPool = None

logger = logging.getLogger("bida.db")

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"


def _sanitize_database_url(raw: str) -> str:
    val = (raw or "").strip()
    if val.lower().startswith("psql "):
        val = val[5:].strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        val = val[1:-1].strip()
    if val.startswith("postgres://"):
        val = val.replace("postgres://", "postgresql://", 1)
    return val


def _strip_channel_binding(url: str) -> str:
    parsed = urlparse(url)
    pairs = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() != "channel_binding"]
    return urlunparse(parsed._replace(query=urlencode(pairs)))


DATABASE_URL = _sanitize_database_url(os.getenv("DATABASE_URL", ""))
IS_RENDER = os.getenv("RENDER", "").strip().lower() == "true" or bool(os.getenv("RENDER_SERVICE_ID", "").strip())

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
    if DATABASE_URL.startswith("postgresql://"):
        if psycopg2 is None:
            raise RuntimeError("Đã có DATABASE_URL nhưng thiếu thư viện psycopg2-binary!")
        return "postgres"
    if REQUESTED_ENGINE in ("postgres", "postgresql"):
        if not DATABASE_URL:
            raise RuntimeError("DB_ENGINE=postgres nhưng chưa cấu hình biến DATABASE_URL!")
        if psycopg2 is None:
            raise RuntimeError("Thiếu thư viện psycopg2-binary!")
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
IS_EPHEMERAL_SQLITE = IS_RENDER and ACTIVE_ENGINE == "sqlite"

# Pool cho PostgreSQL (Neon) để không phải bắt tay TLS/TCP lại trên từng cú bấm
_PG_POOL = None
_PG_POOL_LOCK = threading.Lock()
_PG_ACTIVE_DSN = DATABASE_URL
_PG_CONN_LAST_USED: dict[int, float] = {}
_PG_IDLE_RECYCLE_SECONDS = 240.0  # Neon đóng socket idle sau ~5 phút; làm mới sau 4 phút


def _create_pg_pool():
    global _PG_ACTIVE_DSN
    try:
        pool = ThreadedConnectionPool(
            1,
            8,
            _PG_ACTIVE_DSN,
            connect_timeout=10,
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=3,
        )
        return pool
    except Exception as exc:
        if "channel_binding" in str(exc).lower() and "channel_binding" in _PG_ACTIVE_DSN.lower():
            _PG_ACTIVE_DSN = _strip_channel_binding(_PG_ACTIVE_DSN)
            logger.warning("[DB] Retrying PostgreSQL pool without channel_binding parameter.")
            return ThreadedConnectionPool(
                1,
                8,
                _PG_ACTIVE_DSN,
                connect_timeout=10,
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=3,
            )
        raise


def _get_pg_pool():
    global _PG_POOL
    if _PG_POOL is None:
        with _PG_POOL_LOCK:
            if _PG_POOL is None:
                _PG_POOL = _create_pg_pool()
    return _PG_POOL


def _acquire_pg_conn():
    pool = _get_pg_pool()
    raw_conn = pool.getconn()
    now = time.monotonic()
    last_used = _PG_CONN_LAST_USED.get(id(raw_conn), now)
    if raw_conn.closed or (now - last_used > _PG_IDLE_RECYCLE_SECONDS):
        _PG_CONN_LAST_USED.pop(id(raw_conn), None)
        pool.putconn(raw_conn, close=True)
        raw_conn = pool.getconn()
    return raw_conn


def _release_pg_conn(raw_conn, broken: bool = False):
    pool = _get_pg_pool()
    if broken or raw_conn.closed:
        _PG_CONN_LAST_USED.pop(id(raw_conn), None)
        pool.putconn(raw_conn, close=True)
    else:
        _PG_CONN_LAST_USED[id(raw_conn)] = time.monotonic()
        pool.putconn(raw_conn)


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
        pass  # Trả về pool bởi get_conn()


def _init_postgres_schema():
    raw_conn = _acquire_pg_conn()
    broken = False
    try:
        cur = raw_conn.cursor()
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

            CREATE INDEX IF NOT EXISTS idx_billiardtables_shopid ON BilliardTables(ShopId);
            CREATE INDEX IF NOT EXISTS idx_menuitems_shopid ON MenuItems(ShopId);
            CREATE INDEX IF NOT EXISTS idx_tableorders_shopid_tableid ON TableOrders(ShopId, TableId);
            CREATE INDEX IF NOT EXISTS idx_invoices_shopid_end ON Invoices(ShopId, EndTimeMs DESC);
            CREATE INDEX IF NOT EXISTS idx_invoiceitems_invoiceid ON InvoiceItems(InvoiceId);
            """
        )
        raw_conn.commit()
    except Exception:
        broken = True
        raw_conn.rollback()
        raise
    finally:
        _release_pg_conn(raw_conn, broken=broken)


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

            CREATE INDEX IF NOT EXISTS idx_billiardtables_shopid ON BilliardTables(ShopId);
            CREATE INDEX IF NOT EXISTS idx_menuitems_shopid ON MenuItems(ShopId);
            CREATE INDEX IF NOT EXISTS idx_tableorders_shopid_tableid ON TableOrders(ShopId, TableId);
            CREATE INDEX IF NOT EXISTS idx_invoices_shopid_end ON Invoices(ShopId, EndTimeMs DESC);
            CREATE INDEX IF NOT EXISTS idx_invoiceitems_invoiceid ON InvoiceItems(InvoiceId);
            """
        )
        conn.commit()
    finally:
        conn.close()


@contextmanager
def get_conn(commit: bool = True):
    if ACTIVE_ENGINE == "postgres":
        raw_conn = _acquire_pg_conn()
        broken = False
        conn = _PgConnWrapper(raw_conn)
        try:
            yield conn
            if commit:
                raw_conn.commit()
            else:
                raw_conn.rollback()
        except Exception as exc:
            if psycopg2 is not None and isinstance(exc, (psycopg2.OperationalError, psycopg2.InterfaceError)):
                broken = True
            try:
                if not raw_conn.closed:
                    raw_conn.rollback()
            except Exception:
                broken = True
            raise
        finally:
            _release_pg_conn(raw_conn, broken=broken)
        return

    if ACTIVE_ENGINE == "mssql":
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
                "persistent": True,
                "server": row[0],
                "database": row[1],
            }
        if ACTIVE_ENGINE == "mssql":
            cur.execute("SELECT @@SERVERNAME, DB_NAME(), 1")
            row = cur.fetchone()
            return {
                "ok": True,
                "engine": "mssql",
                "persistent": True,
                "server": row[0],
                "database": row[1],
            }
        cur.execute("SELECT sqlite_version(), 1")
        row = cur.fetchone()
        return {
            "ok": True,
            "engine": "sqlite",
            "persistent": not IS_EPHEMERAL_SQLITE,
            "ephemeral": IS_EPHEMERAL_SQLITE,
            "server": f"SQLite {row[0]}",
            "database": SQLITE_PATH.name,
        }


def init_database():
    print(
        f"[DB] ACTIVE_ENGINE={ACTIVE_ENGINE} | IS_RENDER={IS_RENDER} | "
        f"HAS_DATABASE_URL={bool(DATABASE_URL)}"
    )
    if IS_EPHEMERAL_SQLITE:
        print(
            "[DB] CANH BAO: Dang chay SQLite tam thoi tren Render vi chua co DATABASE_URL hop le! "
            "Du lieu se bi reset ve mac dinh moi khi server ngu/restart!"
        )
    if ACTIVE_ENGINE == "postgres":
        _init_postgres_schema()
    elif ACTIVE_ENGINE == "sqlite":
        _init_sqlite_schema()
