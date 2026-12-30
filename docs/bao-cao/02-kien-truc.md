# 02 — Báo cáo kiến trúc StockPulse

> Phân tích tại commit `39a4d0e`, ngày 2026-12-26. Đường dẫn tương đối từ gốc dự án.

## 1. Tổng quan

StockPulse là một monorepo hai ứng dụng: API Python đồng bộ (FastAPI + psycopg 3) và SPA React. Trạng thái nằm hoàn toàn trong một cơ sở dữ liệu PostgreSQL 16 có extension TimescaleDB. Không có hàng đợi, không có job nền, không có cache, không có tích hợp ngoài.

### 1.1 Sơ đồ ngữ cảnh

```mermaid
flowchart LR
    V["VIEWER<br/>lãnh đạo, kiểm toán"] --> WEB
    P["PLANNER<br/>hoạch định nhu cầu"] --> WEB
    A["SUPPLY_ADMIN<br/>giám đốc cung ứng, CFO"] --> WEB
    WEB["StockPulse Web<br/>SPA React"] -->|"REST JSON + SSE"| API["StockPulse API<br/>FastAPI"]
    API -->|"SQL qua psycopg"| DB[("TimescaleDB<br/>PostgreSQL 16")]
    EXT["Hệ thống POS, ERP"] -.->|"chưa có tích hợp sẵn<br/>chỉ có thể gọi POST /v1/sales/batch"| API
```

### 1.2 Sơ đồ thành phần

```mermaid
flowchart TB
    subgraph WEBC["apps/web — nginx 1.27 phục vụ bundle tĩnh"]
        APP["App.tsx<br/>toàn bộ state + 4 tab"]
        AG["AuthGate.tsx"]
        FC["ForecastChart.tsx<br/>ECharts"]
        APIC["lib/api.ts<br/>fetch + localStorage"]
        HLP["lib/stockpulse-helpers.ts"]
        APP --> AG
        APP --> FC
        APP --> APIC
        APP --> HLP
    end
    subgraph APIC2["apps/api — uvicorn một tiến trình"]
        MAIN["app/main.py<br/>19 route, DTO, SQL, nghiệp vụ PO"]
        DBM["app/db.py<br/>kết nối, DDL, seed"]
        EV["app/events.py<br/>EventBroadcaster trong bộ nhớ"]
        subgraph ENG["app/engine — hàm thuần"]
            AN["analytics.py<br/>ABC-XYZ, SS, ROP, optimizer"]
            FO["forecast.py<br/>Holt-Winters, Croston-SBA"]
            SI["simulator.py"]
            AU["auth.py<br/>PBKDF2, JWT"]
            CS["csv_export.py"]
        end
        MAIN --> DBM
        MAIN --> EV
        MAIN --> AN
        MAIN --> FO
        MAIN --> SI
        MAIN --> AU
        MAIN --> CS
        SI --> AN
        DBM --> AU
    end
    APIC -->|"HTTP Bearer"| MAIN
    APP -->|"EventSource ?token="| MAIN
    DBM --> PG[("TimescaleDB")]
```

### 1.3 Cấu trúc thư mục

```
stockpulse/
├── .env.example                 # 8 biến; mật khẩu DB và JWT secret mặc định
├── .github/workflows/ci.yml     # 2 job, 5 "lớp" test
├── Makefile                     # up/down/logs + 5 target test
├── docker-compose.yml           # timescaledb, api, web
├── README.md
├── docs/
│   ├── architecture.md          # viết cho v1, chưa cập nhật phần PO/RBAC/SSE
│   └── adr/001-*.md, 002-*.md
└── apps/
    ├── api/
    │   ├── Dockerfile           # python:3.12-slim; chạy unit test trong lúc build
    │   ├── requirements.txt     # 10 gói, ghim phiên bản; lẫn runtime và test
    │   ├── pytest.ini
    │   ├── app/
    │   │   ├── main.py    (826 dòng)
    │   │   ├── db.py      (480 dòng; 170 dòng là dữ liệu seed)
    │   │   ├── events.py  (52 dòng)
    │   │   └── engine/    analytics 302, forecast 151, auth 134, simulator 126, csv_export 67
    │   └── tests/         test_engine 246, test_integration 235, test_stress 123
    └── web/
        ├── Dockerfile           # node:22-alpine → nginx:1.27-alpine
        ├── nginx.conf           # chỉ có try_files fallback
        ├── package.json, vite.config.ts, vitest.config.ts, playwright.config.ts, tsconfig.json
        ├── src/
        │   ├── App.tsx    (1.129 dòng)
        │   ├── components/ AuthGate 159, ForecastChart 181
        │   └── lib/        api 347, stockpulse-helpers 54, __tests__/stockpulse.test.ts 45
        └── tests/stockpulse.e2e.ts (84 dòng)
```

### 1.4 Trách nhiệm từng module

