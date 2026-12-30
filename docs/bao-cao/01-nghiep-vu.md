# 01 — Báo cáo nghiệp vụ StockPulse

> Phân tích tại commit `39a4d0e`, ngày 2026-12-26. Mọi dẫn chứng là đường dẫn tương đối từ gốc dự án kèm số dòng.
> Các con số "seed" trong báo cáo được tái tạo bằng đúng thuật toán sinh dữ liệu ở `apps/api/app/db.py:347-405` với `today = 2026-12-26`; dữ liệu seed phụ thuộc ngày khởi động lần đầu (thứ trong tuần) nên con số trên máy khác ngày có thể lệch nhẹ.

## 1. Bối cảnh và bài toán

StockPulse nhắm tới một doanh nghiệp bán lẻ/phân phối hàng điện tử – phụ kiện quy mô nhỏ (dữ liệu mẫu: 12 SKU, 6 nhà cung cấp, đơn vị tiền VND, `apps/api/app/db.py:152-321`). Bài toán nghiệp vụ gồm bốn câu hỏi mà bộ phận cung ứng phải trả lời hằng ngày:

1. **SKU nào quan trọng và khó đoán đến mức nào?** → phân loại ABC (theo doanh thu) × XYZ (theo độ biến động nhu cầu).
2. **Khi nào phải đặt hàng và đặt bao nhiêu?** → safety stock, reorder point (ROP), số ngày tồn (days of supply), lượng đề xuất theo MOQ.
3. **Ngân sách có hạn thì ưu tiên mua gì?** → bộ phân bổ PO theo trần tiền mặt.
4. **Nếu nhà cung cấp giao chậm hoặc nhu cầu tăng vọt thì sao?** → bộ tính "what-if" nhân hệ số lead time / nhu cầu.

Ngoài phần phân tích, phiên bản v2 bổ sung phần **thực thi**: lưu PO, duyệt, nhận hàng, huỷ; nhập doanh số ngày; nhật ký kiểm toán; phân quyền 3 cấp.

**Người dùng mục tiêu** (theo tên tài khoản seed, `apps/api/app/db.py:333-335`): Giám đốc cung ứng/CFO (duyệt chi), nhân viên hoạch định nhu cầu (lập PO, nhận hàng, nhập doanh số), lãnh đạo/kiểm toán (chỉ xem).

**Phạm vi thực tế hiện nay**: một kho duy nhất, một tổ chức duy nhất (không multi-tenant), không có thực thể nhà cung cấp (chỉ là chuỗi `supplier_name`), không có ngày giao dự kiến, không nhận hàng từng phần, không có chứng từ xuất/điều chỉnh kho ngoài "trừ tồn khi nhập doanh số".

## 2. Vai trò và ma trận quyền

Ba vai trò có thứ bậc `VIEWER (0) < PLANNER (1) < SUPPLY_ADMIN (2)` (`apps/api/app/engine/auth.py:14-33`). Mọi endpoint gọi `_require_auth(request, min_role)` (`apps/api/app/main.py:112-128`); thiếu/sai token → 401, thiếu quyền → 403. Không có endpoint quản lý người dùng: ba tài khoản chỉ được tạo bởi seed (`apps/api/app/db.py:330-341`).

| Hành động | Endpoint | Công khai | VIEWER | PLANNER | SUPPLY_ADMIN | Dẫn chứng |
|---|---|:-:|:-:|:-:|:-:|---|
| Kiểm tra sức khoẻ | `GET /health` | ✔ | ✔ | ✔ | ✔ | `main.py:200` |
| Đăng nhập | `POST /v1/auth/login` | ✔ | ✔ | ✔ | ✔ | `main.py:225` |
| Xem thông tin bản thân | `GET /v1/auth/me` | | ✔ | ✔ | ✔ | `main.py:254-256` |
| Xem tổng quan ABC-XYZ | `GET /v1/overview` | | ✔ | ✔ | ✔ | `main.py:269-271` |
| Xem dự báo SKU | `GET /v1/skus/{id}/forecast` | | ✔ | ✔ | ✔ | `main.py:333-339` |
| Chạy tối ưu PO (không lưu) | `POST /v1/po/optimize` | | ✔ | ✔ | ✔ | `main.py:381-383` |
| Chạy mô phỏng sốc | `POST /v1/simulate/shock` | | ✔ | ✔ | ✔ | `main.py:756-758` |
| Xem danh sách PO | `GET /v1/po` | | ✔ | ✔ | ✔ | `main.py:388-390` |
| Xuất CSV SKU / PO | `GET /v1/skus/export.csv`, `GET /v1/po/export.csv` | | ✔ | ✔ | ✔ | `main.py:321-323`, `394-396` |
| Nhận luồng sự kiện SSE | `GET /v1/events/stream` | | ✔ | ✔ | ✔ | `main.py:796-798` |
| Nhập doanh số ngày (đơn/lô) | `POST /v1/sales/ingest`, `/v1/sales/batch` | | ✘ | ✔ | ✔ | `main.py:728-730`, `747-749` |
| Tạo (commit) PO | `POST /v1/po/commit` | | ✘ | ✔ | ✔ | `main.py:405-407` |
| Nhận hàng PO | `POST /v1/po/{id}/receive` | | ✘ | ✔ | ✔ | `main.py:567-569` |
| Duyệt PO | `POST /v1/po/{id}/approve` | | ✘ | ✘ | ✔ | `main.py:531-533` |
| Huỷ PO | `POST /v1/po/{id}/cancel` | | ✘ | ✘ | ✔ | `main.py:629-631` |
| Tạo SKU | `POST /v1/skus` | | ✘ | ✘ | ✔ | `main.py:284-286` |
| Xem nhật ký kiểm toán | `GET /v1/audit-logs` | | ✘ | ✘ | ✔ | `main.py:768-770` |

Nhận xét về phân tách nhiệm vụ (segregation of duties), theo đúng mã:

