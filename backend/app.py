import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.auth import (
    create_session,
    delete_session,
    extract_token,
    get_current_shop,
    hash_password,
    update_cached_username,
    verify_password,
)
from backend.db import check_health, get_conn, init_database, insert_returning_id, tbl
from backend.seed_service import ensure_default_shop, ms_to_dt_param, seed_shop_data

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_database()
    ensure_default_shop()
    yield


app = FastAPI(title="Bi a Thắng Loan - Multi-Shop & PWA API", version="2.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


# ===================== PYDANTIC MODELS =====================
class RegisterReq(BaseModel):
    username: str = Field(..., min_length=3, max_length=60)
    password: str = Field(..., min_length=4, max_length=100)
    shopName: str = Field(..., min_length=2, max_length=150)
    phone: str = ""
    address: str = ""
    defaultRate: int = Field(60000, ge=0)


class LoginReq(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=100)


class CreateTableReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    type: str = Field(..., min_length=1, max_length=50)
    rate: int = Field(..., ge=0)


class UpdateRateReq(BaseModel):
    rate: int = Field(..., ge=0)


class UpdateTableMetaReq(BaseModel):
    note: Optional[str] = None
    discountVal: Optional[float] = None
    discountType: Optional[str] = None


class AddOrderReq(BaseModel):
    menuId: str


class ChangeOrderQtyReq(BaseModel):
    delta: int


class TransferTableReq(BaseModel):
    targetTableId: str


class InvoiceOrderItem(BaseModel):
    id: Optional[str] = None
    name: str
    price: int
    qty: int


class CheckoutReq(BaseModel):
    sourceTableId: Optional[str] = None
    code: str
    type: str
    tableName: str
    tableType: Optional[str] = None
    startTime: Optional[int] = None
    endTime: int
    durationMinutes: int = 0
    rate: int = 0
    timeCost: int = 0
    orders: List[InvoiceOrderItem] = []
    drinkCost: int = 0
    discount: int = 0
    total: int = 0
    note: str = ""


class MenuItemReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    category: str = Field(..., min_length=1, max_length=80)
    price: int = Field(..., ge=0)
    icon: str = "🥤"


class SettingsReq(BaseModel):
    shopName: str = Field(..., min_length=1, max_length=150)
    phone: str = ""
    address: str = ""
    defaultRate: int = Field(..., ge=0)


class UpdateUsernameReq(BaseModel):
    username: str = Field(..., min_length=3, max_length=60)


class ChangePasswordReq(BaseModel):
    currentPassword: str = Field(..., min_length=1, max_length=100)
    newPassword: str = Field(..., min_length=4, max_length=100)
    confirmPassword: str = Field(..., min_length=4, max_length=100)


# ===================== HELPERS =====================
def now_ms() -> int:
    return int(time.time() * 1000)


def _fetch_tables_with_cursor(cur, shop_id: int) -> list:
    cur.execute(
        f"""
        SELECT Id, Name, TableType, HourlyRate, Status, StartTimeMs, Note, DiscountVal, DiscountType
        FROM {tbl('BilliardTables')}
        WHERE ShopId = ?
        ORDER BY SortOrder ASC, CreatedAt ASC, Id ASC
        """,
        (shop_id,),
    )
    tables_rows = cur.fetchall()

    cur.execute(
        f"""
        SELECT TableId, MenuItemId, Id, ItemName, UnitPrice, Quantity
        FROM {tbl('TableOrders')}
        WHERE ShopId = ?
        ORDER BY Id ASC
        """,
        (shop_id,),
    )
    orders_by_table = {}
    for r in cur.fetchall():
        orders_by_table.setdefault(r[0], []).append(
            {
                "id": r[1] if r[1] is not None else str(r[2]),
                "name": r[3],
                "price": int(r[4]),
                "qty": int(r[5]),
            }
        )

    return [
        {
            "id": r[0],
            "name": r[1],
            "type": r[2],
            "rate": int(r[3]),
            "status": r[4],
            "startTime": int(r[5]) if r[5] is not None else None,
            "orders": orders_by_table.get(r[0], []),
            "note": r[6] or "",
            "discountVal": float(r[7] or 0),
            "discountType": r[8] or "vnd",
        }
        for r in tables_rows
    ]


def _fetch_full_state_with_cursor(cur, shop_id: int) -> dict:
    # 1. Settings
    cur.execute(
        f"SELECT ShopName, Phone, Address, DefaultRate FROM {tbl('ShopSettings')} WHERE ShopId = ?",
        (shop_id,),
    )
    s_row = cur.fetchone()
    settings = {
        "shopName": s_row[0] if s_row else "BI A THẮNG LOAN",
        "phone": s_row[1] if s_row else "",
        "address": s_row[2] if s_row else "",
        "defaultRate": int(s_row[3]) if s_row else 60000,
    }

    # 2. Menu
    cur.execute(
        f"SELECT Id, Name, Category, Price, Icon FROM {tbl('MenuItems')} WHERE ShopId = ? ORDER BY CreatedAt ASC, Id ASC",
        (shop_id,),
    )
    menu = [
        {
            "id": r[0],
            "name": r[1],
            "category": r[2],
            "price": int(r[3]),
            "icon": r[4],
        }
        for r in cur.fetchall()
    ]

    # 3. Tables + active orders
    tables = _fetch_tables_with_cursor(cur, shop_id)

    # 4. Invoices + items
    cur.execute(
        f"""
        SELECT Id, Code, InvoiceType, TableName, TableType, StartTimeMs, EndTimeMs,
               DurationMinutes, HourlyRate, TimeCost, DrinkCost, Discount, Total, Note
        FROM {tbl('Invoices')}
        WHERE ShopId = ?
        ORDER BY EndTimeMs DESC, Id DESC
        """,
        (shop_id,),
    )
    inv_rows = cur.fetchall()

    items_by_inv = {}
    if inv_rows:
        cur.execute(
            f"""
            SELECT ii.InvoiceId, ii.MenuItemId, ii.Id, ii.ItemName, ii.UnitPrice, ii.Quantity
            FROM {tbl('InvoiceItems')} ii
            JOIN {tbl('Invoices')} i ON i.Id = ii.InvoiceId
            WHERE i.ShopId = ?
            ORDER BY ii.Id ASC
            """,
            (shop_id,),
        )
        for r in cur.fetchall():
            items_by_inv.setdefault(r[0], []).append(
                {
                    "id": r[1] if r[1] is not None else str(r[2]),
                    "name": r[3],
                    "price": int(r[4]),
                    "qty": int(r[5]),
                }
            )

    invoices = [
        {
            "code": r[1],
            "type": r[2],
            "tableName": r[3],
            "tableType": r[4],
            "startTime": int(r[5]) if r[5] is not None else None,
            "endTime": int(r[6]),
            "durationMinutes": int(r[7]),
            "rate": int(r[8]),
            "timeCost": int(r[9]),
            "orders": items_by_inv.get(r[0], []),
            "drinkCost": int(r[10]),
            "discount": int(r[11]),
            "total": int(r[12]),
            "note": r[13] or "",
        }
        for r in inv_rows
    ]

    return {
        "settings": settings,
        "tables": tables,
        "menu": menu,
        "invoices": invoices,
    }


def fetch_full_state(shop_id: int) -> dict:
    with get_conn(commit=False) as conn:
        return _fetch_full_state_with_cursor(conn.cursor(), shop_id)


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key="btl_session",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=30 * 24 * 3600,
    )