| File | Trách nhiệm thực tế | Nhận xét |
|---|---|---|
| `apps/api/app/main.py` | Khởi tạo app, CORS, DTO Pydantic, xác thực, 19 route, toàn bộ SQL nghiệp vụ PO/sales/audit | Một file gánh bốn tầng (transport, application, domain, persistence) |
| `apps/api/app/db.py` | Chuỗi kết nối, context manager transaction, DDL, seed, reset cho test | DDL và dữ liệu demo nằm chung với hạ tầng kết nối |
| `apps/api/app/events.py` | Phát sự kiện tới các hàng đợi asyncio của client SSE | Trạng thái trong bộ nhớ tiến trình |
| `apps/api/app/engine/analytics.py` | Tổng hợp doanh số bằng DuckDB, phân loại và tính tồn bằng vòng lặp Python; bộ phân bổ PO | Hàm thuần, nhận list dict |
| `apps/api/app/engine/forecast.py` | Hai mô hình dự báo, backtest, khoảng dự báo | Python thuần, không phụ thuộc ngoài |
| `apps/api/app/engine/simulator.py` | Tính lại chỉ số với hệ số sốc | Chép lại ~30 dòng logic của `analytics.py:114-160` |
| `apps/api/app/engine/auth.py` | PBKDF2, ký/kiểm JWT HS256, so sánh role | Tự viết bằng thư viện chuẩn |
| `apps/api/app/engine/csv_export.py` | Dựng CSV thủ công, vô hiệu hoá công thức | |
| `apps/web/src/App.tsx` | Mọi state, mọi handler, cả bốn tab | 22 lần gọi `useState`, 28 `data-testid` |
| `apps/web/src/lib/api.ts` | Kiểu DTO, `apiFetch`, phiên trong `localStorage`, tải CSV | Kiểu viết tay, không sinh từ OpenAPI |

## 2. Mô hình dữ liệu vật lý

Toàn bộ schema nằm trong hằng `SCHEMA_DDL` (`apps/api/app/db.py:41-131`) và được chạy lại mỗi lần API khởi động (`db.py:148-149`, gọi từ `main.py:33-36`). Không có công cụ migration.

**Extension**: `timescaledb` (`db.py:140`). **Sequence**: `po_code_seq START WITH 1000 INCREMENT BY 1` (`db.py:42`). **RLS/policy**: không có. **Trigger**: không có. **View/materialized view/continuous aggregate**: không có.

### 2.1 `users` (`db.py:44-51`)

| Cột | Kiểu | Ràng buộc |
|---|---|---|
| `id` | SERIAL | PRIMARY KEY |
| `email` | TEXT | UNIQUE NOT NULL (phân biệt hoa thường ở mức DB; tra cứu dùng `LOWER(email)`, `main.py:230`, không có index hàm) |
| `full_name` | TEXT | NOT NULL |
| `role` | TEXT | NOT NULL, CHECK IN (`VIEWER`, `PLANNER`, `SUPPLY_ADMIN`) |
| `password_hash` | TEXT | NOT NULL, dạng `pbkdf2_sha256$<vòng>$<salt hex>$<hash hex>` |
| `created_at` | TIMESTAMPTZ | NOT NULL DEFAULT NOW() |

### 2.2 `skus` (`db.py:53-67`)

| Cột | Kiểu | Ràng buộc |
|---|---|---|
| `id` | SERIAL | PRIMARY KEY |
| `sku_code` | TEXT | UNIQUE NOT NULL |
| `name`, `category`, `supplier_name` | TEXT | NOT NULL |
| `unit_cost_vnd`, `unit_price_vnd` | BIGINT | NOT NULL (không có CHECK > 0 ở DB; chỉ Pydantic kiểm) |
| `on_hand_qty` | INT | NOT NULL DEFAULT 0, CHECK ≥ 0 |
| `on_order_qty` | INT | NOT NULL DEFAULT 0, CHECK ≥ 0 |
| `moq` | INT | NOT NULL DEFAULT 10 (không có CHECK) |
| `lead_time_days`, `lead_time_std_days` | REAL | NOT NULL DEFAULT 7.0 / 1.5 (không có CHECK) |
| `created_at` | TIMESTAMPTZ | NOT NULL DEFAULT NOW() |

Không có `updated_at`, không có cột phiên bản (optimistic lock), không có cờ ngừng kinh doanh.

### 2.3 `sales_daily` — hypertable (`db.py:69-77`)

| Cột | Kiểu | Ràng buộc |
|---|---|---|
| `sale_date` | DATE | NOT NULL, thành phần PK, cột phân vùng thời gian |
| `sku_id` | INT | NOT NULL, FK → `skus(id)` ON DELETE CASCADE, thành phần PK |
| `units_sold` | INT | NOT NULL, CHECK ≥ 0 |

- PRIMARY KEY `(sale_date, sku_id)`. ADR-001 và README ghi `(sku_id, sale_date)`; thứ tự thực tế ngược lại.
- `SELECT create_hypertable('sales_daily', 'sale_date', if_not_exists => TRUE)` với khoảng chunk mặc định.
- Index phụ `idx_sales_daily_sku_date (sku_id, sale_date DESC)` phục vụ truy vấn dự báo theo SKU (`main.py:346-354`).
- Không bật compression, retention, continuous aggregate; không truy vấn nào dùng `time_bucket` hay điều kiện thời gian.

### 2.4 `purchase_orders` (`db.py:79-93`)