- `SUPPLY_ADMIN` có thể tự commit, tự duyệt và tự nhận hàng cùng một PO; mã không so sánh `created_by` với người duyệt (`main.py:546-553`). Không có nguyên tắc "bốn mắt".
- `PLANNER` vừa tạo PO vừa nhận hàng PO đó (`main.py:407`, `569`); không có vai trò thủ kho riêng.
- `PLANNER` không huỷ được PO do chính mình tạo, kể cả khi còn `SUBMITTED` (`main.py:631`).
- Tạo SKU có API nhưng **không có giao diện** (không có hàm tương ứng trong `apps/web/src/lib/api.ts`).

## 3. Mô hình miền

### 3.1 Sơ đồ thực thể – quan hệ

```mermaid
erDiagram
    SKUS ||--o{ SALES_DAILY : "bán theo ngày"
    SKUS ||--o{ PURCHASE_ORDER_ITEMS : "được đặt mua"
    PURCHASE_ORDERS ||--|{ PURCHASE_ORDER_ITEMS : "gồm các dòng"
    SKUS ||--o{ INVENTORY_MOVEMENTS : "có biến động"
    PURCHASE_ORDERS |o--o{ INVENTORY_MOVEMENTS : "phát sinh"
    USERS ||..o{ AUDIT_LOGS : "ghi nhận theo email, không có FK"
    USERS ||..o{ PURCHASE_ORDERS : "created_by, approved_by là text"

    USERS {
        int id PK
        text email UK
        text full_name
        text role
        text password_hash
    }
    SKUS {
        int id PK
        text sku_code UK
        text name
        text category
        text supplier_name
        bigint unit_cost_vnd
        bigint unit_price_vnd
        int on_hand_qty
        int on_order_qty
        int moq
        real lead_time_days
        real lead_time_std_days
    }
    SALES_DAILY {
        date sale_date PK
        int sku_id FK
        int units_sold
    }
    PURCHASE_ORDERS {
        int id PK
        text po_code UK
        text supplier_name
        text status
        int total_units
        bigint total_cost_vnd
        text created_by
        text approved_by
        timestamptz approved_at
        timestamptz received_at
        timestamptz cancelled_at
    }
    PURCHASE_ORDER_ITEMS {
        int id PK
        int po_id FK
        int sku_id FK
        text sku_code
        text sku_name
        int ordered_qty
        bigint unit_cost_vnd
        bigint subtotal_vnd
    }
    INVENTORY_MOVEMENTS {
        int id PK
        int sku_id FK
        int po_id FK
        text movement_type
        int delta_on_hand
        int delta_on_order
        text actor_email
    }
    AUDIT_LOGS {
        int id PK
        text actor_email
        text actor_role
        text action
        text entity_id
        text summary
    }
```

Ghi chú: khoá chính của `SALES_DAILY` là cặp `(sale_date, sku_id)` (`db.py:73`). `PURCHASE_ORDER_ITEMS` chụp lại (snapshot) `sku_code`, `sku_name`, `unit_cost_vnd` tại thời điểm commit (`main.py:450-454`).

### 3.2 Thuật ngữ

| Thuật ngữ | Nghĩa trong dự án | Nơi định nghĩa |
|---|---|---|
| SKU | Mã hàng tồn kho, gắn cứng với một nhà cung cấp (chuỗi), một giá vốn, một giá bán, một MOQ, một lead time | `db.py:53-67` |
| On-hand | Tồn thực tế trong kho | `skus.on_hand_qty` |
| On-order | Lượng đã đặt mà chưa nhận (PO `SUBMITTED` + `APPROVED`) | `skus.on_order_qty` |
| Net position | `on_hand + on_order` | `analytics.py:130` |
| Nhu cầu hiệu dụng (effective daily demand) | Trộn trung bình toàn lịch sử và trung bình 30 ngày gần nhất | `analytics.py:117` |
| CV | Hệ số biến thiên = độ lệch chuẩn nhu cầu ngày / trung bình nhu cầu ngày | `analytics.py:78-82` |
| Safety stock (SS) | Tồn an toàn chống biến động nhu cầu và lead time | `analytics.py:123-125` |
| ROP | Điểm đặt hàng lại | `analytics.py:126` |
| Days of supply (DoS) | Số ngày tồn on-hand còn đủ bán | `analytics.py:132` |
| MOQ | Lượng đặt tối thiểu; mã coi MOQ đồng thời là bội số lô | `analytics.py:142-145` |
| Dead stock trap | SKU tồn nhiều, bán rất chậm | `analytics.py:152` |
| WAPE | Sai số tuyệt đối có trọng số: `Σ|thực − dự báo| / Σ thực` | `forecast.py:109-112` |
| Gross margin protected | `lượng đặt × (giá bán − giá vốn)` | `analytics.py:270` |
| Cash shock | Chênh lệch tổng chi phí PO đề xuất giữa kịch bản sốc và hiện trạng | `simulator.py:122` |

## 4. Quy trình nghiệp vụ

### 4.1 Vòng lặp hoạch định hằng ngày

```mermaid
flowchart TD
    A["PLANNER nhập doanh số ngày<br/>POST /v1/sales/ingest hoặc /batch"] --> B["Hệ thống ghi đè sales_daily<br/>và tuỳ chọn trừ on_hand"]
    B --> C["Tính lại ABC-XYZ, SS, ROP, DoS<br/>cho toàn bộ SKU (mỗi lần gọi API)"]
    C --> D{"SKU có net_position ≤ ROP<br/>hoặc DoS ≤ lead + 10?"}
    D -- "Không" --> E["suggested_order_qty = 0"]
    D -- "Có" --> F["Đề xuất lượng đặt theo bội MOQ"]
    F --> G["PLANNER đặt trần ngân sách<br/>POST /v1/po/optimize"]
    G --> H["Phân bổ tham lam theo điểm ưu tiên"]
    H --> I["PLANNER commit<br/>POST /v1/po/commit"]
    I --> J["Mỗi nhà cung cấp một PO SUBMITTED<br/>on_order tăng"]
    J --> K["SUPPLY_ADMIN duyệt"]
    K --> L["PLANNER nhận hàng<br/>on_order giảm, on_hand tăng"]
    L --> C
```