# ===================== PWA & STATIC ROUTES =====================
@app.get("/")
def serve_index():
    return FileResponse(str(FRONTEND_DIR / "index.html"))


@app.get("/manifest.json")
def serve_manifest():
    return FileResponse(str(FRONTEND_DIR / "manifest.json"), media_type="application/manifest+json")


@app.get("/sw.js")
def serve_sw():
    return FileResponse(str(FRONTEND_DIR / "sw.js"), media_type="application/javascript")


@app.get("/icons/{filename}")
def serve_icon(filename: str):
    target = (FRONTEND_DIR / "icons" / filename).resolve()
    icons_root = (FRONTEND_DIR / "icons").resolve()
    if not str(target).startswith(str(icons_root)) or not target.is_file():
        raise HTTPException(status_code=404, detail="Icon not found")
    return FileResponse(str(target))


@app.get("/api/health")
def api_health():
    try:
        return check_health()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi kết nối cơ sở dữ liệu: {exc}")


# ===================== AUTH ROUTES =====================
@app.post("/api/auth/register")
def api_register(req: RegisterReq, response: Response):
    username = req.username.strip().lower()
    if not username.replace("_", "").replace(".", "").replace("-", "").isalnum():
        raise HTTPException(status_code=400, detail="Tên đăng nhập chỉ dùng chữ, số, dấu chấm hoặc gạch dưới.")

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT 1 FROM {tbl('Shops')} WHERE LOWER(Username) = ?", (username,))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="Tên đăng nhập này đã có người sử dụng.")

        shop_id = insert_returning_id(
            cur,
            "Shops",
            ["Username", "PasswordHash", "OwnerName"],
            (username, hash_password(req.password), req.shopName.strip()),
        )
        seed_shop_data(
            cur,
            shop_id=shop_id,
            shop_name=req.shopName.strip(),
            phone=req.phone.strip(),
            address=req.address.strip(),
            default_rate=req.defaultRate,
            include_sample_activity=False,
        )

    token = create_session(shop_id)
    set_session_cookie(response, token)
    return {
        "token": token,
        "shop": {"shopId": shop_id, "username": username, "ownerName": req.shopName.strip()},
        "state": fetch_full_state(shop_id),
    }