| Cột | Kiểu | Ràng buộc |
|---|---|---|
| `id` | SERIAL | PRIMARY KEY |
| `po_code` | TEXT | UNIQUE NOT NULL |
| `supplier_name` | TEXT | NOT NULL |
| `status` | TEXT | NOT NULL DEFAULT `SUBMITTED`, CHECK IN (`SUBMITTED`, `APPROVED`, `RECEIVED`, `CANCELLED`) |
| `total_units` | INT | NOT NULL DEFAULT 0 |
| `total_cost_vnd` | BIGINT | NOT NULL DEFAULT 0 |
| `notes` | TEXT | NOT NULL DEFAULT '' |
| `created_by` | TEXT | NOT NULL (email, không FK) |
| `approved_by` | TEXT | NULL |
| `created_at` | TIMESTAMPTZ | NOT NULL DEFAULT NOW() |
| `approved_at`, `received_at`, `cancelled_at` | TIMESTAMPTZ | NULL |

Không lưu người nhận hàng, người huỷ, lý do huỷ (chỉ có trong `audit_logs`). Không có index trên `status` hay `created_at`.

### 2.5 `purchase_order_items` (`db.py:95-106`)

| Cột | Kiểu | Ràng buộc |
|---|---|---|
| `id` | SERIAL | PRIMARY KEY |
| `po_id` | INT | NOT NULL, FK → `purchase_orders(id)` ON DELETE CASCADE |
| `sku_id` | INT | NOT NULL, FK → `skus(id)` ON DELETE RESTRICT |
| `sku_code`, `sku_name` | TEXT | NOT NULL (snapshot) |
| `ordered_qty` | INT | NOT NULL, CHECK > 0 |
| `unit_cost_vnd`, `subtotal_vnd` | BIGINT | NOT NULL |

Index `idx_po_items_po_id (po_id)`. Không có UNIQUE `(po_id, sku_id)` (mã tự gộp trùng trước khi ghi, `main.py:425-427`); không có cột `received_qty`.

### 2.6 `inventory_movements` (`db.py:108-118`)

| Cột | Kiểu | Ràng buộc |
|---|---|---|
| `id` | SERIAL | PRIMARY KEY |
| `sku_id` | INT | NOT NULL, FK → `skus(id)` ON DELETE CASCADE |
| `po_id` | INT | NULL, FK → `purchase_orders(id)` ON DELETE SET NULL |
| `movement_type` | TEXT | NOT NULL (không CHECK; giá trị thực dùng: `PO_COMMITTED`, `PO_RECEIVED`, `PO_CANCELLED`, `SALE_DEDUCTION`) |
| `delta_on_hand`, `delta_on_order` | INT | NOT NULL DEFAULT 0 |
| `actor_email` | TEXT | NOT NULL |
| `notes` | TEXT | NOT NULL DEFAULT '' |
| `created_at` | TIMESTAMPTZ | NOT NULL DEFAULT NOW() |

Không có index nào ngoài PK. Bảng **chỉ được ghi** (`main.py:501`, `606`, `661`, `712`), không có route nào đọc.

### 2.7 `audit_logs` (`db.py:120-130`)

| Cột | Kiểu | Ràng buộc |
|---|---|---|
| `id` | SERIAL | PRIMARY KEY |
| `actor_email`, `actor_role`, `action`, `summary` | TEXT | NOT NULL |
| `entity_id` | TEXT | NOT NULL DEFAULT '' |
| `created_at` | TIMESTAMPTZ | NOT NULL DEFAULT NOW() |

Index `idx_audit_logs_created_at (created_at DESC)`. Không có cơ chế chống sửa/xoá (bảng thường, cùng quyền ghi với ứng dụng).

## 3. Danh mục API

Tất cả route khai báo trong `apps/api/app/main.py`. Xác thực bằng header `Authorization: Bearer <jwt>` hoặc tham số query `?token=` (áp dụng cho **mọi** route có bảo vệ, `main.py:113-118`). Lỗi kiểm tra dữ liệu Pydantic trả 422 theo định dạng mặc định của FastAPI. Mọi route có bảo vệ trả 401 khi thiếu/sai token và 403 khi thiếu quyền.