### 4.2 Vòng đời PO

```mermaid
stateDiagram-v2
    [*] --> SUBMITTED: commit (PLANNER trở lên)
    SUBMITTED --> APPROVED: approve (SUPPLY_ADMIN)
    SUBMITTED --> CANCELLED: cancel (SUPPLY_ADMIN)
    APPROVED --> RECEIVED: receive toàn bộ (PLANNER trở lên)
    APPROVED --> CANCELLED: cancel (SUPPLY_ADMIN)
    RECEIVED --> [*]
    CANCELLED --> [*]
```

Từng bước theo mã:

1. **Commit** (`main.py:405-528`): nhận hoặc danh sách `items` tường minh, hoặc `cash_budget_vnd` (khi đó server tự chạy lại bộ tối ưu, `main.py:413-417`). Gộp trùng `sku_id`, khoá các dòng `skus` theo `id` tăng dần, gom dòng theo `supplier_name`, mỗi nhà cung cấp sinh một PO mã `PO-<năm UTC>-<seq 4 chữ số>`, ghi `purchase_order_items`, cộng `on_order_qty`, ghi `inventory_movements` loại `PO_COMMITTED` và một dòng `audit_logs` cho mỗi PO. Tất cả trong một transaction.
2. **Approve** (`main.py:531-564`): khoá dòng PO, yêu cầu `status = SUBMITTED`, ghi `approved_by`, `approved_at`. Không kiểm tra ngân sách, không ghi lý do.
3. **Receive** (`main.py:567-626`): khoá dòng PO, yêu cầu `status = APPROVED`, khoá các SKU liên quan, với mỗi dòng: `on_hand += ordered_qty`, `on_order = max(0, on_order − ordered_qty)`, ghi movement `PO_RECEIVED`. Luôn nhận **đủ toàn bộ** lượng đặt.
4. **Cancel** (`main.py:629-675`): cho phép từ `SUBMITTED` hoặc `APPROVED`; trả `on_order`, ghi movement `PO_CANCELLED`.

Không có trạng thái `DRAFT`, `REJECTED`, `PARTIALLY_RECEIVED`, `CLOSED`; không có ngày giao dự kiến; không sửa được PO sau khi commit.

### 4.3 Nhập doanh số

```mermaid
sequenceDiagram
    actor P as PLANNER
    participant API as FastAPI
    participant DB as TimescaleDB
    P->>API: POST /v1/sales/batch (tối đa 500 bản ghi)
    API->>DB: SELECT id FROM skus WHERE id = ANY(...) ORDER BY id FOR UPDATE
    alt Thiếu SKU
        API-->>P: 404 SKU ID(s) not found
    else Đủ SKU
        loop Từng bản ghi theo thứ tự (sku_id, sale_date)
            API->>DB: INSERT sales_daily ON CONFLICT DO UPDATE units_sold
            opt deduct_on_hand và units_sold > 0
                API->>DB: UPDATE skus on_hand = GREATEST(0, on_hand - units)
                API->>DB: INSERT inventory_movements SALE_DEDUCTION
            end
        end
        API->>DB: INSERT audit_logs SALES_INGESTED
        API-->>P: 201 ingested_count
    end
```

Điểm cần lưu ý về ngữ nghĩa: bản ghi doanh số là **"tổng bán của ngày"** (ghi đè), nhưng việc trừ tồn lại là **"cộng dồn mỗi lần gửi"**. Hai ngữ nghĩa này mâu thuẫn (xem BUG-04 ở báo cáo 04).

### 4.4 Mô phỏng sốc cung ứng

Người dùng chọn hệ số lead time và hệ số nhu cầu (UI: 1,0–2,5, `apps/web/src/App.tsx:1000-1001`, `1016-1017`; API: 0,5–3,0, `main.py:103-104`). Hệ thống tính lại SS/ROP/DoS/lượng đề xuất cho từng SKU với tham số đã nhân hệ số rồi so với hiện trạng (`simulator.py:31-98`). Đây là **phép tính độ nhạy tĩnh**, không phải mô phỏng theo thời gian: không có bước thời gian, không có yếu tố ngẫu nhiên, không tính tới PO đang trên đường bị trễ.

## 5. Danh mục quy tắc nghiệp vụ và bất biến

Cột "Test" ghi test nào thực sự chạm tới quy tắc; "lỏng" nghĩa là test chỉ kiểm dấu/khoảng, không kiểm giá trị.