@app.post("/api/auth/login")
def api_login(req: LoginReq, response: Response):
    username = req.username.strip().lower()
    with get_conn(commit=False) as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT Id, Username, PasswordHash, OwnerName FROM {tbl('Shops')} WHERE LOWER(Username) = ?",
            (username,),
        )
        row = cur.fetchone()
        if not row or not verify_password(req.password, row[2]):
            raise HTTPException(status_code=401, detail="Sai tên đăng nhập hoặc mật khẩu.")
        shop_id = int(row[0])
        shop_info = {"shopId": shop_id, "username": row[1], "ownerName": row[3]}

    token = create_session(shop_id)
    set_session_cookie(response, token)
    return {
        "token": token,
        "shop": shop_info,
        "state": fetch_full_state(shop_id),
    }


@app.post("/api/auth/logout")
def api_logout(request: Request, response: Response, authorization: Optional[str] = Header(default=None)):
    token = extract_token(request, authorization)
    if token:
        delete_session(token)
    response.delete_cookie("btl_session")
    return {"ok": True}


@app.get("/api/auth/me")
def api_me(shop: dict = Depends(get_current_shop)):
    return {
        "shop": {"shopId": shop["shopId"], "username": shop["username"], "ownerName": shop["ownerName"]},
        "state": fetch_full_state(shop["shopId"]),
    }


# ===================== SHOP DATA ROUTES =====================
@app.get("/api/state")
def api_get_state(shop: dict = Depends(get_current_shop)):
    return fetch_full_state(shop["shopId"])