| # | Method | Path | Quyền tối thiểu | Request | Response thành công | Lỗi riêng | Dòng |
|---|---|---|---|---|---|---|---|
| 1 | GET | `/health` | Công khai | — | 200 `{status, version, database, timescaledb, hypertable_sales_daily, skus_count, sales_rows_count, purchase_orders_count}` | 500 nếu DB lỗi (không bắt ngoại lệ) | 200 |
| 2 | POST | `/v1/auth/login` | Công khai | `{email, password}` | 200 `{token, user{id,email,fullName,role}}` | 401 sai thông tin | 225 |
| 3 | GET | `/v1/auth/me` | VIEWER | — | 200 `{id,email,fullName,role}` (lấy từ claims, không đọc DB) | — | 254 |
| 4 | GET | `/v1/overview` | VIEWER | query `abc_xyz?` (ví dụ `AX`) | 200 `{summary, abc_xyz_matrix, skus[]}` | — | 269 |
| 5 | POST | `/v1/skus` | SUPPLY_ADMIN | `CreateSkuRequest` (`main.py:63-73`) | 201 `{sku}` (dòng DB thô) | 409 trùng mã | 284 |
| 6 | GET | `/v1/skus/export.csv` | VIEWER | — | 200 `text/csv` 15 cột | — | 321 |
| 7 | GET | `/v1/skus/{sku_id}/forecast` | VIEWER | query `horizon` 7–90, mặc định 30 | 200 `{sku, history[≤90], forecast{model, wape_pct, mae_units, points[{date,p10,p50,p90}]…}, inventory_projection[]}` | 404 không có SKU | 333 |
| 8 | POST | `/v1/po/optimize` | VIEWER | `{cash_budget_vnd ≥ 0}` | 200 `{cash_budget_vnd, allocated_spend_vnd, remaining_cash_vnd, budget_utilization_pct, total_gross_margin_protected_vnd, approved_orders[], deferred_skus[]}` | — | 381 |
| 9 | GET | `/v1/po` | VIEWER | — | 200 `{purchase_orders[{…, items[]}]}` (toàn bộ, không phân trang) | — | 388 |
| 10 | GET | `/v1/po/export.csv` | VIEWER | — | 200 `text/csv` 9 cột | — | 394 |
| 11 | POST | `/v1/po/commit` | PLANNER | `{cash_budget_vnd?, items?[{sku_id, ordered_qty>0}], notes}` | 201 `{created_count, purchase_orders[]}` | 404 SKU không tồn tại; 422 thiếu cả hai tham số hoặc không có SKU nào vừa ngân sách | 405 |
| 12 | POST | `/v1/po/{po_id}/approve` | SUPPLY_ADMIN | — | 200 `{po_id, po_code, status, approved_by}` | 404; 409 sai trạng thái | 531 |
| 13 | POST | `/v1/po/{po_id}/receive` | PLANNER | — | 200 `{po_id, po_code, status, received_units}` | 404; 409 sai trạng thái | 567 |
| 14 | POST | `/v1/po/{po_id}/cancel` | SUPPLY_ADMIN | — | 200 `{po_id, po_code, status}` | 404; 409 sai trạng thái | 629 |
| 15 | POST | `/v1/sales/ingest` | PLANNER | `{sku_id, sale_date, units_sold ≥ 0, deduct_on_hand}` | 201 `{status, sku_id, sale_date, units_sold}` | 404 SKU | 728 |
| 16 | POST | `/v1/sales/batch` | PLANNER | `{records[1..500]}` | 201 `{status, ingested_count}` | 404 SKU | 747 |
| 17 | POST | `/v1/simulate/shock` | VIEWER | `{lead_time_multiplier 0,5–3,0; demand_multiplier 0,5–3,0; cash_budget_vnd}` | 200 `{scenario, impact, affected_skus[]}` | — | 756 |
| 18 | GET | `/v1/audit-logs` | SUPPLY_ADMIN | — | 200 `{logs[≤100]}` (cứng 100 dòng mới nhất) | — | 768 |
| 19 | GET | `/v1/events/stream` | VIEWER | `?token=` | 200 `text/event-stream`: sự kiện `connected`, `stockpulse_event`, chú thích `: ping` mỗi 15 giây | — | 796 |

FastAPI tự sinh `/docs`, `/redoc`, `/openapi.json` và không bị tắt → công khai.

## 4. Các luồng kỹ thuật then chốt

### 4.1 Xác thực

```mermaid
sequenceDiagram
    participant B as Trình duyệt
    participant API as FastAPI
    participant DB as PostgreSQL
    B->>API: POST /v1/auth/login {email, password}
    API->>DB: SELECT ... FROM users WHERE LOWER(email) = ?
    DB-->>API: dòng user hoặc rỗng
    alt Sai email hoặc verify_password thất bại
        API-->>B: 401 Invalid email or password
    else Đúng
        API->>API: sign_jwt HS256, exp = now + 12h, payload chứa role
        API-->>B: 200 {token, user}
        B->>B: localStorage.setItem stockpulse_v2_session
    end
    B->>API: GET /v1/overview, Authorization Bearer token
    API->>API: verify_jwt: so chữ ký, kiểm exp, kiểm role hợp lệ
    API->>API: role_has_at_least(role, VIEWER)
    API-->>B: 200 hoặc 401 hoặc 403
```

Đặc điểm: role được tin hoàn toàn từ token trong 12 giờ, không đối chiếu lại DB (`main.py:120-128`); không có refresh token, không có đăng xuất phía server, không có `iat`/`jti`.

### 4.2 Giao dịch ghi quan trọng: nhận hàng PO

```mermaid
sequenceDiagram
    participant C1 as Request 1
    participant C2 as Request 2 đồng thời
    participant DB as PostgreSQL READ COMMITTED
    C1->>DB: BEGIN, SELECT * FROM purchase_orders WHERE id = 1 FOR UPDATE
    C2->>DB: BEGIN, SELECT * FROM purchase_orders WHERE id = 1 FOR UPDATE
    Note over C2,DB: Request 2 bị chặn chờ khoá dòng
    C1->>DB: status = APPROVED nên tiếp tục
    C1->>DB: SELECT id FROM skus WHERE id = ANY(...) ORDER BY id FOR UPDATE
    C1->>DB: UPDATE skus on_hand + qty, on_order - qty
    C1->>DB: INSERT inventory_movements PO_RECEIVED
    C1->>DB: UPDATE purchase_orders status = RECEIVED
    C1->>DB: INSERT audit_logs, COMMIT
    DB-->>C2: trả dòng PO phiên bản mới nhất, status = RECEIVED
    C2->>DB: ROLLBACK
    Note over C2: Trả 409 Conflict
    Note over C1: Sau COMMIT mới phát SSE PO_RECEIVED
```