| Mã | Quy tắc | Công thức / ngưỡng | Hiện thực | Test |
|---|---|---|---|---|
| BR-01 | Phân loại ABC theo doanh thu tích luỹ, SKU xếp giảm dần theo doanh thu | Tỷ trọng tích luỹ **của các SKU đứng trước** `< 0,80` → A; `< 0,95` → B; còn lại C. Doanh thu = `Σ units × unit_price_vnd` hiện hành trên toàn bộ lịch sử | `analytics.py:52`, `69`, `74-77`, `92-101` | `test_engine.py:101` (lỏng: chỉ 1 SKU) |
| BR-02 | Phân loại XYZ theo CV nhu cầu **ngày** | `CV < 0,25` → X; `< 0,55` → Y; còn lại Z. Không có bán → CV = 9,99 → Z. Độ lệch chuẩn là `STDDEV_POP` | `analytics.py:49`, `78-82`, `103-109` | `test_engine.py:102` (lỏng) |
| BR-03 | Nhu cầu hiệu dụng mỗi ngày | `D = 0,45·avg + 0,55·(units_30d / 30)`; nếu `units_30d = 0` thì `D = avg` | `analytics.py:114-117` | Không có |
| BR-04 | Hệ số z theo lớp ABC | A: 2,05 (98%); B: 1,65 (95%); C: 1,28 (90%) | `analytics.py:10-14` | Không trực tiếp |
| BR-05 | Safety stock | `SS = ⌈ z · √(L·σ_D² + D²·σ_L²) ⌉` | `analytics.py:122-125` | `test_engine.py:104` (lỏng: `> 0`) |
| BR-06 | Reorder point | `ROP = ⌈ D·L + SS ⌉` | `analytics.py:126` | `test_engine.py:105` (lỏng: `> 100`) |
| BR-07 | Days of supply và ngày hết hàng | `DoS = on_hand / D` (làm tròn 1 chữ số); `D ≤ 0,01` → 999. Ngày hết hàng = hôm nay + ⌊DoS⌋ nếu `DoS < 180` | `analytics.py:132-137` | Không có |
| BR-08 | Mức tồn mục tiêu | `target = ⌈ D·(L + 30) + SS ⌉`; `raw_need = max(0, target − (on_hand + on_order))` | `analytics.py:139-141` | Không có |
| BR-09 | Điều kiện và lượng đề xuất đặt | Nếu `net_position ≤ ROP` **hoặc** `DoS ≤ L + 10`: lượng = `raw_need` làm tròn lên bội MOQ, tối thiểu 1 MOQ **kể cả khi `raw_need = 0`** | `analytics.py:142-145` | `test_engine.py:108` (chỉ ca = 0) |
| BR-10 | Dead stock | `DoS ≥ 120` **và** `units_30d ≤ 15` | `analytics.py:152` | `test_engine.py:107` |
| BR-11 | Thứ tự ưu tiên trạng thái rủi ro | `DoS ≤ L` → `STOCKOUT_IMMINENT`; kế đó `net_position ≤ ROP` → `REORDER_NOW`; kế đó dead stock → `DEAD_STOCK_TRAP`; còn lại `HEALTHY` | `analytics.py:153-160` | `test_engine.py:103`, `107`, `109` |
| BR-12 | Chọn mô hình dự báo | Tỷ lệ ngày bán = 0 `≥ 0,35` → Croston-SBA; ngược lại Holt-Winters chu kỳ 7 | `forecast.py:94-95` | `test_engine.py:56`, `80` |
| BR-13 | Backtest | Holdout 14 ngày nếu `n ≥ 42`, ngược lại `n // 5`; chỉ chạy khi holdout `≥ 7`; báo `WAPE %`, `MAE` | `forecast.py:98-112` | `test_engine.py:57-58` |
| BR-14 | Khoảng dự báo | `p50 ± 1,645·σ·√(1 + 0,06·h)`, cận dưới chặn 0; σ = RMSE phần dư in-sample | `forecast.py:120-131` | `test_engine.py:61` (chỉ thứ tự) |
| BR-15 | Tầm dự báo | API: 7–90 ngày; UI: 14/30/60 | `main.py:337`, `App.tsx:669` | `test_integration.py:130-135` (cần DB) |
| BR-16 | Dự phóng tồn kho | `tồn_t = max(0, tồn_{t−1} − p50_t)`, không cộng hàng đang về | `main.py:360-364` | Không có |
| BR-17 | Điểm ưu tiên PO | `urgency × abc_weight × (1 + margin/cost)`; urgency = 3,0 nếu `STOCKOUT_IMMINENT`, ngược lại 1,8; abc_weight A/B/C = 1,5/1,15/0,85 | `analytics.py:229-233` | `test_engine.py:114` (chỉ SKU đầu) |
| BR-18 | Phân bổ theo ngân sách | Duyệt theo điểm giảm dần: đủ tiền → `FULL`; đủ ≥ 1 MOQ → `⌊còn lại / (MOQ·cost)⌋` lô (`PARTIAL_MOQ_FIT`); không đủ → hoãn | `analytics.py:242-267` | `test_engine.py:112-125` |
| BR-19 | Gom PO theo nhà cung cấp, mã PO duy nhất | Mỗi `supplier_name` một PO; mã `PO-YYYY-NNNN` từ sequence `po_code_seq` bắt đầu 1000 | `main.py:443-461`, `db.py:42` | `test_stress.py:118` (cần DB) |
| BR-20 | Commit làm tăng on-order | `on_order += ordered_qty`, trạng thái `SUBMITTED` | `main.py:465-505` | `test_integration.py:82-94` (cần DB) |
| BR-21 | Chỉ duyệt PO đang `SUBMITTED` | Ngược lại 409 | `main.py:541-545` | `test_integration.py:100` (cần DB) |
| BR-22 | Chỉ nhận PO đang `APPROVED`, nhận đúng một lần | `on_hand += qty`; `on_order = max(0, on_order − qty)`; lần hai → 409 | `main.py:577-615` | `test_integration.py:97-113`, `test_stress.py:31-56` (cần DB) |
| BR-23 | Chỉ huỷ PO `SUBMITTED`/`APPROVED` | `on_order = max(0, on_order − qty)` | `main.py:639-670` | `test_integration.py:115-120` (cần DB) |
| BR-24 | Doanh số ngày là duy nhất theo (ngày, SKU) | Ghi đè `units_sold`; lô tối đa 500 bản ghi; `units_sold ≥ 0` | `main.py:94`, `99`, `696-704`; `db.py:72-73` | `test_integration.py:139-154` (cần DB) |
| BR-25 | Ràng buộc SKU | Mã viết hoa, duy nhất; giá vốn, giá bán `> 0`; `moq ≥ 1`; `lead_time_days > 0`; `lead_time_std_days ≥ 0` | `main.py:63-73`, `287-291`; `db.py:55` | `test_integration.py:178-180` (cần DB) |
| BR-26 | Tồn không âm | `CHECK (on_hand_qty >= 0)`, `CHECK (on_order_qty >= 0)`; mã dùng `GREATEST(0, …)` nên không bao giờ chạm CHECK | `db.py:61-62`; `main.py:599`, `656`, `707` | Không có |
| BR-27 | Phân quyền thứ bậc | `rank(thực) ≥ rank(yêu cầu)` | `auth.py:30-33` | `test_engine.py:183-188`; `stockpulse.test.ts:12-25` |
| BR-28 | Phiên đăng nhập | JWT HS256, hết hạn sau 12 giờ, không thu hồi | `auth.py:77`, `119-122` | `test_engine.py:164-181` |
| BR-29 | Mọi thao tác ghi đều để lại audit trong cùng transaction | Hành động: `SKU_CREATED`, `PO_COMMITTED`, `PO_APPROVED`, `PO_RECEIVED`, `PO_CANCELLED`, `SALES_INGESTED` | `main.py:131-138`, `315`, `507`, `554`, `617`, `672`, `718` | `stockpulse.e2e.ts:78-82` (cần toàn bộ stack) |
| BR-30 | Tham số sốc | `D' = D·k_d`; `L' = L·k_L`; `σ_L' = σ_L·k_L`; `σ_D' = CV·D'`; hệ số chặn trong [0,5; 3,0] | `simulator.py:21-38` | `test_engine.py:132-146` (lỏng) |
| BR-31 | CSV an toàn công thức | Ô bắt đầu bằng `= + @ TAB CR` hoặc `-` không phải số → thêm `'` phía trước | `csv_export.py:6-21` | `test_engine.py:195-203` |