@app.post("/api/tables")
def api_create_table(req: CreateTableReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    table_id = f"s{shop_id}_t{now_ms()}"
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT COALESCE(MAX(SortOrder), 0) + 1 FROM {tbl('BilliardTables')} WHERE ShopId = ?",
            (shop_id,),
        )
        next_order = int(cur.fetchone()[0])
        cur.execute(
            f"""
            INSERT INTO {tbl('BilliardTables')} (Id, ShopId, Name, TableType, HourlyRate, Status, SortOrder)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (table_id, shop_id, req.name.strip(), req.type.strip(), req.rate, "empty", next_order),
        )
        return {"tables": _fetch_tables_with_cursor(cur, shop_id)}


@app.delete("/api/tables/{table_id}")
def api_delete_table(table_id: str, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT Status FROM {tbl('BilliardTables')} WHERE Id = ? AND ShopId = ?",
            (table_id, shop_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy bàn")
        if row[0] == "playing":
            raise HTTPException(status_code=400, detail="Không thể xóa bàn đang chơi!")
        cur.execute(
            f"DELETE FROM {tbl('BilliardTables')} WHERE Id = ? AND ShopId = ?",
            (table_id, shop_id),
        )
        return {"tables": _fetch_tables_with_cursor(cur, shop_id)}


@app.post("/api/tables/{table_id}/start")
def api_start_table(table_id: str, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    start_ms = now_ms()
    start_dt = ms_to_dt_param(start_ms)
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT Status FROM {tbl('BilliardTables')} WHERE Id = ? AND ShopId = ?",
            (table_id, shop_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy bàn")
        cur.execute(
            f"DELETE FROM {tbl('TableOrders')} WHERE TableId = ? AND ShopId = ?",
            (table_id, shop_id),
        )
        cur.execute(
            f"""
            UPDATE {tbl('BilliardTables')}
            SET Status = ?,
                StartTimeMs = ?,
                StartTimeAt = ?,
                Note = ?,
                DiscountVal = 0,
                DiscountType = ?
            WHERE Id = ? AND ShopId = ?
            """,
            ("playing", start_ms, start_dt, "", "vnd", table_id, shop_id),
        )
        return {"tables": _fetch_tables_with_cursor(cur, shop_id)}


@app.patch("/api/tables/{table_id}/rate")
def api_update_table_rate(table_id: str, req: UpdateRateReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"UPDATE {tbl('BilliardTables')} SET HourlyRate = ? WHERE Id = ? AND ShopId = ?",
            (req.rate, table_id, shop_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Không tìm thấy bàn")
        return {"tables": _fetch_tables_with_cursor(cur, shop_id)}


@app.patch("/api/tables/{table_id}/meta")
def api_update_table_meta(table_id: str, req: UpdateTableMetaReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT Note, DiscountVal, DiscountType FROM {tbl('BilliardTables')} WHERE Id = ? AND ShopId = ?",
            (table_id, shop_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy bàn")
        note = req.note if req.note is not None else row[0]
        discount_val = req.discountVal if req.discountVal is not None else row[1]
        discount_type = req.discountType if req.discountType is not None else row[2]
        cur.execute(
            f"""
            UPDATE {tbl('BilliardTables')}
            SET Note = ?, DiscountVal = ?, DiscountType = ?
            WHERE Id = ? AND ShopId = ?
            """,
            (note, discount_val, discount_type, table_id, shop_id),
        )
    return {"ok": True}


@app.post("/api/tables/{table_id}/orders")
def api_add_table_order(table_id: str, req: AddOrderReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT 1 FROM {tbl('BilliardTables')} WHERE Id = ? AND ShopId = ?",
            (table_id, shop_id),
        )
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Không tìm thấy bàn")

        cur.execute(
            f"SELECT Name, Price FROM {tbl('MenuItems')} WHERE Id = ? AND ShopId = ?",
            (req.menuId, shop_id),
        )
        menu_row = cur.fetchone()
        if not menu_row:
            raise HTTPException(status_code=404, detail="Không tìm thấy món trong menu")

        cur.execute(
            f"SELECT Id, Quantity FROM {tbl('TableOrders')} WHERE TableId = ? AND MenuItemId = ? AND ShopId = ?",
            (table_id, req.menuId, shop_id),
        )
        existing = cur.fetchone()
        if existing:
            cur.execute(
                f"UPDATE {tbl('TableOrders')} SET Quantity = Quantity + 1 WHERE Id = ? AND ShopId = ?",
                (existing[0], shop_id),
            )
        else:
            cur.execute(
                f"""
                INSERT INTO {tbl('TableOrders')} (ShopId, TableId, MenuItemId, ItemName, UnitPrice, Quantity)
                VALUES (?, ?, ?, ?, ?, 1)
                """,
                (shop_id, table_id, req.menuId, menu_row[0], int(menu_row[1])),
            )
        return {"tables": _fetch_tables_with_cursor(cur, shop_id)}


@app.patch("/api/tables/{table_id}/orders/{menu_id}")
def api_change_order_qty(table_id: str, menu_id: str, req: ChangeOrderQtyReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT Id, MenuItemId, Quantity FROM {tbl('TableOrders')} WHERE TableId = ? AND ShopId = ?",
            (table_id, shop_id),
        )
        target_row = None
        for r in cur.fetchall():
            if r[1] == menu_id or str(r[0]) == menu_id:
                target_row = r
                break
        if not target_row:
            raise HTTPException(status_code=404, detail="Không tìm thấy món trong bàn")
        new_qty = int(target_row[2]) + req.delta
        if new_qty <= 0:
            cur.execute(f"DELETE FROM {tbl('TableOrders')} WHERE Id = ? AND ShopId = ?", (target_row[0], shop_id))
        else:
            cur.execute(
                f"UPDATE {tbl('TableOrders')} SET Quantity = ? WHERE Id = ? AND ShopId = ?",
                (new_qty, target_row[0], shop_id),
            )
        return {"tables": _fetch_tables_with_cursor(cur, shop_id)}


@app.post("/api/tables/{source_id}/transfer")
def api_transfer_table(source_id: str, req: TransferTableReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    if source_id == req.targetTableId:
        raise HTTPException(status_code=400, detail="Không thể chuyển sang chính bàn đang chơi")
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT Status, StartTimeMs, StartTimeAt, Note, DiscountVal, DiscountType
            FROM {tbl('BilliardTables')} WHERE Id = ? AND ShopId = ?
            """,
            (source_id, shop_id),
        )
        src = cur.fetchone()
        if not src or src[0] != "playing":
            raise HTTPException(status_code=400, detail="Bàn nguồn không ở trạng thái đang chơi")

        cur.execute(
            f"SELECT Status FROM {tbl('BilliardTables')} WHERE Id = ? AND ShopId = ?",
            (req.targetTableId, shop_id),
        )
        tgt = cur.fetchone()
        if not tgt or tgt[0] != "empty":
            raise HTTPException(status_code=400, detail="Bàn đích phải là bàn trống")

        cur.execute(
            f"""
            UPDATE {tbl('BilliardTables')}
            SET Status = ?,
                StartTimeMs = ?,
                StartTimeAt = ?,
                Note = ?,
                DiscountVal = ?,
                DiscountType = ?
            WHERE Id = ? AND ShopId = ?
            """,
            ("playing", src[1], src[2], src[3], src[4], src[5], req.targetTableId, shop_id),
        )
        cur.execute(
            f"UPDATE {tbl('TableOrders')} SET TableId = ? WHERE TableId = ? AND ShopId = ?",
            (req.targetTableId, source_id, shop_id),
        )
        cur.execute(
            f"""
            UPDATE {tbl('BilliardTables')}
            SET Status = ?,
                StartTimeMs = NULL,
                StartTimeAt = NULL,
                Note = ?,
                DiscountVal = 0,
                DiscountType = ?
            WHERE Id = ? AND ShopId = ?
            """,
            ("empty", "", "vnd", source_id, shop_id),
        )
        return {"tables": _fetch_tables_with_cursor(cur, shop_id)}