Dẫn chứng: `main.py:570-626`. Ở mức READ COMMITTED, `SELECT … FOR UPDATE` bị chặn sẽ đọc lại phiên bản dòng đã commit, nên request thứ hai chắc chắn thấy `RECEIVED`. Thiết kế này đúng.

### 4.3 Commit PO

```mermaid
sequenceDiagram
    participant P as PLANNER
    participant API as FastAPI
    participant DB as PostgreSQL
    P->>API: POST /v1/po/commit {cash_budget_vnd}
    API->>DB: Kết nối A: SELECT skus, SELECT toàn bộ sales_daily
    API->>API: compute_abc_xyz_inventory_metrics rồi optimize_purchase_orders
    Note over API,DB: Kết nối A đã đóng. Chưa có khoá nào.
    API->>DB: Kết nối B: SELECT * FROM skus WHERE id = ANY(...) ORDER BY id FOR UPDATE
    loop Mỗi nhà cung cấp theo thứ tự tên
        API->>DB: SELECT nextval po_code_seq
        API->>DB: INSERT purchase_orders SUBMITTED
        loop Mỗi dòng
            API->>DB: INSERT purchase_order_items
            API->>DB: UPDATE skus on_order + qty
            API->>DB: INSERT inventory_movements PO_COMMITTED
        end
        API->>DB: INSERT audit_logs PO_COMMITTED
    end
    API->>DB: COMMIT
    API->>API: broadcaster.publish PO_COMMITTED
    API-->>P: 201 {created_count, purchase_orders}
```

Kẽ hở nằm ở chỗ kế hoạch được tính trên một kết nối khác, trước khi lấy khoá (`main.py:413-417` so với `433-437`). Xem mục 5.

### 4.4 Realtime SSE

```mermaid
sequenceDiagram
    participant B as Trình duyệt
    participant EP as events_stream (coroutine)
    participant BR as EventBroadcaster
    participant H as Handler đồng bộ trong threadpool
    B->>EP: GET /v1/events/stream?token=...
    EP->>BR: subscribe: lưu cặp (event loop, asyncio.Queue tối đa 64)
    EP-->>B: event connected
    H->>BR: publish(PO_APPROVED, ...) sau khi transaction commit
    BR->>EP: loop.call_soon_threadsafe(queue.put_nowait)
    EP-->>B: event stockpulse_event, data JSON
    B->>B: đợi 120 ms rồi gọi refreshAll
    loop Mỗi 15 giây không có sự kiện
        EP-->>B: chú thích ping
    end
    B--xEP: đóng kết nối
    EP->>BR: unsubscribe
```

Dẫn chứng: `apps/api/app/events.py:18-52`, `main.py:796-826`, `apps/web/src/App.tsx:144-170`. Việc dùng `call_soon_threadsafe` để đẩy từ thread đồng bộ sang event loop là đúng cách. Giới hạn: không có `id:`/`Last-Event-ID` nên mất sự kiện khi rớt mạng; hàng đợi đầy thì bỏ rơi im lặng (`events.py:47-48`); chỉ hoạt động khi API chạy một tiến trình.

### 4.5 Job nền, hàng đợi, tích hợp ngoài

Không có. Mọi phép tính (ABC-XYZ, dự báo, tối ưu) chạy đồng bộ trong vòng đời request. Seed dữ liệu chạy trong `lifespan` khi khởi động (`main.py:32-36`).

## 5. Tính nhất quán và tương tranh

### 5.1 Ranh giới transaction

`get_conn()` (`db.py:28-38`) mở **một kết nối mới cho mỗi lần gọi**, commit khi khối `with` kết thúc bình thường, rollback khi có ngoại lệ (kể cả `HTTPException`). Mức cô lập là mặc định của PostgreSQL (READ COMMITTED); mã không đặt mức nào khác. Không có connection pool.

| Thao tác | Số transaction | Khoá | Đánh giá |
|---|---|---|---|
| approve | 1 | PO `FOR UPDATE` | Đúng |
| receive | 1 | PO `FOR UPDATE` → SKU theo `id` tăng dần `FOR UPDATE` | Đúng; chống nhận trùng |
| cancel | 1 | PO → SKU tăng dần | Đúng |
| commit với `items` | 1 | SKU tăng dần | Đúng về khoá; thiếu kiểm tra nghiệp vụ |
| commit với `cash_budget_vnd` | 2 (đọc + ghi) | Chỉ transaction ghi có khoá | **Kẽ hở TOCTOU** |
| sales ingest/batch | 1 | SKU tăng dần → upsert theo `(sku_id, sale_date)` | Đúng về khoá; khoá SKU cả khi không trừ tồn |
| create SKU | 1 | Không khoá; kiểm tra tồn tại rồi INSERT | Đua → `UniqueViolation` không được bắt → 500 |
| đọc analytics | 1, hai câu SELECT | Không | Hai câu lệnh ở READ COMMITTED có thể thấy hai snapshot khác nhau |

