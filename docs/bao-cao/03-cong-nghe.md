# 03 — Báo cáo công nghệ StockPulse

> Phân tích tại commit `39a4d0e`, ngày 2026-12-26. Phiên bản lấy từ manifest trong repo; báo cáo không so sánh với "phiên bản mới nhất".

## 1. Những gì đã chạy thật trên máy phân tích

| Lệnh | Kết quả | Ghi chú |
|---|---|---|
| `npx vitest run` (trong `apps/web`) | **3/3 test đạt**, 1 file, 1,15 giây | Vitest 3.2.7 từ `node_modules` có sẵn |
| `npx tsc --noEmit` (trong `apps/web`) | **Đạt**, mã thoát 0, không có lỗi | TypeScript 5.9.3 |
| `npx vite build --outDir <scratchpad>` | **Đạt**, 2.138 module; JS 1.313,77 kB (gzip 427,55 kB), CSS 29,52 kB; có cảnh báo chunk > 500 kB | Build ra thư mục tạm ngoài dự án để không đụng `apps/web/dist` |
| `pytest tests/test_engine.py` | **Không chạy được**: máy không có `pytest`, `polars`, `duckdb`, `pyarrow`, `fastapi`, `psycopg` (Python 3.14.7 và 3.11.18 đều thiếu) | Không cài đặt gì theo quy định nhiệm vụ |
| 6 hàm test trong `test_engine.py` không phụ thuộc Polars/DuckDB (3 dự báo, 2 auth, 1 CSV) | **6/6 đạt** khi gọi trực tiếp bằng `python3 -B` | Chạy mã thật của `forecast.py`, `auth.py`, `csv_export.py` |
| 2 hàm test còn lại (ABC-XYZ + optimizer, simulator) | **Đạt với shim** | DuckDB/Polars được thay bằng một shim Python thuần (phần SQL `analytics.py:38-71` và hai biểu thức Polars `74-84` được port tay); vòng lặp nghiệp vụ `analytics.py:86-214`, `optimize_purchase_orders` và `simulator.py` là mã thật. Đây **không** phải bằng chứng rằng câu SQL DuckDB thật chạy đúng |
| `tests/test_integration.py`, `tests/test_stress.py` | **Không chạy**: cần TimescaleDB (không được dùng Docker) và các gói Python trên | |
| `apps/web/tests/stockpulse.e2e.ts` | **Không chạy**: cần API + DB đang chạy | |
| Coverage 98% mà README nêu | **Không kiểm chứng được** (không có `pytest-cov`) | |

Các thí nghiệm số học (tái tạo seed, vòng lặp đặt hàng, độ phủ khoảng dự báo, phản ví dụ optimizer, sốc trung tính, lỗi JWT) được chạy bằng script tạm ngoài dự án, dùng cùng cơ chế trên; kết quả được dẫn trong báo cáo 01 và 04.

## 2. Bảng công nghệ theo tầng

### 2.1 Backend (`apps/api/requirements.txt`)

| Công nghệ | Phiên bản trong manifest | Dùng để làm gì | Dùng ở đâu |
|---|---|---|---|
| Python | 3.12 (`apps/api/Dockerfile:1`: `python:3.12-slim`; `ci.yml:18`) | Ngôn ngữ backend | toàn bộ `apps/api` |
| FastAPI | 0.115.6 | Định tuyến, kiểm tra dữ liệu, OpenAPI, `StreamingResponse` cho SSE, `TestClient` | `app/main.py`; `tests/test_integration.py`, `tests/test_stress.py` |
| uvicorn[standard] | 0.34.0 | ASGI server; cũng được khởi động trong test SSE | `apps/api/Dockerfile:18`; `tests/test_integration.py:188-191` |
| psycopg[binary] | 3.2.4 | Driver PostgreSQL đồng bộ, `dict_row` | `app/db.py:11-12`, `28-38` |
| Pydantic | 2.10.4 | DTO request, `Field` ràng buộc | `app/main.py:58-105` |
| Polars | 1.21.0 | Dựng DataFrame từ list dict; `cum_sum`, `when/then` cho CV | `app/engine/analytics.py:30-31`, `75-84` |
| DuckDB | 1.2.0 | Một câu SQL tổng hợp trên hai DataFrame đã `register` | `app/engine/analytics.py:34-72` |
| PyArrow | 19.0.0 | Không import trực tiếp; cầu nối Arrow giữa Polars và DuckDB (`.pl()`) | gián tiếp qua `analytics.py:71` |
| pytest | 8.3.4 | Chạy test | `apps/api/tests/` |
| pytest-cov | 6.0.0 | Cổng coverage ≥ 85% | `Makefile:15`; `apps/api/Dockerfile:15`; `ci.yml:26` |
| httpx | 0.28.1 | Phụ thuộc của `TestClient`; client thật trong test SSE | `tests/test_integration.py:9`, `196-229` |
| Thư viện chuẩn | — | `hashlib`, `hmac`, `base64`, `json` (auth); `asyncio`, `threading` (SSE); `random`, `math` (seed) | `app/engine/auth.py`, `app/events.py`, `app/db.py` |