@app.post("/api/tables/apply-default-rate")
def api_apply_default_rate(shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT DefaultRate FROM {tbl('ShopSettings')} WHERE ShopId = ?", (shop_id,))
        row = cur.fetchone()
        default_rate = int(row[0]) if row else 60000
        cur.execute(
            f"UPDATE {tbl('BilliardTables')} SET HourlyRate = ? WHERE Status = ? AND ShopId = ?",
            (default_rate, "empty", shop_id),
        )
        return {"tables": _fetch_tables_with_cursor(cur, shop_id)}


# --- Invoices / Checkout ---
@app.post("/api/invoices/checkout")
def api_checkout(req: CheckoutReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        code = req.code.strip()
        cur.execute(
            f"SELECT 1 FROM {tbl('Invoices')} WHERE ShopId = ? AND Code = ?",
            (shop_id, code),
        )
        if cur.fetchone():
            code = f"{code}_{str(now_ms())[-4:]}"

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
                code,
                req.type,
                req.sourceTableId,
                req.tableName,
                req.tableType,
                req.startTime,
                req.endTime,
                ms_to_dt_param(req.startTime),
                ms_to_dt_param(req.endTime),
                req.durationMinutes,
                req.rate,
                req.timeCost,
                req.drinkCost,
                req.discount,
                req.total,
                req.note or "",
            ),
        )

        for item in req.orders:
            menu_id = item.id
            if menu_id:
                cur.execute(
                    f"SELECT 1 FROM {tbl('MenuItems')} WHERE Id = ? AND ShopId = ?",
                    (menu_id, shop_id),
                )
                if not cur.fetchone():
                    menu_id = None
            cur.execute(
                f"""
                INSERT INTO {tbl('InvoiceItems')} (InvoiceId, MenuItemId, ItemName, UnitPrice, Quantity)
                VALUES (?, ?, ?, ?, ?)
                """,
                (inv_id, menu_id, item.name, item.price, item.qty),
            )

        if req.sourceTableId:
            cur.execute(
                f"DELETE FROM {tbl('TableOrders')} WHERE TableId = ? AND ShopId = ?",
                (req.sourceTableId, shop_id),
            )
            cur.execute(
                f"""
                UPDATE {tbl('BilliardTables')}
                SET Status = ?,
                    StartTimeMs = NULL,
                    StartTimeAt = NULL,
                    Note = ?,
                    DiscountVal = 0,
                    DiscountType = ?
                WHERE Id = ? AND ShopId = ?
                """,
                ("empty", "", "vnd", req.sourceTableId, shop_id),
            )
        return _fetch_full_state_with_cursor(cur, shop_id)