**Bất biến ngầm định mà mã không cưỡng chế**: `skus.on_order_qty = Σ ordered_qty` của các dòng PO đang `SUBMITTED`/`APPROVED`. Dữ liệu seed tuân thủ (SKU-HM-003: 20, SKU-PC-004: 40, `db.py:189`, `203`, `420-452`) nhưng không có ràng buộc DB hay job đối soát nào kiểm tra.

## 6. Công thức và thuật toán, kèm ví dụ tính tay

### 6.1 ABC theo Pareto doanh thu

Cách làm: cộng doanh thu toàn lịch sử của từng SKU, xếp giảm dần, tính tỷ trọng tích luỹ. Mã gán lớp theo tỷ trọng tích luỹ **trước khi cộng SKU đang xét** (`prev_cum`, `analytics.py:95-101`), tức SKU "bắc cầu" qua mốc 80% vẫn được tính là A.

Kết quả trên dữ liệu seed (tái tạo, ngày 2026-12-26):

| SKU | Tỷ trọng | Tích luỹ sau SKU | Lớp theo mã | Lớp theo quy tắc README "A ≤ 80%" |
|---|---:|---:|:-:|:-:|
| SKU-EL-002 | 21,1% | 21,1% | A | A |
| SKU-HM-003 | 20,5% | 41,7% | A | A |
| SKU-EL-001 | 20,4% | 62,0% | A | A |
| SKU-PC-004 | 16,0% | 78,1% | A | A |
| SKU-AC-005 | 5,6% | 83,7% | **A** | **B** |
| SKU-PC-007 | 5,5% | 89,1% | B | B |
| SKU-HM-006 | 5,4% | 94,5% | B | B |
| SKU-AC-008 | 2,7% | 97,3% | **B** | **C** |
| SKU-AC-011 | 1,2% | 98,4% | C | C |
| SKU-SP-009 | 1,0% | 99,4% | C | C |
| SKU-SP-010 | 0,4% | 99,8% | C | C |
| SKU-AC-012 | 0,2% | 100,0% | C | C |

Cả hai cách đều được dùng trong thực tế, nhưng mã và tài liệu đang nói hai điều khác nhau, và sự khác biệt này làm đổi hệ số z của 2/12 SKU seed.

### 6.2 XYZ theo CV

`CV = σ / μ` tính trên **doanh số từng ngày** của toàn bộ lịch sử (`analytics.py:48-49`). Trên seed: SKU-EL-001 có CV = 0,17 (X); SKU-EL-002 có CV = 0,32 (Y); SKU-PC-007 có CV = 0,60 (Z); ba SKU bán ngắt quãng có CV 1,95–2,76 (Z). Ma trận seed: AX 3, AY 2, BX 1, BY 1, BZ 1, CX 1, CZ 3.

### 6.3 Safety stock và ROP

Công thức trong mã trùng với công thức chuẩn cho nhu cầu và lead time cùng ngẫu nhiên, độc lập: độ lệch chuẩn nhu cầu trong lead time `σ_DLT = √(L·σ_D² + D̄²·σ_L²)`, `SS = z·σ_DLT`, `ROP = D̄·L + SS`. Giá trị z đúng với mức phục vụ chu kỳ: Φ⁻¹(0,98) ≈ 2,054; Φ⁻¹(0,95) ≈ 1,645; Φ⁻¹(0,90) ≈ 1,282.

**Ví dụ 1 (nhu cầu phẳng, lấy từ fixture `test_engine.py:14-18`)**: bán đều 10/ngày (σ_D = 0), L = 10, σ_L = 2, lớp A (z = 2,05), on-hand 40, MOQ 20.

- `SS = ⌈2,05 × √(10×0 + 10²×2²)⌉ = ⌈2,05 × 20⌉ = 41`
- `ROP = ⌈10×10 + 41⌉ = 141`
- `DoS = 40 / 10 = 4,0 ≤ L = 10` → `STOCKOUT_IMMINENT`
- `target = ⌈10×(10+30) + 41⌉ = 441`; `raw_need = 441 − 40 = 401`; làm tròn lên bội 20 → **420** đơn vị, chi phí 420 × 500.000 = 210 triệu VND.

**Ví dụ 2 (có phương sai nhu cầu, SKU-PC-007 trên seed)**: avg = 9,16; CV = 0,60 → σ_D ≈ 5,51; D hiệu dụng = 10,08; L = 10; σ_L = 2; lớp B (z = 1,65).

- `L·σ_D² = 10 × 30,36 = 303,6`; `D²·σ_L² = 101,6 × 4 = 406,4`; tổng 710,0; căn = 26,65
- `SS = ⌈1,65 × 26,65⌉ = ⌈43,97⌉ = 44`; `ROP = ⌈100,8 + 44⌉ = 145` — khớp kết quả chạy mã.

Lưu ý về tính nhất quán của đầu vào: `σ_D` lấy từ toàn bộ lịch sử (bao gồm cả xu hướng và mùa vụ tuần nên bị thổi phồng), còn `D` là giá trị trộn 45/55. Công thức đúng nhưng hai đại lượng đưa vào không cùng một cửa sổ thời gian.