### 2.2 Cơ sở dữ liệu

| Công nghệ | Phiên bản trong manifest | Dùng để làm gì | Dùng ở đâu |
|---|---|---|---|
| TimescaleDB trên PostgreSQL 16 | image `timescale/timescaledb:latest-pg16` (tag trôi, không ghim phiên bản Timescale) | Lưu toàn bộ dữ liệu; một hypertable | `docker-compose.yml:3`; `ci.yml:49`; `app/db.py:41-131` |

### 2.3 Frontend (`apps/web/package.json`)

| Công nghệ | Khoảng phiên bản trong `package.json` | Phiên bản khoá trong `package-lock.json` | Dùng để làm gì | Dùng ở đâu |
|---|---|---|---|---|
| React | ^19.0.0 | 19.3.1 | UI | `src/main.tsx`, `src/App.tsx`, `src/components/*` |
| react-dom | ^19.0.0 | 19.3.1 | `createRoot` | `src/main.tsx:6` |
| ECharts | ^5.6.0 | 5.6.0 | Hai biểu đồ đường (nhu cầu + dải dự báo; tồn dự phóng) | `src/components/ForecastChart.tsx` |
| lucide-react | ^0.469.0 | 0.469.0 | Icon | `src/App.tsx:2-16`; `src/components/AuthGate.tsx:2` |
| Vite | ^6.1.1 | 6.4.6 | Dev server, build, preview | `vite.config.ts`; `package.json:7-10` |
| @vitejs/plugin-react | ^4.3.4 | 4.7.0 | JSX/Fast Refresh | `vite.config.ts:2` |
| Tailwind CSS | ^4.0.9 | 4.3.5 | Toàn bộ style bằng utility class | `src/index.css:1`; mọi file `.tsx` |
| @tailwindcss/vite | ^4.0.9 | 4.3.5 | Plugin Tailwind v4 cho Vite | `vite.config.ts:3` |
| TypeScript | ^5.7.3 | 5.9.3 | Kiểm tra kiểu (`strict: true`) | `tsconfig.json` |
| Vitest | ^3.0.5 | 3.2.7 | Unit test (môi trường `node`) | `vitest.config.ts`; `src/lib/__tests__/stockpulse.test.ts` |
| @playwright/test | ^1.50.1 | 1.66.1 | E2E trên Chromium | `playwright.config.ts`; `tests/stockpulse.e2e.ts` |
| @types/node, @types/react, @types/react-dom | ^22.10.5, ^19.0.6, ^19.0.2 | 22.20.8, 19.3.4, 19.3.0 | Kiểu | — |

### 2.4 Hạ tầng

| Công nghệ | Phiên bản | Dùng để làm gì | Dùng ở đâu |
|---|---|---|---|
| Docker Compose | cú pháp `services:` không khai `version` | Dựng 3 service | `docker-compose.yml` |
| Node.js | 22 (`node:22-alpine`; `ci.yml:30`) | Build frontend | `apps/web/Dockerfile:1` |
| nginx | `nginx:1.27-alpine` | Phục vụ bundle tĩnh, fallback SPA | `apps/web/Dockerfile:11`; `apps/web/nginx.conf` |
| GitHub Actions | `actions/checkout@v4`, `setup-python@v5`, `setup-node@v4` | CI | `.github/workflows/ci.yml` |
| GNU Make | — | Lối tắt lệnh | `Makefile` |