### 5.2 Thứ tự khoá và deadlock

Thứ tự toàn cục quan sát được: dòng PO → các dòng SKU theo `id` tăng dần → các dòng `sales_daily` theo `(sku_id, sale_date)`. Mọi đường ghi đều tuân theo thứ tự này (`main.py:435`, `536`, `572`, `589`, `634`, `651`, `684-688`), nên không tồn tại chu trình chờ giữa các thao tác hiện có. Tuyên bố "zero deadlocks" hợp lý về mặt thiết kế; bài test tương ứng (`tests/test_stress.py`) tồn tại nhưng tôi không chạy được (xem báo cáo 03).

### 5.3 Các kẽ hở

1. **Commit theo ngân sách không nguyên tử** (`main.py:413-437`). Hai request commit đồng thời cùng ngân sách đều đọc trạng thái "chưa đặt", cùng tính ra một kế hoạch và cùng ghi → on-order gấp đôi, hai bộ PO. Khoá `FOR UPDATE` chỉ tuần tự hoá việc ghi, không ngăn được kế hoạch cũ. Không có idempotency key nên double-submit ở tầng mạng cũng gây hậu quả tương tự. Bài stress "10-way PO commit storm" chỉ kiểm đường `items` (`tests/test_stress.py:100-107`), không chạm đường này.
2. **Ngân sách không được kiểm lại dưới khoá**. Tổng chi phí thực (tính từ `unit_cost_vnd` đọc dưới khoá, `main.py:453-454`) không được so lại với `cash_budget_vnd`.
3. **Trừ tồn không idempotent** (`main.py:705-716`). Upsert doanh số là idempotent nhưng `deduct_on_hand` trừ mỗi lần gọi. Gửi lại cùng một lô (retry mạng) → tồn bị trừ hai lần.
4. **Clamp ngầm che lỗi bất biến**. `GREATEST(0, on_order_qty − qty)` (`main.py:599`, `656`) và `GREATEST(0, on_hand_qty − units)` (`main.py:707`) khiến sai lệch không bao giờ nổi lên thành lỗi; đồng thời sổ `inventory_movements` vẫn ghi đủ số âm (`main.py:715`) nên sổ và tồn tách rời nhau.
5. **Sự kiện SSE phát sau commit, ngoài transaction** (`main.py:527`, `563`, `625`): nếu tiến trình chết giữa hai bước thì mất sự kiện — chấp nhận được vì SSE chỉ là tín hiệu làm mới.
6. **Sequence không theo năm**. Mã PO ghép năm hiện tại với sequence toàn cục; sang năm mới số không quay về 1; rollback tạo lỗ số. Hai PO seed dùng mã cứng `PO-2026-0001/0002` nằm ngoài sequence (`db.py:420`, `440`).

## 6. Bảo mật

| Hạng mục | Hiện trạng | Dẫn chứng | Đánh giá |
|---|---|---|---|
| Băm mật khẩu | PBKDF2-HMAC-SHA256, salt 16 byte, **10.000 vòng**, so sánh hằng thời gian | `auth.py:12`, `36-59` | Đúng cấu trúc; số vòng thấp (đo trên máy phân tích: 7,7 ms mỗi lần băm) |
| JWT | HS256 tự cài đặt, kiểm chữ ký bằng `hmac.compare_digest`, kiểm `exp`, kiểm role thuộc tập hợp lệ | `auth.py:71-134` | Không đọc trường `alg` nên không dính lỗi "alg none". Thiếu `iat`, `jti`, thu hồi. Token chứa ký tự không phải ASCII ở hai phần đầu gây `UnicodeEncodeError` ngoài khối `try` (`auth.py:110-113`) → 500 |
| Secret | Mặc định cứng trong mã, trong compose và trong `.env.example`; hai chuỗi mặc định còn khác nhau | `main.py:26`; `docker-compose.yml:31`; `.env.example:8` | Triển khai quên đặt biến → ai đọc repo cũng ký được token `SUPPLY_ADMIN` |
| Tài khoản mặc định | Ba tài khoản với mật khẩu công khai được seed khi `AUTO_SEED` (mặc định `true`); mật khẩu nằm trong bundle frontend, form đăng nhập điền sẵn tài khoản admin | `db.py:24-25`, `330-341`; `apps/web/src/components/AuthGate.tsx:9-38` | Phù hợp demo, không phù hợp bất kỳ môi trường nào mở ra mạng |
| Token trên URL | `?token=` được chấp nhận ở mọi route; SSE bắt buộc dùng cách này | `main.py:117-118`; `apps/web/src/lib/api.ts:207-209` | Token lọt vào access log, lịch sử trình duyệt, proxy |
| Lưu token phía client | `localStorage` | `api.ts:182-200` | Lộ khi có XSS; React tự escape nên bề mặt XSS hiện thấp |
| CORS | `allow_origins=["*"]` cùng `allow_credentials=True` | `main.py:45-51` | Quá rộng. Tác hại thực tế hạn chế vì xác thực bằng header chứ không bằng cookie |
| Rate limit / khoá tài khoản | Không có | — | Dò mật khẩu không bị cản; phản hồi nhanh hơn khi email không tồn tại (không băm giả) |
| Kiểm tra đầu vào | Pydantic cho kiểu và cận dưới; **thiếu cận trên** cho mọi số nguyên; `sale_date` không giới hạn; `notes` không giới hạn độ dài | `main.py:58-105` | Giá trị vượt INT/BIGINT gây lỗi DB → 500; ngày tương lai làm lệch phân tích |
| SQL injection | Mọi truy vấn dùng tham số `%s` | toàn bộ `main.py` | Không thấy điểm nối chuỗi SQL với dữ liệu người dùng |
| CSV injection | Có vô hiệu hoá ký tự đầu `= + @ TAB CR -` | `csv_export.py:6-21` | Tốt. Chuỗi bắt đầu bằng khoảng trắng rồi `=` không được xử lý |
| Bề mặt công khai | `/health` (lộ số lượng bản ghi), `/docs`, `/openapi.json` | `main.py:200-222` | Chấp nhận được cho demo |
| Quản lý người dùng | Không có endpoint tạo/sửa/khoá user, đổi mật khẩu | — | Với `AUTO_SEED=false` trên DB trống thì không ai đăng nhập được |
| Container | Image API chạy bằng root, chứa cả thư mục `tests` và pytest; image DB dùng tag trôi `latest-pg16` | `apps/api/Dockerfile:1-18`; `docker-compose.yml:3` | |
| Audit | Ghi mọi thao tác ghi; không ghi đăng nhập, đăng nhập thất bại, xuất dữ liệu; bảng không chống sửa | `main.py:131-138` | |