### 6.4 Holt-Winters cộng tính (chu kỳ 7)

Mã (`forecast.py:26-52`) với α = 0,28; β = 0,06; γ = 0,22; φ = 0,94:

- Khởi tạo: `level = trung bình tuần 1`; `trend = (trung bình tuần 2 − trung bình tuần 1) / 7`; `s_i = y_i − level` với 7 ngày đầu.
- Cập nhật từ t = 7: `pred = max(0, level + trend + s)`; `level' = α(y − s) + (1−α)(level + trend)`; `trend' = β(level' − level) + (1−β)·trend`, sau đó **kẹp** `trend'` trong ±3% của level cũ; `s' = γ(y − level') + (1−γ)·s`.
- Dự báo bước h: `level + (φ + φ² + … + φ^h)·trend + s_{(n+h−1) mod 7}`, chặn dưới 0.

**So với công thức chuẩn damped additive (ETS(A,Ad,A))**: trong mô hình chuẩn, φ xuất hiện ngay trong các phương trình cập nhật (`level + φ·trend`, `(1−β)·φ·trend`). Mã chỉ áp φ ở bước ngoại suy; phần khớp mô hình là Holt-Winters cộng tính thường cộng thêm phép kẹp trend ±3%. Vì vậy mô tả "damped trend" đúng một phần. Về mặt số, chạy đối chứng một bản ETS(A,Ad,A) chuẩn cùng tham số trên 9 SKU seed cho tổng dự báo 30 ngày lệch từ −4,3% đến +1,7% so với mã dự án — khác biệt nhỏ, không phải lỗi nghiêm trọng, nhưng tên gọi cần chính xác.

**Ví dụ tính tay** với chuỗi 14 điểm `[10,12,14,16,18,25,24, 11,13,15,17,19,26,25]`:

- `level = 119/7 = 17,0`; trung bình tuần 2 = 18,0 → `trend = 1/7 = 0,142857`; `s = [−7, −5, −3, −1, 1, 8, 7]`.
- t = 7 (y = 11, s = −7): `pred = 17 + 0,1429 − 7 = 10,1429`; phần dư 0,8571; `level' = 0,28×18 + 0,72×17,1429 = 17,3829`; `trend' = 0,06×0,3829 + 0,94×0,1429 = 0,15726` (trong ±0,51 nên không bị kẹp); `s₀' = 0,22×(11 − 17,3829) + 0,78×(−7) = −6,8642`.
- t = 8 (y = 13, s = −5): `pred = 12,5401`; `level' = 17,6689`; `trend' = 0,16498`; `s₁' = −4,9272`.
- … sau t = 13: `level = 18,2741`; `trend = 0,15199`.
- Dự báo h = 1: `18,2741 + 0,94×0,15199 + (−6,8642) = 11,55`. Bảy bước: `[11,55; 13,62; 15,70; 17,79; 19,88; 26,96; 26,05]` — trùng khít kết quả hàm `_fit_holt_winters_additive` thật.

### 6.5 Croston-SBA

Mã (`forecast.py:57-80`), α = 0,2: chỉ cập nhật tại các kỳ có bán; `z ← α·y + (1−α)·z` (cỡ nhu cầu); `p ← α·q + (1−α)·p` (khoảng cách giữa hai lần bán); dự báo mỗi kỳ = `(1 − α/2)·z/p`. Khởi tạo `z` = lần bán đầu, `p` = vị trí lần bán đầu + 1. Đây là đúng dạng Croston với hiệu chỉnh Syntetos–Boylan (dùng chung một hằng số làm trơn cho cả cỡ và khoảng cách).

**Ví dụ tính tay** với `[0,0,3,0,0,0,2,0,4,0,0,0]`:

- Lần bán đầu ở vị trí 2: `z = 3`; `p = 3`.
- Vị trí 6 (y = 2, khoảng cách 4): `z = 0,2×2 + 0,8×3 = 2,8`; `p = 0,2×4 + 0,8×3 = 3,2`.
- Vị trí 8 (y = 4, khoảng cách 2): `z = 0,8 + 2,24 = 3,04`; `p = 0,4 + 2,56 = 2,96`.
- Dự báo = `0,9 × 3,04 / 2,96 = 0,924` → **0,92 đơn vị/ngày** (trung bình thực tế của chuỗi là 0,75). Ba ngày 0 cuối chuỗi không ảnh hưởng gì tới dự báo — đặc tính cố hữu của Croston: không nhận biết được hàng đã ngừng bán.

Phần sai trong mã là **phần dư** dùng để dựng khoảng dự báo: mã lấy `cỡ lô bán − tốc độ mỗi ngày` và chỉ tính ở những ngày có bán (`forecast.py:73-74`), tức so hai đại lượng khác đơn vị và bỏ qua toàn bộ ngày bán 0. Trong ví dụ: phần dư = `[1,1; 3,2125]`, σ = 2,40; nếu tính phần dư đúng nghĩa theo từng ngày thì RMSE là 1,38 và trung bình phần dư là −0,22.

### 6.6 Backtest 14 ngày

- Tập huấn luyện là `quantities[:-14]`, tập kiểm tra là 14 ngày cuối (`forecast.py:102-107`); mô hình được khớp lại từ đầu chỉ trên tập huấn luyện → **không rò dữ liệu ở bước khớp**. Tham số α/β/γ cố định nên cũng không có rò qua việc dò tham số.
- Rò nhẹ ở bước **chọn mô hình**: `zero_ratio` tính trên toàn chuỗi kể cả 14 ngày holdout (`forecast.py:94`). Ví dụ chạy thử: chuỗi có 30% ngày 0 trong tập huấn luyện nhưng 40% trên toàn chuỗi → backtest dùng Croston trong khi nếu chỉ nhìn tập huấn luyện thì phải dùng Holt-Winters.
- Chỉ một điểm gốc, một cửa sổ → WAPE có phương sai lớn. Không có rolling-origin.
- `WAPE = 0,0` khi tổng thực tế của holdout bằng 0 hoặc khi backtest không chạy (`forecast.py:99-101`, `112`): chuỗi bán đều 4/ngày rồi 14 ngày cuối bằng 0 cho `WAPE = 0,0%` trong khi `MAE = 4,0`. Giá trị 0 ở đây nghĩa là "không tính được" chứ không phải "hoàn hảo".
- Với SKU ngắt quãng, WAPE theo ngày không có ý nghĩa: trên seed, ba SKU Croston cho WAPE 124,7%; 712,0%; 153,3%.