## 3. Đánh giá cách dùng từng công nghệ cốt lõi

### 3.1 FastAPI + Pydantic

- **Tính năng dùng**: route đồng bộ (`def`) chạy trong threadpool, một route `async` cho SSE, `lifespan`, `Query` có ràng buộc, `CORSMiddleware`, `PlainTextResponse`, `StreamingResponse`.
- **Chưa idiomatic**: xác thực gọi tay `_require_auth(request, …)` ở đầu từng handler (`main.py:112-128`) thay vì `Depends`/`Security` → OpenAPI không biết API cần Bearer, nút "Authorize" trên `/docs` không có. Không có `response_model` nào → tài liệu OpenAPI không mô tả response, không lọc trường (ví dụ `POST /v1/skus` trả thẳng dòng DB, `main.py:318`). Không dùng `APIRouter` để tách nhóm. DTO request thiếu cận trên.
- **Thay thế nội bộ hợp lý**: `Depends(require_role("PLANNER"))` + `HTTPBearer`; tách `routers/`.

### 3.2 psycopg 3

- **Tính năng dùng**: `psycopg.connect`, `row_factory=dict_row`, `conn.execute` với tham số, `cursor.executemany` cho seed, nhiều câu lệnh trong một `execute` không tham số (DDL).
- **Đúng**: mọi truy vấn có tham số hoá; `= ANY(%s)` với list Python; transaction bao trọn mỗi thao tác ghi.
- **Chưa tốt**: không pool (`psycopg_pool` không có trong manifest); mỗi `get_conn()` là một kết nối TCP mới, một số request mở hai kết nối (`main.py:340-354`). Vòng lặp `INSERT` từng dòng trong batch 500 bản ghi (`main.py:695-716`) thay vì `executemany` hoặc `COPY`.

### 3.3 TimescaleDB

- **Tính năng dùng**: `CREATE EXTENSION`, `create_hypertable` (`db.py:76`), truy vấn `timescaledb_information.hypertables` trong `/health` (`main.py:206-208`). Hết.
- **Không dùng**: `time_bucket`, `time_bucket_gapfill` (đúng thứ cần để lấp ngày thiếu), continuous aggregate, compression, retention, cấu hình `chunk_time_interval`. Truy vấn phân tích duy nhất là `SELECT sale_date, sku_id, units_sold FROM sales_daily ORDER BY sale_date` không có `WHERE` (`main.py:144-146`).
- **Đánh giá**: với cách dùng hiện tại, PostgreSQL thường cho cùng kết quả. Hypertable chỉ có ý nghĩa khi phép tổng hợp được đẩy xuống DB.

### 3.4 Polars + DuckDB

- **Tính năng dùng**: `pl.DataFrame(list[dict])`, `con.register`, một CTE `GROUP BY` với `STDDEV_POP`, `SUM(CASE WHEN …)`, `.pl()`, rồi `with_columns` cho `cum_sum` và `when/then/otherwise`.
- **Luồng dữ liệu thực tế**: PostgreSQL → psycopg dựng list dict Python (mỗi dòng một dict) → Polars sao chép thành cột → DuckDB đọc Arrow (bước duy nhất zero-copy) → kết quả `.pl()` → `iter_rows(named=True)` quay lại dict Python → vòng `for` tính SS/ROP (`analytics.py:92-195`). Phần "vectorized" chỉ là phép tổng hợp; mọi quy tắc nghiệp vụ chạy từng dòng bằng Python.
- **Cột chết**: `days_observed`, `total_units_180d`, `units_90d` được tính trong SQL (`analytics.py:46-47`, `51`) nhưng không được đọc ở bất kỳ đâu. Tên `*_180d` gây hiểu lầm vì không có bộ lọc 180 ngày.
- **Rủi ro**: `pl.DataFrame([])` khi một trong hai bảng rỗng tạo DataFrame không có cột; câu SQL tham chiếu `sale_date`/`id` khi đó nhiều khả năng lỗi (cần kiểm chứng bằng môi trường có DuckDB thật).
- **Thay thế**: một câu SQL PostgreSQL (hoặc continuous aggregate) cho phần tổng hợp; giữ Polars/DuckDB chỉ khi thực sự cần xử lý cột trên dữ liệu lớn.