@app.delete("/api/invoices")
def api_clear_invoices(shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            DELETE FROM {tbl('InvoiceItems')}
            WHERE InvoiceId IN (SELECT Id FROM {tbl('Invoices')} WHERE ShopId = ?)
            """,
            (shop_id,),
        )
        cur.execute(f"DELETE FROM {tbl('Invoices')} WHERE ShopId = ?", (shop_id,))
        return _fetch_full_state_with_cursor(cur, shop_id)


# --- Menu ---
@app.post("/api/menu")
def api_create_menu_item(req: MenuItemReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    menu_id = f"s{shop_id}_m{now_ms()}"
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            INSERT INTO {tbl('MenuItems')} (Id, ShopId, Name, Category, Price, Icon)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (menu_id, shop_id, req.name.strip(), req.category.strip(), req.price, req.icon.strip() or "🥤"),
        )
        return _fetch_full_state_with_cursor(cur, shop_id)


@app.put("/api/menu/{menu_id}")
def api_update_menu_item(menu_id: str, req: MenuItemReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            UPDATE {tbl('MenuItems')}
            SET Name = ?, Category = ?, Price = ?, Icon = ?
            WHERE Id = ? AND ShopId = ?
            """,
            (req.name.strip(), req.category.strip(), req.price, req.icon.strip() or "🥤", menu_id, shop_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Không tìm thấy món")
        return _fetch_full_state_with_cursor(cur, shop_id)


@app.delete("/api/menu/{menu_id}")
def api_delete_menu_item(menu_id: str, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"UPDATE {tbl('TableOrders')} SET MenuItemId = NULL WHERE MenuItemId = ? AND ShopId = ?",
            (menu_id, shop_id),
        )
        cur.execute(
            f"DELETE FROM {tbl('MenuItems')} WHERE Id = ? AND ShopId = ?",
            (menu_id, shop_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Không tìm thấy món")
        return _fetch_full_state_with_cursor(cur, shop_id)


# --- Settings & Reset ---
@app.put("/api/account/username")
def api_update_username(req: UpdateUsernameReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    username = req.username.strip().lower()
    if not username.replace("_", "").replace(".", "").replace("-", "").isalnum():
        raise HTTPException(status_code=400, detail="Tên đăng nhập chỉ dùng chữ, số, dấu chấm hoặc gạch dưới.")

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT Id FROM {tbl('Shops')} WHERE LOWER(Username) = ? AND Id <> ?",
            (username, shop_id),
        )
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="Tên đăng nhập này đã có người sử dụng.")
        cur.execute(
            f"UPDATE {tbl('Shops')} SET Username = ? WHERE Id = ?",
            (username, shop_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản quán")
    update_cached_username(shop_id, username)
    return {"ok": True, "username": username}


@app.put("/api/account/password")
def api_change_password(req: ChangePasswordReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    if req.newPassword != req.confirmPassword:
        raise HTTPException(status_code=400, detail="Mật khẩu mới và mật khẩu xác nhận không khớp.")

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT PasswordHash FROM {tbl('Shops')} WHERE Id = ?",
            (shop_id,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản quán")
        if not verify_password(req.currentPassword, row[0]):
            raise HTTPException(status_code=400, detail="Mật khẩu hiện tại không đúng.")

        cur.execute(
            f"UPDATE {tbl('Shops')} SET PasswordHash = ? WHERE Id = ?",
            (hash_password(req.newPassword), shop_id),
        )
    return {"ok": True}


@app.put("/api/settings")
def api_update_settings(req: SettingsReq, shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            UPDATE {tbl('ShopSettings')}
            SET ShopName = ?, Phone = ?, Address = ?, DefaultRate = ?
            WHERE ShopId = ?
            """,
            (req.shopName.strip(), req.phone.strip(), req.address.strip(), req.defaultRate, shop_id),
        )
        return _fetch_full_state_with_cursor(cur, shop_id)


@app.post("/api/reset")
def api_reset_data(shop: dict = Depends(get_current_shop)):
    shop_id = shop["shopId"]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT ShopName, Phone, Address, DefaultRate FROM {tbl('ShopSettings')} WHERE ShopId = ?",
            (shop_id,),
        )
        s_row = cur.fetchone()
        shop_name = s_row[0] if s_row else shop["ownerName"]
        phone = s_row[1] if s_row else ""
        address = s_row[2] if s_row else ""
        default_rate = int(s_row[3]) if s_row else 60000

        cur.execute(f"DELETE FROM {tbl('TableOrders')} WHERE ShopId = ?", (shop_id,))
        cur.execute(
            f"""
            DELETE FROM {tbl('InvoiceItems')}
            WHERE InvoiceId IN (SELECT Id FROM {tbl('Invoices')} WHERE ShopId = ?)
            """,
            (shop_id,),
        )
        cur.execute(f"DELETE FROM {tbl('Invoices')} WHERE ShopId = ?", (shop_id,))
        cur.execute(f"DELETE FROM {tbl('BilliardTables')} WHERE ShopId = ?", (shop_id,))
        cur.execute(f"DELETE FROM {tbl('MenuItems')} WHERE ShopId = ?", (shop_id,))
        cur.execute(f"DELETE FROM {tbl('ShopSettings')} WHERE ShopId = ?", (shop_id,))

        seed_shop_data(
            cur,
            shop_id=shop_id,
            shop_name=shop_name,
            phone=phone,
            address=address,
            default_rate=default_rate,
            include_sample_activity=True,
        )
        return _fetch_full_state_with_cursor(cur, shop_id)