WAPE backtest trên seed (Holt-Winters): SKU-EL-001 9,8%; SKU-PC-004 10,9%; SKU-AC-005 11,4%; SKU-HM-006 16,7%; SKU-AC-011 18,9%; SKU-EL-002 24,1%; SKU-HM-003 24,9%; SKU-PC-007 43,3%; SKU-AC-008 52,3%.

### 6.7 Khoảng dự báo p10/p90

`p10 = max(0, p50 − 1,645·σ·√(1+0,06h))`, `p90 = p50 + 1,645·σ·√(1+0,06h)` (`forecast.py:127-131`).

- Hệ số 1,645 là phân vị 95% của phân phối chuẩn, nên dải ±1,645σ là khoảng **90%** với hai cận là **p5 và p95**. Một dải p10–p90 đúng nghĩa là khoảng 80% và dùng z = 1,2816. Nhãn `p10`/`p90` vì vậy sai; cụm "90% prediction bands (p10 / p50 / p90)" trong README tự mâu thuẫn.
- Kiểm chứng thực nghiệm (rolling-origin trên seed, 11 điểm gốc × 14 bước × 9 SKU Holt-Winters = 1.386 quan sát): 91,5% giá trị thực nằm trong dải, 4,2% dưới "p10", 4,3% trên "p90" → hai cận hành xử như p5/p95.
- Với SKU Croston (462 quan sát): 98,9% nằm trong dải — dải quá rộng do lỗi phần dư ở 6.5.
- Hệ số nới `√(1 + 0,06h)` là heuristic (h = 30 → ×1,67; h = 90 → ×2,53), không suy ra từ phương sai lý thuyết của mô hình.
- Dải là cho **từng ngày**, không phải cho tổng nhu cầu trong lead time — thứ mà bài toán tồn an toàn thực sự cần.

### 6.8 Bộ tối ưu PO theo ngân sách

Thuật toán là **tham lam một lượt** (`analytics.py:235-267`), không phải bài toán tối ưu. Ví dụ trên seed, ngân sách 500 triệu:

| Thứ tự | SKU | Điểm | Mong muốn | Xử lý | Chi | Còn lại |
|---:|---|---:|---:|---|---:|---:|
| 1 | SKU-AC-005 | 3,0×1,5×(340/145) = 10,55 | 800 | `FULL` | 116,0 tr | 384,0 tr |
| 2 | SKU-EL-001 | 3,0×1,5×(790/420) = 8,46 | 1.300 (546 tr) | 384 tr ÷ (50×420k = 21 tr) = 18 lô → 900 | 378,0 tr | 6,0 tr |
| 3 | SKU-EL-002 | 8,04 | 630 | 1 MOQ = 26,7 tr > 6 tr → hoãn | — | 6,0 tr |
| 4 | SKU-HM-003 | 7,50 | 440 | 1 MOQ = 33 tr → hoãn | — | 6,0 tr |
| 5 | SKU-PC-007 | 6,54 | 360 | 1 MOQ = 11,4 tr → hoãn | — | 6,0 tr |
| 6 | SKU-AC-011 | 1,8×0,85×(95/35) = 4,15 | 500 | 6 tr ÷ 3,5 tr = 1 lô → 100 | 3,5 tr | 2,5 tr |

Kết quả: chi 497,5 triệu (99,5%), "margin protected" 495 triệu, 3 SKU đang `STOCKOUT_IMMINENT` (hai trong đó lớp A) bị hoãn hoàn toàn trong khi một SKU lớp C trạng thái `HEALTHY` vẫn được mua. Tham lam dồn 378 triệu cho riêng SKU-EL-001 thay vì chia bớt cho SKU-EL-002 và SKU-HM-003 (cùng lớp A, cùng sắp hết hàng).

**Phản ví dụ về tính tối ưu** (ngân sách 100 triệu, ba ứng viên cùng lớp B, cùng `REORDER_NOW`): K1 giá vốn 1 tr, giá bán 1,25 tr, cần 60 (MOQ 60); K2 giá vốn 0,5 tr, giá bán 0,62 tr, cần 100 (MOQ 100); K3 giá vốn 0,5 tr, giá bán 0,615 tr, cần 100 (MOQ 100). Tham lam chọn K1 (điểm cao nhất 2,59), chi 60 tr, còn 40 tr không đủ MOQ của K2/K3 → margin 15 tr. Phương án K2 + K3 dùng hết 100 tr và cho margin 23,5 tr. Tuyên bố "maximizes Gross Margin Protected per VND" không đúng theo nghĩa toán học.

### 6.9 Mô phỏng sốc

Ví dụ trên seed với hệ số mặc định (lead time ×1,5; nhu cầu ×1,3; ngân sách 500 triệu): số SKU `STOCKOUT_IMMINENT` 5 → 6; tổng safety stock 536 → 1.022 đơn vị (+486); tổng nhu cầu PO 2.103 tr → 3.491,4 tr (+1.388,4 tr); 7 SKU bị ảnh hưởng; 4 SKU bị hoãn ở mức ngân sách này.

Với hệ số trung tính 1,0×/1,0× kết quả lẽ ra phải bằng hiện trạng, nhưng chạy thật cho chênh lệch safety stock **+6 đơn vị** (5 SKU lệch 1–2 đơn vị). Nguyên nhân: bộ mô phỏng dựng lại `σ_D = CV × D_hiệu_dụng` (`simulator.py:36`) trong khi hiện trạng dùng `σ_D` gốc (= CV × avg). Hai giá trị này khác nhau mỗi khi `D_hiệu_dụng ≠ avg`.