### 3.5 Dự báo Python thuần

- 151 dòng, không phụ thuộc. Đọc được, xác định (deterministic), chạy nhanh với chuỗi 180 điểm.
- Không ước lượng tham số; không chuẩn hoá lại chỉ số mùa vụ; khoảng dự báo heuristic. Chi tiết đúng/sai về toán ở báo cáo 01 mục 6.4–6.7.
- **Thay thế**: `statsmodels` (ETS, Croston không có sẵn), `statsforecast` (có `CrostonSBA`, `TSB`, `AutoETS`). Giữ bản tự viết là hợp lý cho mục đích trình diễn năng lực, miễn có bài kiểm thử đối chiếu với một hiện thực tham chiếu.

### 3.6 Auth tự viết

- Dùng đúng `hashlib.pbkdf2_hmac`, `hmac.compare_digest`, base64url không padding.
- Số vòng 10.000 (`auth.py:12`) thấp; định dạng hash có lưu số vòng nên có thể nâng dần khi người dùng đăng nhập lại.
- **Thay thế**: `argon2-cffi` hoặc `bcrypt` cho mật khẩu; `PyJWT` cho token.

### 3.7 React 19 + Vite + Tailwind 4

- React 19 chỉ được dùng ở mức `useState`/`useEffect`/`useCallback`/`useRef`; không dùng tính năng riêng của bản 19 (Actions, `use`, `useOptimistic`). `StrictMode` bật (`main.tsx:7`) nên effect chạy hai lần khi dev — mã SSE dọn dẹp đúng (`App.tsx:166-169`).
- Tailwind v4 qua plugin Vite, `@import "tailwindcss"` (`index.css:1`), không có file cấu hình — đúng cách của v4. Class lặp lại rất nhiều (bốn nút tab chép nguyên khối, `App.tsx:391-442`).
- Vite: cấu hình tối thiểu; không tách chunk; không proxy dev (frontend gọi thẳng `VITE_API_URL`, mặc định `http://127.0.0.1:8086`, `api.ts:181`).

### 3.8 ECharts

- `import * as echarts from "echarts"` (`ForecastChart.tsx:2`) nạp toàn bộ thư viện cho hai biểu đồ đường → nguyên nhân chính của bundle 1,31 MB. Dải dự báo dựng bằng kỹ thuật xếp chồng hai series (`stack: "ci-band"`, `ForecastChart.tsx:70-86`) — cách làm thông dụng và đúng.
- **Cải thiện**: import theo module từ `echarts/core` + `LineChart`, `GridComponent`, `TooltipComponent`, `LegendComponent`, `CanvasRenderer`; hoặc `React.lazy` cho `ForecastChart`.

## 4. Phụ thuộc thừa và tuyên bố không khớp

| Loại | Chi tiết | Dẫn chứng |
|---|---|---|
| Phụ thuộc test nằm trong requirements runtime | `pytest`, `pytest-cov`, `httpx` được cài vào image production; thư mục `tests` cũng được copy vào image | `apps/api/requirements.txt:8-10`; `apps/api/Dockerfile:13` |
| Phụ thuộc không import trực tiếp | `pyarrow` — không có dòng `import pyarrow` nào trong `app/`; chỉ cần gián tiếp cho cầu nối DuckDB ↔ Polars | `requirements.txt:5` |
| Extra có thể không cần | `uvicorn[standard]` kéo theo `websockets`, `watchfiles`… trong khi dự án không dùng WebSocket hay reload trong container | `requirements.txt:2` |
| Biến môi trường khai báo nhưng mã không đọc | `API_PORT: 8086` trong service `api`; cổng thực tế cứng trong `CMD` | `docker-compose.yml:28`; `apps/api/Dockerfile:18` |
| README nêu nhưng không có trong repo | "License: MIT" nhưng không có file `LICENSE` | `README.md:96-98` |
| README nêu nhưng chỉ đúng một phần | "TimescaleDB Hypertable" (chỉ `create_hypertable`); "zero-copy Arrow OLAP"; "30d/90d/180d velocities" (90d tính rồi bỏ, 180d không có bộ lọc) | `analytics.py:50-51`; `main.py:144-146` |
| Thiếu công cụ thường có | Không có linter/formatter (ruff, ESLint, Prettier), không có mypy, không có `.dockerignore`, không có `pyproject.toml` | cây thư mục |

