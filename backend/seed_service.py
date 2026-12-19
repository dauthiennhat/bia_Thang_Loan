import time
from datetime import datetime
from typing import Optional

from backend.auth import hash_password
from backend.db import ACTIVE_ENGINE, get_conn, insert_returning_id, tbl


def ms_to_dt_param(ms: Optional[int]):
    if ms is None:
        return None
    dt = datetime.fromtimestamp(ms / 1000.0)
    return dt if ACTIVE_ENGINE == "mssql" else dt.isoformat(sep=" ", timespec="seconds")


def seed_shop_data(
    cur,
    shop_id: int,
    shop_name: str,
    phone: str = "",
    address: str = "",
    default_rate: int = 60000,
    include_sample_activity: bool = True,
) -> None:
    now_ms = int(time.time() * 1000)
    prefix = f"s{shop_id}_"

    cur.execute(
        f"""
        INSERT INTO {tbl('ShopSettings')} (ShopId, ShopName, Phone, Address, DefaultRate)
        VALUES (?, ?, ?, ?, ?)
        """,
        (shop_id, shop_name, phone, address, default_rate),
    )

    menu_seed = [
        (f"{prefix}m1", shop_id, "Trà sữa trân châu đường đen", "Trà sữa", 30000, "🧋"),
        (f"{prefix}m2", shop_id, "Trà sữa matcha kem cheese", "Trà sữa", 35000, "🍵"),
        (f"{prefix}m3", shop_id, "Trà đào cam sả", "Trà sữa", 28000, "🍑"),
        (f"{prefix}m4", shop_id, "Trà chanh giã tay", "Nước giải khát", 20000, "🍋"),
        (f"{prefix}m5", shop_id, "Sting dâu", "Nước giải khát", 15000, "🥤"),
        (f"{prefix}m6", shop_id, "Bò húc (Redbull)", "Nước giải khát", 20000, "⚡"),
        (f"{prefix}m7", shop_id, "Cà phê sữa đá", "Nước giải khát", 22000, "☕"),
        (f"{prefix}m8", shop_id, "Nước suối Aquafina", "Nước giải khát", 10000, "💧"),
        (f"{prefix}m9", shop_id, "Hướng dương rang bơ", "Đồ ăn vặt", 20000, "🌻"),
        (f"{prefix}m10", shop_id, "Khô gà lá chanh", "Đồ ăn vặt", 30000, "🍗"),
    ]
    cur.executemany(
        f"INSERT INTO {tbl('MenuItems')} (Id, ShopId, Name, Category, Price, Icon) VALUES (?, ?, ?, ?, ?, ?)",
        menu_seed,
    )

    t2_start_ms = (now_ms - 47 * 60 * 1000) if include_sample_activity else None
    tables_seed = [
        (f"{prefix}t1", shop_id, "Bàn 01", "Lỗ", default_rate, "empty", None, None, "", 0, "vnd", 1),
        (
            f"{prefix}t2",
            shop_id,
            "Bàn 02",
            "Lỗ",
            default_rate,
            "playing" if include_sample_activity else "empty",
            t2_start_ms,
            ms_to_dt_param(t2_start_ms),
            "Khách quen" if include_sample_activity else "",
            0,
            "vnd",
            2,
        ),
        (f"{prefix}t3", shop_id, "Bàn 03", "Lỗ", default_rate, "empty", None, None, "", 0, "vnd", 3),
        (f"{prefix}t4", shop_id, "Bàn 04", "Lỗ", default_rate, "empty", None, None, "", 0, "vnd", 4),
        (f"{prefix}t5", shop_id, "Bàn 05", "Phăng", max(40000, default_rate - 10000), "empty", None, None, "", 0, "vnd", 5),
        (f"{prefix}t6", shop_id, "Bàn 06", "Phăng", max(40000, default_rate - 10000), "empty", None, None, "", 0, "vnd", 6),
        (f"{prefix}t7", shop_id, "Bàn VIP 1", "Lỗ", default_rate + 20000, "empty", None, None, "", 0, "vnd", 7),
        (f"{prefix}t8", shop_id, "Bàn VIP 2", "Lỗ", default_rate + 20000, "empty", None, None, "", 0, "vnd", 8),
    ]
    cur.executemany(
        f"""
        INSERT INTO {tbl('BilliardTables')}
        (Id, ShopId, Name, TableType, HourlyRate, Status, StartTimeMs, StartTimeAt, Note, DiscountVal, DiscountType, SortOrder)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        tables_seed,
    )

    if include_sample_activity:
        cur.executemany(
            f"""
            INSERT INTO {tbl('TableOrders')} (ShopId, TableId, MenuItemId, ItemName, UnitPrice, Quantity)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (shop_id, f"{prefix}t2", f"{prefix}m1", "Trà sữa trân châu đường đen", 30000, 2),
                (shop_id, f"{prefix}t2", f"{prefix}m5", "Sting dâu", 15000, 1),
            ],
        )

        inv_start_ms = now_ms - 180 * 60 * 1000
        inv_end_ms = now_ms - 90 * 60 * 1000
        inv_code = f"HD{str(now_ms)[-6:]}"
        inv_id = insert_returning_id(
            cur,
            "Invoices",
            [
                "ShopId",
                "Code",
                "InvoiceType",
                "TableId",
                "TableName",
                "TableType",
                "StartTimeMs",
                "EndTimeMs",
                "StartTimeAt",
                "EndTimeAt",
                "DurationMinutes",
                "HourlyRate",
                "TimeCost",
                "DrinkCost",
                "Discount",
                "Total",
                "Note",
            ],
            (
                shop_id,
                inv_code,
                "table",
                f"{prefix}t1",
                "Bàn 01",
                "Lỗ",
                inv_start_ms,
                inv_end_ms,
                ms_to_dt_param(inv_start_ms),
                ms_to_dt_param(inv_end_ms),
                90,
                default_rate,
                int(default_rate * 1.5),
                60000,
                0,
                int(default_rate * 1.5) + 60000,
                "Hóa đơn mẫu",
            ),
        )
        cur.execute(
            f"""
            INSERT INTO {tbl('InvoiceItems')} (InvoiceId, MenuItemId, ItemName, UnitPrice, Quantity)
            VALUES (?, ?, ?, ?, ?)
            """,
            (inv_id, f"{prefix}m1", "Trà sữa trân châu đường đen", 30000, 2),
        )