## 7. Kiến trúc frontend

- **Cấu trúc**: không router. `App.tsx` giữ toàn bộ state và render có điều kiện theo `activeTab` (`App.tsx:80-82`, `528`, `754`, `872`, `978`). Chỉ có hai component con: `AuthGate` và `ForecastChart`.
- **State**: 22 `useState` trong một component, không thư viện quản lý state/cache. Chống kết quả cũ bằng bộ đếm `refreshSeqRef` (`App.tsx:88`, `96`, `103`) — cách làm đúng.
- **Gọi API**: `apiFetch` (`api.ts:211-237`) gắn Bearer từ `localStorage`, đổi lỗi thành `Error(detail)`. `refreshAll` (`App.tsx:94-127`) gọi song song `/v1/overview`, `/v1/po`, `/v1/po/optimize`, rồi `/v1/audit-logs` nếu là admin. Hai trong số đó (`/v1/overview`, `/v1/po/optimize`) khiến server nạp lại **toàn bộ** doanh số.
- **Vấn đề phụ thuộc effect**: `refreshAll` phụ thuộc `[session, cellFilter, budgetM]`; effect mở `EventSource` lại phụ thuộc `refreshAll` (`App.tsx:144-170`). Hệ quả: mỗi lần kéo thanh ngân sách (bước 50) hoặc bấm một ô ma trận, kết nối SSE bị đóng và mở lại, đồng thời bắn 3–4 request.
- **Làm mới kép**: sau mỗi thao tác ghi, handler gọi `refreshAll()` trực tiếp, rồi sự kiện SSE của chính thao tác đó lại kích hoạt `refreshAll()` lần nữa sau 120 ms.
- **Xử lý lỗi**: một banner dùng chung (`App.tsx:87`, `469-480`). Khi gặp 401, `apiFetch` xoá `localStorage` (`api.ts:225`) nhưng state `session` trong React không đổi → giao diện vẫn ở màn hình chính với banner lỗi cho tới khi tải lại trang. Không có error boundary.
- **Phân quyền giao diện**: ẩn nút theo role (`App.tsx:91-92`, `701`, `785`, `920`, `932`, `944`, `1098`); server vẫn là nơi cưỡng chế.
- **Biểu đồ**: `ForecastChart` khởi tạo và huỷ hai instance ECharts mỗi lần `data` đổi (`ForecastChart.tsx:13-152`); `import * as echarts` kéo toàn bộ thư viện → bundle 1,31 MB (427 kB gzip) theo kết quả build thật.
- **Chuỗi cứng sai ngữ cảnh**: tiêu đề "30-Day Forecast", "Forecast p50 (30d)", "14d Backtest" không đổi theo `horizon` và `backtest_days` (`ForecastChart.tsx:63`, `88`, `159`, `162`, `171`); nhãn Y là "Seasonal" (`App.tsx:572`) trong khi Y nghĩa là biến động trung bình; dấu `+` cứng trước các giá trị delta (`App.tsx:1045`, `1051`, `1060`, `1085-1086`).
- **Múi giờ**: `todayISO()` lấy ngày theo UTC (`App.tsx:52-54`); server dùng `date.today()` theo giờ tiến trình (`db.py:348`, `analytics.py:29`). Ở Việt Nam từ 00:00 đến 07:00, doanh số nhập từ UI sẽ rơi vào ngày hôm trước.

## 8. Triển khai và vận hành

### 8.1 docker-compose (`docker-compose.yml`)