Về `.dockerignore`: `apps/web/Dockerfile:6` chạy `COPY . .` sau `npm install`, nên `node_modules` và `dist` của máy chủ (nếu có) bị chép đè vào image build. Trên máy phân tích hai thư mục này đang tồn tại.

## 5. Chiến lược kiểm thử

### 5.1 Số test đếm thực tế

| Lớp | File | Số hàm test | Cần gì để chạy | Tôi đã chạy? |
|---|---|---:|---|---|
| 1. Unit backend | `apps/api/tests/test_engine.py` | 8 | pytest + polars + duckdb | Gọi trực tiếp: 6 đạt bằng mã thật, 2 đạt qua shim |
| 2. Unit frontend | `apps/web/src/lib/__tests__/stockpulse.test.ts` | 3 | node_modules | Có: 3/3 đạt |
| 3. Tích hợp | `apps/api/tests/test_integration.py` | 4 | TimescaleDB + `STOCKPULSE_TEST_DB` | Không |
| 4. Stress | `apps/api/tests/test_stress.py` | 3 | TimescaleDB + `STOCKPULSE_TEST_DB` | Không |
| 5. E2E | `apps/web/tests/stockpulse.e2e.ts` | 3 | API + DB + web + Chromium | Không |
| | **Tổng** | **21** | | |

Số lượng test khớp với README (8, 3, 4, 3, 3).

### 5.2 Cái gì được phủ

| Test | Kiểm gì | Độ chặt |
|---|---|---|
| `test_holt_winters_seasonal_accuracy_and_intervals` (`test_engine.py:49-61`) | Chuỗi tất định có mùa vụ tuần: chọn đúng mô hình, WAPE < 12%, `p10 ≤ p50 ≤ p90` | Trung bình; không kiểm giá trị dự báo cụ thể |
| `test_holt_winters_short_series_fallback` (`64-71`) | Chuỗi 8 điểm không lỗi; `backtest_days == 1` | Khoá cứng một hành vi sai lệch: trường báo "1 ngày backtest" trong khi backtest không chạy |
| `test_croston_sba_triggers_on_intermittent_and_all_zero` (`74-87`) | Chọn Croston; dự báo trong [0,2; 1,0]; chuỗi toàn 0 không chia 0 | Trung bình |
| `test_polars_duckdb_abc_xyz_rop_and_budget_po_optimizer` (`94-125`) | Lớp ABC/XYZ của 1 SKU, ba trạng thái rủi ro, `safety_stock > 0`, `reorder_point > 100`, ba mức ngân sách | Lỏng: không khẳng định SS = 41, ROP = 141 dù tính tay được |
| `test_simulate_supply_shock_escalates_risk_and_cash_need` (`132-146`) | Sốc 2,0×/1,6× làm tăng SS và nhu cầu tiền | Lỏng: chỉ kiểm dấu |
| Hai test auth (`153-188`) | Hash khác salt, sai mật khẩu, hash hỏng, chữ ký sai, hết hạn, token dị dạng, thứ bậc role | Tốt |
| `test_csv_escape_and_exports` (`195-246`) | Escape dấu phẩy, nháy, công thức, số âm | Tốt |
| 3 test Vitest | `roleAtLeast`, `fmtVND`, hai hàm ánh xạ class CSS | Chỉ phủ `stockpulse-helpers.ts` (54 dòng) |
| 4 test tích hợp | `/health`, ma trận 401/403, vòng đời PO đầy đủ, dự báo, batch sales, simulator, tạo SKU, CSV, SSE trên uvicorn thật | Tốt về thiết kế — khi được chạy |
| 3 test stress | 10 luồng nhận cùng PO (1×200, 9×409, tồn 320 → 360); 12 luồng batch sales chồng lấn; 10 luồng commit (10 mã khác nhau, on-order = 100) | Tốt về thiết kế — khi được chạy |
| 3 test E2E | Đăng nhập hai role + trạng thái SSE; nhập sale → commit → duyệt → nhận; simulator + audit | Phụ thuộc thứ tự và DB mới seed |

### 5.3 Cái gì không được phủ