## 7. Phần nghiệp vụ còn thiếu hoặc chưa đúng với thực tế ngành

Các lỗi có mã và kịch bản tái hiện nằm ở báo cáo 04; phần này tóm lược dưới góc nhìn nghiệp vụ.

| # | Vấn đề | Vì sao là vấn đề | Dẫn chứng |
|---|---|---|---|
| 1 | SKU đã đặt đủ hàng vẫn tiếp tục được đề xuất mua thêm 1 MOQ mỗi lần tính | Điều kiện kích hoạt `DoS ≤ L + 10` chỉ nhìn on-hand; khi `raw_need = 0` mã vẫn trả về MOQ. Chạy thật: sau khi đặt đủ 2.103 tr, mỗi lần tối ưu tiếp theo vẫn đề xuất thêm 110,1 tr cho đúng 6 SKU đó | `analytics.py:144-145` |
| 2 | Trạng thái `STOCKOUT_IMMINENT` bỏ qua hàng đang về và không có ngày giao dự kiến | PO đặt 9 ngày trước với lead time 10 ngày vẫn bị coi là sắp hết hàng. Không có `expected_arrival_date` nên không thể biết hàng về kịp hay không | `analytics.py:132`, `153`; `db.py:79-93` |
| 3 | SKU ngừng bán hẳn trong 30 ngày lại được coi là bán bình thường | Khi `units_30d = 0`, nhu cầu hiệu dụng nhảy về trung bình toàn lịch sử thay vì giảm về `0,45·avg`. Ví dụ chạy thật: SKU bán 5/ngày suốt 150 ngày rồi dừng hẳn 30 ngày, tồn 300 → `HEALTHY`, DoS 71,9; nếu bán thêm đúng 1 đơn vị trong 30 ngày đó thì lại thành `DEAD_STOCK_TRAP`, DoS 157,9 | `analytics.py:117` |
| 4 | Ngày không có bản ghi không được coi là bán 0 | Trung bình và độ lệch chuẩn chỉ tính trên các ngày có dòng dữ liệu. SKU mới với một bản ghi 50 đơn vị: avg = 50/ngày, CV = 0 (lớp X), đề xuất đặt 810 đơn vị, `STOCKOUT_IMMINENT` | `analytics.py:46-49`; `main.py:356-358` |
| 5 | "Trần ngân sách CFO" chỉ tồn tại trong phép tính tối ưu | Commit với `items` tường minh không kiểm ngân sách lẫn MOQ; không có khái niệm kỳ ngân sách hay tổng PO đang mở; bước duyệt không so với ngân sách nào | `main.py:410-412`, `546-553` |
| 6 | Doanh thu ABC tính bằng giá bán hiện hành, không phải giá tại thời điểm bán | `sales_daily` không lưu giá/doanh thu; đổi giá SKU sẽ viết lại lịch sử doanh thu | `analytics.py:52`; `db.py:69-74` |
| 7 | XYZ tính trên CV theo ngày với ngưỡng 0,25/0,55 | Nhiễu ngày của SKU bán chậm luôn cao (riêng nhiễu Poisson với trung bình 7/ngày đã cho CV ≈ 0,38), mùa vụ tuần và xu hướng cũng bị tính là "biến động". Thực tế ngành thường gộp theo tuần/tháng và khử mùa vụ trước khi tính CV | `analytics.py:48-49`, `104-109` |
| 8 | MOQ bị dùng làm bội số lô | MOQ là lượng tối thiểu; bội số đóng gói (pack size) là khái niệm khác. Không có MOQ/giá trị đơn tối thiểu ở cấp nhà cung cấp | `analytics.py:145`, `252-253` |
| 9 | Dự báo không được dùng cho quyết định đặt hàng | SS/ROP/lượng đề xuất dùng trung bình trộn 45/55; kết quả Holt-Winters/Croston chỉ để vẽ biểu đồ và dự phóng tồn. Sai số dự báo cũng không đi vào safety stock | `analytics.py:114-126` so với `main.py:358-364` |
| 10 | Nhận hàng luôn đủ 100%, không có nhận từng phần, không ghi nhận thiếu/hỏng | Thực tế giao thiếu, giao nhiều đợt là thường xuyên | `main.py:592-603` |
| 11 | Sổ biến động kho không dựng lại được tồn | Không có bút toán số dư đầu cho seed và SKU mới; trừ tồn bị chặn ở 0 nhưng sổ vẫn ghi đủ số âm; không có endpoint đọc sổ | `main.py:292-314`, `707-716`; `db.py:354-377` |
| 12 | Không có điều chỉnh kho, kiểm kê, trả hàng, hàng hỏng | Cách duy nhất để giảm on-hand là "nhập doanh số có trừ tồn" | toàn bộ `main.py` |
| 13 | Không có thực thể nhà cung cấp | Lead time, MOQ gắn theo SKU; sai chính tả tên nhà cung cấp sẽ tách PO; không có điều khoản thanh toán, tiền tệ | `db.py:58`; `main.py:443-447` |
| 14 | Mức phục vụ là "cycle service level" cố định theo ABC | Không có fill rate, không tính chi phí lưu kho/chi phí thiếu hàng, không có EOQ, không có chu kỳ rà soát (mặc định ngầm là rà soát liên tục với chu kỳ mục tiêu 30 ngày cứng) | `analytics.py:10-14`, `140` |
| 15 | Croston không phát hiện hàng lỗi thời | SKU "Discontinued" trong seed vẫn có dự báo dương vô thời hạn; phương pháp TSB xử lý được việc này | `forecast.py:71-80`; `db.py:309` |
| 16 | Kế hoạch người dùng thấy không phải kế hoạch được commit | UI gửi lại con số ngân sách, server tối ưu lại trên dữ liệu thời điểm commit | `apps/web/src/lib/api.ts:275-280`; `main.py:413-417` |