def ensure_default_shop():
    with get_conn() as conn:
        cur = conn.cursor()
        # Nâng cấp mật khẩu PLAIN_INIT nếu còn từ bản cũ
        cur.execute(f"SELECT Id, PasswordHash FROM {tbl('Shops')} WHERE PasswordHash LIKE ?", ("PLAIN_INIT:%",))
        for r in cur.fetchall():
            raw_pw = str(r[1]).split("PLAIN_INIT:", 1)[1]
            cur.execute(
                f"UPDATE {tbl('Shops')} SET PasswordHash = ? WHERE Id = ?",
                (hash_password(raw_pw), int(r[0])),
            )

        # Chỉ tạo quán mẫu lần đầu tiên khi bảng Shops hoàn toàn trống
        # (tránh tạo lại quán mặc định nếu chủ quán đã đổi tên đăng nhập)
        cur.execute(f"SELECT COUNT(*) FROM {tbl('Shops')}")
        shop_count = int(cur.fetchone()[0])
        if shop_count == 0:
            shop_id = insert_returning_id(
                cur,
                "Shops",
                ["Username", "PasswordHash", "OwnerName"],
                ("thangloan", hash_password("123456"), "Bi a Thắng Loan"),
            )
            seed_shop_data(
                cur,
                shop_id=shop_id,
                shop_name="BI A THẮNG LOAN",
                phone="0988 123 456",
                address="Số 168 Đường Lớn, Thị xã Từ Sơn, Bắc Ninh",
                default_rate=60000,
                include_sample_activity=True,
            )