- Mọi lỗi nêu ở báo cáo 04 (vòng lặp đề xuất MOQ, `units_30d = 0`, ngày thiếu, ngày tương lai, sốc trung tính, nhãn phân vị, phần dư Croston) đều không có test.
- Không test nào kiểm giá trị số của công thức so với tính tay hoặc so với hiện thực tham chiếu.
- Biên phân loại ABC (SKU bắc cầu qua 80%/95%), trường hợp tổng doanh thu bằng 0.
- Commit theo `cash_budget_vnd` dưới tải đồng thời; gửi lại batch có `deduct_on_hand`.
- `app/main.py`, `app/db.py`, `app/events.py` nằm ngoài phạm vi coverage (`--cov=app/engine`), và các test chạm tới chúng lại đang bị skip (mục 6.2).
- Frontend: không có test component nào; `App.tsx`, `AuthGate.tsx`, `ForecastChart.tsx`, `api.ts` chỉ được chạm tới qua E2E.

## 6. Build và CI/CD

### 6.1 Dockerfile

- **API** (`apps/api/Dockerfile`): `python:3.12-slim` → cài requirements → copy `app`, `tests` → **chạy unit test với cổng coverage 85% ngay trong bước build** (dòng 15) → `uvicorn` cổng 8086. Một stage, chạy root, không health check trong image (có trong compose).
- **Web** (`apps/web/Dockerfile`): stage `node:22-alpine` chạy `npm install` (không phải `npm ci`), `npm test && npm run build`; stage `nginx:1.27-alpine` phục vụ `dist`. `VITE_API_URL` được nướng vào bundle lúc build (dòng 7-8) nên đổi địa chỉ API phải build lại.

### 6.2 Workflow `.github/workflows/ci.yml`

Kích hoạt: push lên `main`, tag `v*`, pull request vào `main`.

**Job 1 — `backend-unit-and-web-unit`**

| Bước | Lệnh | Nhận xét |
|---|---|---|
| Checkout, setup Python 3.12 (cache pip) | | |
| Layer 1 | `pip install -r requirements.txt`; `pytest tests/test_engine.py -v --cov=app/engine --cov-fail-under=85` | Chạy thật |
| Setup Node 22 (cache npm) | | |
| Layer 2 | `npm ci \|\| npm install`; `npm test`; `npm run typecheck`; `npm run build` | `\|\| npm install` che lỗi lockfile lệch; `build` đã gồm `tsc --noEmit` nên typecheck chạy hai lần |

**Job 2 — `fullstack-integration-stress-e2e`** (cần job 1; service container TimescaleDB cổng 5441)

| Bước | Lệnh | Nhận xét |
|---|---|---|
| Layer 3 | `pytest tests/test_integration.py -v` | **Cả 4 test tự skip**: `_require_timescale()` yêu cầu biến `STOCKPULSE_TEST_DB` (`tests/test_integration.py:17-20`), trong khi job chỉ đặt `DATABASE_URL`, `AUTO_SEED`, `JWT_SECRET` (`ci.yml:61-64`). pytest trả mã 0 khi mọi test bị skip nên bước vẫn xanh |
| Layer 4 | `pytest tests/test_stress.py -v` | **Cả 3 test tự skip**, cùng lý do (`tests/test_stress.py:15-18`) |
| Layer 5 | reseed DB, chạy `uvicorn` nền, build web với `VITE_API_URL`, `vite preview`, `npx playwright install chromium`, `npx playwright test` | Đây là lớp duy nhất trong CI thực sự chạm tới DB. Vòng chờ `curl` không fail nếu hết lượt; không tải log API/web lên khi lỗi |

Biến `STOCKPULSE_TEST_DB` chỉ xuất hiện đúng bốn dòng trong repo, đều là chỗ **đọc** nó trong hai file test. `Makefile:20-24` cũng không đặt biến này, nên `make test-integration` và `make test-stress` cũng skip toàn bộ. Kết quả "4/4 PASSED (24,19s)" và "3/3 PASSED (7,14s)" trong README chỉ có thể đạt được khi người chạy tự đặt biến bằng tay; quy trình tự động hiện không tái lập được điều đó.

Thiếu trong CI: lint, kiểm kiểu Python, quét phụ thuộc, build image Docker, lưu artifact (báo cáo Playwright, coverage), ma trận phiên bản. Không có bước CD.