| Service | Image / build | Cổng host | Health check | Phụ thuộc |
|---|---|---|---|---|
| `timescaledb` | `timescale/timescaledb:latest-pg16` | `${POSTGRES_PORT:-5441}` → 5432 | `pg_isready` mỗi 5 giây, 10 lần | — |
| `api` | build `apps/api` | `${API_PORT:-8086}` → 8086 | `urllib.request.urlopen('/health')` mỗi 10 giây | `timescaledb` healthy |
| `web` | build `apps/web`, arg `VITE_API_URL` | `${WEB_PORT:-5178}` → 80 | không có | `api` healthy |

Volume `stockpulse_pgdata`. Lưu ý `make down` chạy `docker compose down -v` (`Makefile:8-9`) → **xoá luôn volume dữ liệu**.

### 8.2 Khởi động

`lifespan` gọi `init_db()` (thử kết nối tối đa 20 lần, mỗi lần cách 1 giây, tạo extension, chạy toàn bộ DDL) rồi `seed_demo_data()` (`main.py:32-36`; `db.py:134-149`, `324-460`). Seed người dùng khi bảng `users` trống; seed SKU/doanh số/PO khi bảng `skus` trống. Dữ liệu seed kết thúc ở ngày khởi động đầu tiên; sau đó nếu không nhập doanh số thì dữ liệu "đóng băng" trong khi ngày hết hàng dự kiến vẫn tính từ hôm nay.

### 8.3 Logging và quan sát

Không có cấu hình logging, không có request ID, không có metrics, không có tracing. Chỉ có access log mặc định của uvicorn (trong đó sẽ có token SSE trên URL). `/health` là tín hiệu vận hành duy nhất.

### 8.4 CI

Một workflow, hai job tuần tự (`.github/workflows/ci.yml`); chi tiết từng bước ở báo cáo 03. Điểm quan trọng nhất: các bước "Layer 3" và "Layer 4" chạy `pytest` nhưng toàn bộ test trong hai file đó tự `skip` vì biến `STOCKPULSE_TEST_DB` không được đặt ở bất kỳ đâu.

## 9. Các quyết định kiến trúc và đánh đổi

| Quyết định | Nguồn | Lợi ích thực tế | Chi phí / rủi ro | Đánh giá |
|---|---|---|---|---|
| Lưu doanh số ngày trong hypertable TimescaleDB | ADR-001 mục 1 | Sẵn đường nâng cấp lên continuous aggregate, compression | Hiện chỉ gọi `create_hypertable`; không truy vấn nào lọc theo thời gian; 2.160 dòng bị chia thành nhiều chunk; thêm phụ thuộc image riêng | Chưa mang lại giá trị; đúng hướng nếu dữ liệu lớn lên và truy vấn được viết lại |
| Tổng hợp bằng Polars + DuckDB trong bộ nhớ | ADR-001 mục 2 | Cú pháp SQL phân tích gọn | Dữ liệu vẫn phải đi qua psycopg thành list dict (`main.py:141-147`), rồi sao sang Polars, rồi kết quả lại được lặp bằng Python (`analytics.py:92`). Ba gói nặng (polars, pyarrow, duckdb) để làm một `GROUP BY` mà PostgreSQL tự làm được. Tải toàn bộ lịch sử mỗi request | Phô diễn công nghệ nhiều hơn là cần thiết; "zero-copy" chỉ đúng ở bước DuckDB đọc Polars |
| Dự báo tự viết bằng Python thuần | ADR-001 mục 3 | Không phụ thuộc statsmodels/SciPy, dễ đọc, dễ test | Tham số cố định, không ước lượng; khoảng dự báo heuristic; phải tự chịu trách nhiệm tính đúng | Hợp lý cho portfolio nếu được kiểm chứng số học chặt hơn |
| Vòng đời PO bằng khoá dòng `FOR UPDATE` theo thứ tự cố định | ADR-002 mục 1 | Đơn giản, đúng, không cần Redis hay advisory lock | Không có cột version nên không phát hiện được cập nhật chồng từ UI cũ | Lựa chọn tốt nhất trong dự án |
| Xác thực tự viết (PBKDF2 + JWT) | ADR-002 mục 2 | Không thêm phụ thuộc | Tự chịu rủi ro bảo mật; đã có một lỗi 500 và số vòng băm thấp | Chấp nhận được để học; nên thay bằng thư viện đã kiểm chứng khi đi xa hơn |
| Handler đồng bộ + mỗi request một kết nối | Ngầm định | Mã thẳng, transaction rõ ràng | Chi phí bắt tay kết nối mỗi request; threadpool mặc định giới hạn độ song song | Cần pool trước khi tải tăng |
| SSE qua broadcaster trong bộ nhớ | ADR-002 mục 3 | Không cần broker | Không mở rộng ngang; mất sự kiện khi rớt kết nối | Đủ cho một tiến trình; ghi rõ giới hạn |
| DDL chạy lúc khởi động, không migration | Ngầm định | Khởi động một lệnh | Không thể thay đổi schema của DB đã có dữ liệu (`CREATE TABLE IF NOT EXISTS` bỏ qua bảng cũ) | Phải thay trước lần đổi schema đầu tiên |
| Một component React chứa tất cả | Ngầm định | Nhanh khi dựng demo | 1.129 dòng, effect phụ thuộc chéo gây lỗi SSE | Cần tách |