### 6.3 Makefile

| Target | Lệnh | Ghi chú |
|---|---|---|
| `up` | `docker compose up --build -d` | Build chạy luôn unit test của cả hai image |
| `down` | `docker compose down -v` | **Xoá volume dữ liệu** |
| `logs` | `docker compose logs -f` | |
| `test-unit` | pytest engine + coverage ≥ 85% | Cần cài requirements trên máy |
| `test-web` | `npm test && npm run typecheck && npm run build` | |
| `test-integration`, `test-stress` | đặt `DATABASE_URL` rồi pytest | Skip toàn bộ vì thiếu `STOCKPULSE_TEST_DB`. Nếu đặt biến, test sẽ `TRUNCATE` mọi bảng tại `DATABASE_URL` (`db.py:463-480`) |
| `test-e2e` | `npx playwright test` | Không khởi động server, không reseed; chạy lần hai trên cùng DB sẽ fail vì PO-2026-0001 đã `RECEIVED` |
| `test-all` | chuỗi năm target trên | |

## 7. Cấu hình và biến môi trường

| Biến | Mặc định | Đọc ở đâu | Tác dụng |
|---|---|---|---|
| `DATABASE_URL` | `postgresql://stockpulse:stockpulse_dev@localhost:5441/stockpulse` | `app/db.py:17-21` | Chuỗi kết nối API; compose ghi đè trỏ tới service `timescaledb` |
| `AUTO_SEED` | `true` | `app/db.py:24-25` | Bật seed người dùng + dữ liệu demo khi bảng trống |
| `JWT_SECRET` | `stockpulse-v2-dev-jwt-secret-change-in-prod` (trong mã); `stockpulse-v2-dev-secret-change-in-production` (compose, `.env.example`) | `app/main.py:25-26`; `docker-compose.yml:31` | Khoá ký HS256. Hai giá trị mặc định khác nhau: token ký khi chạy bằng compose không dùng được với API chạy trần và ngược lại |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | `stockpulse`, `stockpulse_dev`, `stockpulse` | `docker-compose.yml:6-8`, `29` | Khởi tạo DB và dựng `DATABASE_URL` |
| `POSTGRES_PORT` | 5441 | `docker-compose.yml:10` | Cổng host của DB |
| `API_PORT` | 8086 | `docker-compose.yml:33` (ánh xạ cổng host); dòng 28 truyền vào container nhưng mã không đọc | Chỉ đổi cổng phía host |
| `WEB_PORT` | 5178 | `docker-compose.yml:51` | Cổng host của nginx |
| `VITE_API_URL` | `http://localhost:8086` (compose); `http://127.0.0.1:8086` (mã) | `docker-compose.yml:45`; `apps/web/src/lib/api.ts:181` | Địa chỉ API nướng vào bundle lúc build |
| `STOCKPULSE_TEST_DB` | không đặt | `tests/test_integration.py:18`; `tests/test_stress.py:16` | Cổng an toàn để chạy test có `TRUNCATE`; không được đặt ở đâu |
| `E2E_BASE_URL` | `http://127.0.0.1:5178` | `apps/web/playwright.config.ts:15` | Địa chỉ web cho Playwright |
| `CHROMIUM_EXECUTABLE_PATH` | `/usr/bin/chromium` | `apps/web/playwright.config.ts:4-5` | Dùng Chromium hệ thống nếu file tồn tại |
| `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD` | 1 | `Makefile:18`; `apps/web/Dockerfile:3`; `ci.yml:37` | Tránh tải trình duyệt khi cài npm |

## 8. Cách chạy cục bộ

Theo README: `cp .env.example .env && make up`, sau đó web ở `http://localhost:5178`, API ở `http://localhost:8086/docs`. Tôi không chạy lệnh này (không dùng Docker theo quy định nhiệm vụ).

Chạy không Docker cần: một TimescaleDB PG16 tại cổng 5441; `pip install -r apps/api/requirements.txt`; `uvicorn app.main:app --port 8086` trong `apps/api`; `npm ci && npm run dev` trong `apps/web`. Để chạy được lớp test 3 và 4 phải tự đặt thêm `STOCKPULSE_TEST_DB=1` cùng `DATABASE_URL` trỏ tới một DB **dùng riêng cho test**.
