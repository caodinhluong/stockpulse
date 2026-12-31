# 04 — Đánh giá và lộ trình nâng cấp StockPulse

> Phân tích tại commit `39a4d0e`, ngày 2026-12-26.
> Quy ước cột "Xác nhận": **Đã chạy** = tái hiện bằng cách chạy mã thật của dự án (script tạm ngoài repo; với `analytics.py` phần SQL DuckDB được thay bằng shim Python, vòng lặp nghiệp vụ là mã thật — xem báo cáo 03 mục 1). **Đọc mã** = kết luận từ việc đọc mã, chưa chạy. **Cần kiểm chứng** = còn nghi ngờ.

## 1. Đối chiếu "README tuyên bố ↔ mã thực tế"

| # | Tuyên bố (README / ADR / architecture.md) | Kết luận | Dẫn chứng |
|---|---|---|---|
| 1 | "production-grade" | KHÔNG CÓ | Secret mặc định cứng, tài khoản demo tự seed, không migration, không pool, không logging — xem mục 2 |
| 2 | `sales_daily` là hypertable TimescaleDB thật | ĐÚNG | `apps/api/app/db.py:76`; `/health` kiểm tra tại `apps/api/app/main.py:206-208` |
| 3 | Seed 12 SKU × 180 ngày = 2.160 dòng | ĐÚNG | `db.py:152-321`, `383-411` |
| 4 | Khoá chính ghép `(sku_id, sale_date)`, `ON CONFLICT (sku_id, sale_date)` (ADR-001) | MỘT PHẦN | Thực tế là `(sale_date, sku_id)`: `db.py:73`; `main.py:700` |
| 5 | "DuckDB queries Polars Arrow DataFrames zero-copy" / "Vectorized" | MỘT PHẦN | `con.register` có thật (`apps/api/app/engine/analytics.py:35-36`), nhưng dữ liệu vào là list dict từ psycopg (`main.py:141-147`) và kết quả được lặp bằng Python (`analytics.py:92`) |
| 6 | "30d/90d/180d velocities" | MỘT PHẦN | Chỉ 30d được dùng; `units_90d` tính rồi bỏ (`analytics.py:51`); "180d" là toàn bộ lịch sử, không có bộ lọc (`main.py:144-146`) |
| 7 | ABC: `A <= 80%`, `B <= 95%`, `C > 95%` | MỘT PHẦN | Mã xét tỷ trọng tích luỹ **trước** SKU (`analytics.py:95-100`); trên seed 2/12 SKU khác lớp so với quy tắc trong README |
| 8 | XYZ: `X < 0.25`, `Y < 0.55`, `Z >= 0.55` | ĐÚNG | `analytics.py:104-109` |
| 9 | Dead stock `>= 120` ngày tồn | MỘT PHẦN | Còn điều kiện `units_30d <= 15` và bị xếp sau hai trạng thái khác (`analytics.py:152-158`) |
| 10 | Holt-Winters cộng tính, chu kỳ 7, "damped trend" (φ = 0,94) | MỘT PHẦN | φ chỉ dùng khi ngoại suy (`apps/api/app/engine/forecast.py:46-51`); phần khớp là Holt-Winters thường cộng phép kẹp ±3% (`forecast.py:38-41`). α/β/γ/φ đúng như `docs/architecture.md:9` |
| 11 | Croston-SBA cho SKU có ≥ 35% ngày bán 0 | ĐÚNG | `forecast.py:57-80`, `94-95` |
| 12 | "real 14-day holdout backtest" báo WAPE và MAE | ĐÚNG | `forecast.py:98-112`; chỉ khi `n ≥ 42`; một điểm gốc; chọn mô hình có nhìn holdout (`forecast.py:94`) |
| 13 | "90% prediction bands (p10 / p50 / p90)" | MỘT PHẦN | Dải ±1,645σ là p5–p95; nhãn p10/p90 sai (`forecast.py:129-131`). Đo thực nghiệm: 91,5% nằm trong dải |
| 14 | Công thức SS và ROP với cả phương sai nhu cầu và lead time | ĐÚNG | `analytics.py:122-126`; z đúng với 98/95/90% |
| 15 | Simulator nhân hệ số `1.0x–2.5x`, không ghi DB | MỘT PHẦN | Không ghi DB: đúng (`apps/api/app/engine/simulator.py` là hàm thuần). Khoảng 1,0–2,5 chỉ là của thanh trượt UI (`apps/web/src/App.tsx:1000-1001`); API nhận 0,5–3,0 (`main.py:103-104`) |
| 16 | `POST /v1/po/optimize` "maximizes Gross Margin Protected per VND" | MỘT PHẦN | Là tham lam một lượt theo điểm ưu tiên (`analytics.py:229-267`); có phản ví dụ (mục 2, BUG-14) |
| 17 | PO được thực thi "under a strict CFO working-capital ceiling" | KHÔNG CÓ | Ngân sách chỉ là tham số của phép tính; commit bằng `items` bỏ qua hoàn toàn (`main.py:410-412`); duyệt không kiểm ngân sách (`main.py:546-553`) |
| 18 | commit/approve/receive/cancel dùng `ORDER BY id FOR UPDATE` và `po_code_seq` | ĐÚNG | `main.py:435`, `460`, `536`, `572`, `589`, `634`, `651` |
| 19 | "zero double-receipt inventory inflation", "zero deadlocks" | ĐÚNG về thiết kế (đọc mã); chưa chạy kiểm chứng | Phân tích ở báo cáo 02 mục 5; test tồn tại ở `apps/api/tests/test_stress.py` |
| 20 | PBKDF2-HMAC-SHA256 + JWT HS256 thuần Python | ĐÚNG | `apps/api/app/engine/auth.py:36-134` |
| 21 | RBAC ba cấp `VIEWER < PLANNER < SUPPLY_ADMIN` | ĐÚNG | `auth.py:14-33`; `main.py:112-128` và từng route |
| 22 | CSV "RFC 4180 formula-safe" | MỘT PHẦN | Chống công thức: đúng (`apps/api/app/engine/csv_export.py:6-21`). RFC 4180 quy định xuống dòng CRLF; mã dùng LF (`csv_export.py:47`, `67`) |
| 23 | "logs every governance action" | ĐÚNG với thao tác ghi | `main.py:315`, `507`, `554`, `617`, `672`, `718`. Đăng nhập và xuất dữ liệu không được ghi |
| 24 | "Full financial auditability via audit_logs + inventory_movements" (ADR-002) | MỘT PHẦN | `inventory_movements` chỉ được ghi, không có route đọc; không có số dư đầu; lệch khi trừ tồn bị chặn ở 0 (BUG-08) |
| 25 | SSE `/v1/events/stream` với broadcaster an toàn luồng | ĐÚNG | `apps/api/app/events.py:18-52`; `main.py:796-826` |
| 26 | Admin có "SKU creation" | MỘT PHẦN | Có API (`main.py:284-318`), không có giao diện |
| 27 | Lớp 1: "8/8 PASSED, 98% coverage" | Số test ĐÚNG (8); coverage không kiểm chứng được | Thiếu pytest/pytest-cov trên máy phân tích |
| 28 | Lớp 2: "3/3 PASSED, 0 TypeScript errors, bundle built cleanly" | ĐÚNG (đã chạy) | Vitest 3/3; `tsc --noEmit` mã thoát 0; `vite build` đạt, kèm cảnh báo chunk 1,31 MB |
| 29 | Lớp 3 và 4 "run cleanly against real TimescaleDB" qua `make`/CI | KHÔNG CÓ trong quy trình tự động | Toàn bộ 7 test tự skip vì `STOCKPULSE_TEST_DB` không được đặt (`apps/api/tests/test_integration.py:17-20`; `apps/api/tests/test_stress.py:15-18`; `Makefile:20-24`; `.github/workflows/ci.yml:61-64`) |
| 30 | Lớp 5: 3 kịch bản E2E | Số test ĐÚNG (3); chưa chạy | `apps/web/tests/stockpulse.e2e.ts` |
| 31 | "Sub-second OLAP recalculation" (ADR-001) | KHÔNG TÌM THẤY bằng chứng | Không có benchmark hay phép đo nào trong repo |
| 32 | "License: MIT" | KHÔNG CÓ file | Không có `LICENSE` trong repo |

## 2. Lỗi và rủi ro

### 2.1 Lỗi logic nghiệp vụ và thuật toán

| Mã | Mô tả | Vị trí | Kịch bản / hậu quả | Mức độ | Xác nhận | Hướng sửa |
|---|---|---|---|---|---|---|
| BUG-01 | SKU đã đặt đủ hàng vẫn được đề xuất thêm 1 MOQ mỗi lần tính | `analytics.py:144-145` | Điều kiện `days_of_supply <= lead + 10` chỉ nhìn on-hand; khi `raw_need = 0` nhánh `else moq` vẫn trả MOQ. Trên seed: lần tối ưu đầu (ngân sách 2.500 tr) đặt 2.103 tr; cộng on-order rồi tính lại → vẫn 6 dòng, 110,1 tr; lặp lại vô hạn. Trên UI, nút "Commit Optimized POs (6 SKUs)" còn nguyên sau khi vừa commit | Nghiêm trọng | Đã chạy | Chỉ đề xuất khi `raw_need > 0`; điều kiện kích hoạt dùng `net_position` |
| BUG-02 | Commit theo ngân sách không nguyên tử, không idempotent | `main.py:413-417` (tính, kết nối riêng) so với `433-437` (khoá) | Hai request `{"cash_budget_vnd": X}` đồng thời (hoặc một lần retry) cùng đọc trạng thái cũ → hai bộ PO giống nhau, on-order gấp đôi. Test stress chỉ phủ đường `items` (`test_stress.py:100-107`) | Cao | Đọc mã | Tính kế hoạch sau khi lấy khoá trong cùng transaction (hoặc advisory lock toàn cục cho thao tác lập kế hoạch); nhận `Idempotency-Key` |
| BUG-03 | Trần ngân sách và MOQ không được cưỡng chế khi commit | `main.py:410-412`, `446-455` | `{"items":[{"sku_id":1,"ordered_qty":1}]}` tạo PO 1 đơn vị dù MOQ 50; `ordered_qty` 10 triệu tạo PO 4.200 tỷ không bị chặn. Tổng chi phí thực không được so lại với ngân sách | Cao | Đọc mã | Kiểm MOQ/bội số và ngân sách dưới khoá; thêm cận trên cho `ordered_qty` |
| BUG-04 | Nhập doanh số: bản ghi bị ghi đè nhưng tồn bị trừ cộng dồn | `main.py:696-716`; UI mặc định bật trừ tồn tại `App.tsx:73`, `201-206` | Nhập 12 rồi nhập 5 cho cùng ngày: `sales_daily = 5`, on-hand giảm 17. Gửi lại cùng một batch: doanh số không đổi, tồn bị trừ lần hai | Cao | Đọc mã | Chọn một ngữ nghĩa: hoặc "tổng ngày" (trừ theo chênh lệch mới − cũ), hoặc "sự kiện bán" (cộng dồn cả hai, có khoá idempotent) |
| BUG-05 | SKU ngừng bán 30 ngày bị coi như bán bình thường | `analytics.py:117` | `units_30d = 0` → nhu cầu hiệu dụng = trung bình toàn lịch sử. SKU bán 5/ngày trong 150 ngày rồi dừng hẳn, tồn 300: `HEALTHY`, DoS 71,9. Cùng SKU bán thêm đúng 1 đơn vị: `DEAD_STOCK_TRAP`, DoS 157,9. Hàm không liên tục và đi ngược trực giác | Cao | Đã chạy | Bỏ nhánh `else`; phân biệt "không có lịch sử" với "30 ngày gần nhất bằng 0" |
| BUG-06 | Ngày thiếu bản ghi không được coi là bán 0 | `analytics.py:46-49` (AVG/STDDEV trên dòng tồn tại); `main.py:346-358` (chuỗi dự báo) | SKU mới có một bản ghi 50 đơn vị: avg = 50/ngày, CV = 0 → lớp X, nhu cầu hiệu dụng 23,42, `STOCKOUT_IMMINENT`, đề xuất 810 đơn vị. Chuỗi có mùa vụ tuần (5 ngày thường, 20 cuối tuần) bị thiếu mọi dòng thứ Tư: dự báo mất hẳn hình dạng tuần (13–16 mọi ngày thay vì 5/20) | Cao | Đã chạy | Lấp 0 theo lịch từ ngày bán đầu tiên (hoặc `created_at`) tới ngày tham chiếu trước khi tính |
| BUG-07 | Ngày bán không được kiểm tra; một dòng ngày tương lai làm lệch toàn bộ | `main.py:93`; `analytics.py:40-42`, `50` | PLANNER nhập một dòng `sale_date` = hôm nay + 400 ngày cho một SKU bất kỳ: `MAX(sale_date)` toàn cục dịch đi, `units_30d` của **mọi** SKU khác về 0 (SKU-EL-001: 1.015 → 0), tổng đề xuất PO 2.103 tr → 1.951 tr, số SKU sắp hết hàng 5 → 4. Kết hợp BUG-05 che bớt hậu quả; sửa BUG-05 mà không sửa lỗi này sẽ làm mọi nhu cầu giảm còn 45% | Cao | Đã chạy | Từ chối `sale_date` > hôm nay (và quá xa trong quá khứ); neo cửa sổ theo ngày tham chiếu, không theo `MAX` |
| BUG-08 | Sổ biến động kho không khớp tồn | `main.py:707` so với `713-715`; `main.py:599`, `656`; `main.py:292-314`; `db.py:354-377` | Tồn 5, nhập bán 12 có trừ tồn → on-hand = 0 nhưng sổ ghi −12. Seed và SKU mới không có bút toán số dư đầu. `GREATEST(0, on_order − qty)` che sai lệch on-order. Tổng sổ ≠ tồn và không có cách phát hiện | Trung bình | Đọc mã | Bỏ clamp, để CHECK của DB báo lỗi (trả 409); ghi bút toán `OPENING_BALANCE`; thêm phép đối soát |
| BUG-09 | Nhãn phân vị sai | `forecast.py:129-131`; `apps/web/src/components/ForecastChart.tsx:71`, `79` | Hai cận được gọi `p10`/`p90` nhưng là p5/p95 (z = 1,645). Rolling-origin trên seed: 4,2% dưới cận dưới, 4,3% trên cận trên. Ai dùng `p90` làm mức tồn cho 90% phục vụ sẽ thực tế nhận ~95% | Trung bình | Đã chạy | Đổi z thành 1,2816 hoặc đổi tên trường thành `p05`/`p95`; sửa README |
| BUG-10 | Phần dư Croston sai định nghĩa | `forecast.py:71-77` | Phần dư = cỡ lô − tốc độ/ngày, chỉ ở ngày có bán. Ví dụ 12 điểm: σ = 2,40 so với RMSE theo ngày 1,38. Dải dự báo cho SKU ngắt quãng phủ 98,9% trên seed (danh nghĩa 90%) | Trung bình | Đã chạy | Tính phần dư mỗi ngày (kể cả ngày 0), hoặc dựng dải từ phân phối tổng nhu cầu trong kỳ |
| BUG-11 | Chỉ số backtest gây hiểu lầm | `forecast.py:98-101`, `112`; `ForecastChart.tsx:162` | `wape_pct = 0.0` khi tổng thực tế của holdout bằng 0 (ví dụ: MAE 4,0 nhưng WAPE 0,0%) và khi backtest không chạy. `backtest_days` trả 1 (n = 8) hoặc 4 (n = 20) dù không có backtest nào; UI luôn in "14d Backtest". WAPE theo ngày của SKU Croston lên tới 712% | Trung bình | Đã chạy | Trả `null` khi không tính được; `backtest_days = 0` khi không chạy; với SKU ngắt quãng đánh giá trên tổng kỳ hoặc dùng MASE |
| BUG-12 | Mô phỏng sốc không trả về hiện trạng tại hệ số 1,0×/1,0× | `simulator.py:36-38` | `σ_D` được dựng lại bằng `CV × D_hiệu_dụng` thay vì dùng σ gốc; lead time bị làm tròn 1 chữ số. Trên seed: tổng safety stock 536 → 542 (+6) dù không có sốc | Trung bình | Đã chạy | Trả `std_daily_demand` từ analytics và nhân hệ số trên giá trị đó; dùng chung một hàm tính cho cả hai nơi (DEBT-05) |
| BUG-13 | Biên ABC khác tài liệu; tổng doanh thu 0 → mọi SKU lớp A | `analytics.py:74`, `95-100` | SKU-AC-005 (tích luỹ 83,7%) là A, SKU-AC-008 (97,3%) là B. Catalogue chưa có doanh số: `total_rev` bị ép thành 1,0, tỷ trọng luôn 0 → cả ba SKU thử nghiệm đều `AZ`, nhận z = 2,05 | Trung bình | Đã chạy | Chọn một quy tắc và ghi vào cả mã lẫn tài liệu; SKU doanh thu 0 gán thẳng C |
| BUG-14 | Bộ "tối ưu" tham lam cho kết quả kém phương án khả thi khác | `analytics.py:235-267` | Phản ví dụ ngân sách 100 tr: tham lam chi 60 tr, margin 15 tr; phương án khác chi 100 tr, margin 23,5 tr. Trên seed ngân sách 500 tr: dồn 378 tr cho một SKU, hoãn hai SKU lớp A đang sắp hết hàng, vẫn mua một SKU lớp C trạng thái `HEALTHY` | Trung bình | Đã chạy | Đổi tên thành "phân bổ theo ưu tiên" hoặc giải knapsack theo lô (Đợt 3) |
| BUG-15 | `STOCKOUT_IMMINENT` bỏ qua hàng đang về | `analytics.py:132`, `153` | SKU có on-order rất lớn vẫn `STOCKOUT_IMMINENT` và (do BUG-01) vẫn được đề xuất mua. Không có ngày giao dự kiến để phán đoán | Trung bình | Đã chạy | Thêm `expected_arrival_date` cho PO; tính ngày hết hàng so với ngày hàng về sớm nhất |
| BUG-16 | Chọn mô hình có nhìn dữ liệu holdout | `forecast.py:94` | Chuỗi có 30% ngày 0 trong tập huấn luyện, 40% trên toàn chuỗi → backtest dùng Croston thay vì Holt-Winters. Rò nhẹ, không ảnh hưởng bước khớp | Thấp | Đã chạy | Tính `zero_ratio` riêng trên tập huấn luyện cho backtest |
| BUG-17 | Kế hoạch hiển thị khác kế hoạch được commit | `apps/web/src/lib/api.ts:275-280`; `main.py:413-417` | UI chỉ gửi lại con số ngân sách; server tối ưu lại trên dữ liệu lúc commit. Người dùng bấm duyệt danh sách A, hệ thống tạo danh sách B nếu có sự kiện xen giữa | Thấp | Đọc mã | UI gửi `items` của kế hoạch đang hiển thị; server kiểm tra lại tính hợp lệ |

### 2.2 Lỗi kỹ thuật

| Mã | Mô tả | Vị trí | Kịch bản / hậu quả | Mức độ | Xác nhận | Hướng sửa |
|---|---|---|---|---|---|---|
| BUG-18 | Token chứa ký tự ngoài ASCII gây lỗi 500 | `auth.py:110-113` (nằm ngoài `try`) | `verify_jwt("é.b.cccc", secret)` ném `UnicodeEncodeError`. Qua HTTP: `GET /v1/overview?token=%C3%A9.b.cccc` không cần đăng nhập → 500 thay vì 401 | Thấp | Đã chạy ở mức hàm; đường HTTP là đọc mã | Bọc toàn bộ thân hàm trong `try`, hoặc `encode("utf-8")` |
| BUG-19 | Tạo SKU trùng mã đồng thời → 500 | `main.py:289-314` | Kiểm tra tồn tại rồi INSERT không khoá; hai request cùng mã vượt qua kiểm tra, request sau dính `UniqueViolation` không được bắt | Thấp | Đọc mã | Bắt `psycopg.errors.UniqueViolation` → 409, hoặc `ON CONFLICT DO NOTHING RETURNING` |
| BUG-20 | Số nguyên không có cận trên → lỗi DB thành 500 | `main.py:68-73`, `82`, `94` | `units_sold` hoặc `ordered_qty` vượt 2.147.483.647 (cột INT) | Thấp | Đọc mã | Thêm `le=` vào `Field` |
| BUG-21 | DB trống thì API phân tích lỗi; `AUTO_SEED=false` thì không ai đăng nhập được | `analytics.py:30-36`; `db.py:324-326` | `pl.DataFrame([])` không có cột; câu SQL tham chiếu `sale_date` nhiều khả năng lỗi → `/v1/overview` 500. Không có endpoint tạo người dùng nên DB không seed là DB không dùng được | Trung bình | Vế đầu: cần kiểm chứng; vế sau: đọc mã | Khai báo schema tường minh cho DataFrame; thêm lệnh tạo admin đầu tiên |
| BUG-22 | SSE bị đóng/mở lại mỗi lần đổi ngân sách hoặc bộ lọc | `App.tsx:94-127`, `144-170` | `refreshAll` đổi định danh khi `budgetM`/`cellFilter` đổi → effect `EventSource` chạy lại. Kéo thanh trượt 100 → 2.500 (bước 50) tạo tới 48 lần kết nối lại và 48 × 3–4 request, trong đó 2 request mỗi lượt khiến server nạp toàn bộ doanh số | Trung bình | Đọc mã | Giữ `refreshAll` trong `useRef`; debounce thanh trượt; tách tối ưu khỏi `refreshAll` |
| BUG-23 | Hết hạn token không đưa người dùng về màn đăng nhập | `api.ts:225`; `App.tsx:120-126` | 401 chỉ xoá `localStorage`; state `session` giữ nguyên → màn hình chính kèm banner lỗi cho tới khi tải lại trang | Thấp | Đọc mã | Phát sự kiện/callback để `setSession(null)` |
| BUG-24 | Ngày "hôm nay" phía client theo UTC | `App.tsx:52-54` | Tại Việt Nam trước 07:00, doanh số nhập từ UI ghi vào ngày hôm trước và ghi đè số của ngày đó | Thấp | Đọc mã | Dùng ngày địa phương, hoặc để server quyết định ngày kinh doanh |
| BUG-25 | Nhãn giao diện sai ngữ cảnh | `ForecastChart.tsx:63`, `88`, `159`, `171`; `App.tsx:572`, `1045`, `1051`, `1060`, `1085-1086` | "30-Day" khi đang xem 14/60 ngày; Y ghi "Seasonal"; dấu `+` cứng trước giá trị có thể âm | Thấp | Đọc mã | Lấy từ `horizon_days`, `backtest_days`; định dạng số có dấu |

### 2.3 Bảo mật

| Mã | Mô tả | Vị trí | Hậu quả | Mức độ | Xác nhận | Hướng sửa |
|---|---|---|---|---|---|---|
| SEC-01 | Khoá ký JWT có giá trị mặc định công khai | `main.py:25-26`; `docker-compose.yml:31`; `.env.example:8` | Triển khai không đặt `JWT_SECRET` → bất kỳ ai đọc repo ký được token `SUPPLY_ADMIN` có hạn tuỳ ý | Nghiêm trọng (khi mở ra mạng) | Đọc mã | Không có mặc định; từ chối khởi động nếu thiếu hoặc ngắn hơn 32 byte |
| SEC-02 | Tài khoản demo mật khẩu công khai được seed mặc định và nhúng trong bundle | `db.py:24-25`, `330-341`; `apps/web/src/components/AuthGate.tsx:9-38` | `admin@stockpulse.dev` / mật khẩu trong README đăng nhập được ở mọi bản triển khai mặc định; form điền sẵn | Cao | Đọc mã | `AUTO_SEED` mặc định `false`; nút demo chỉ hiển thị khi build với cờ demo |
| SEC-03 | Token được chấp nhận qua query string ở mọi route | `main.py:117-118`; `api.ts:207-209` | Token 12 giờ nằm trong access log, lịch sử trình duyệt | Trung bình | Đọc mã | Vé SSE ngắn hạn dùng một lần; chỉ route SSE nhận vé |
| SEC-04 | Không giới hạn tốc độ đăng nhập; PBKDF2 10.000 vòng | `main.py:225-251`; `auth.py:12` | Dò mật khẩu trực tuyến không bị cản; băm chỉ 7,7 ms nên dò ngoại tuyến cũng rẻ nếu lộ bảng `users`; thời gian phản hồi phân biệt email có/không tồn tại | Trung bình | Đo thời gian băm: đã chạy; còn lại đọc mã | Giới hạn theo IP + email; nâng số vòng (định dạng hash đã hỗ trợ nâng dần); băm giả khi không có user |
| SEC-05 | CORS `*` kèm `allow_credentials=True` | `main.py:45-51` | Mọi origin gọi được API bằng token đánh cắp; cấu hình sai chuẩn | Trung bình | Đọc mã | Danh sách origin từ biến môi trường |
| SEC-06 | Token không thu hồi được; role nằm trong token | `auth.py:71-92`; `main.py:120-128` | Hạ quyền/khoá người dùng không có hiệu lực trong 12 giờ; cũng không có chức năng quản lý người dùng | Thấp | Đọc mã | Token ngắn + refresh, hoặc tra `users` mỗi request |
| SEC-07 | Bề mặt và đóng gói | `main.py:200-222`; `apps/api/Dockerfile`; `docker-compose.yml:3` | `/health`, `/docs` công khai; image chạy root kèm test và pytest; tag DB `latest-pg16` không tái lập được | Thấp | Đọc mã | Tách requirements; `USER` không đặc quyền; ghim tag |

### 2.4 Kiểm thử và CI

| Mã | Mô tả | Vị trí | Hậu quả | Mức độ | Xác nhận | Hướng sửa |
|---|---|---|---|---|---|---|
| TEST-01 | Lớp 3 và 4 tự skip trong CI và trong `make` | `test_integration.py:17-20`; `test_stress.py:15-18`; `Makefile:20-24`; `ci.yml:61-64`, `78-84` | 7 test bảo vệ vòng đời PO, RBAC qua HTTP, chống nhận trùng không hề chạy tự động; CI xanh không nói lên điều gì về các phần này | Cao | Đọc mã (biến chỉ xuất hiện ở 4 dòng đọc) | Đặt `STOCKPULSE_TEST_DB=1` trong job và Makefile; fail nếu số test skip > 0 |
| TEST-02 | Test có `TRUNCATE` chạy trên bất kỳ `DATABASE_URL` nào | `db.py:463-480` | Đặt nhầm biến trỏ vào DB có dữ liệu thật → mất sạch | Trung bình | Đọc mã | Yêu cầu tên DB kết thúc bằng `_test`; dùng schema/DB riêng cho test |
| TEST-03 | E2E phụ thuộc thứ tự và trạng thái DB mới | `stockpulse.e2e.ts:3`, `49-56`, `78-82`; `Makefile:26-27` | Chạy lần hai trên cùng DB thất bại; `make test-e2e` không tự dựng môi trường | Thấp | Đọc mã | Reseed trong `globalSetup`; `webServer` trong cấu hình Playwright |
| TEST-04 | Khẳng định lỏng, không có test hồi quy số học | `test_engine.py:104-105`, `143-146` | Mọi lỗi BUG-01…BUG-16 lọt qua bộ test hiện tại; một test còn khoá cứng hành vi sai (`backtest_days == 1`, `test_engine.py:69`) | Trung bình | Đã chạy (các test vẫn đạt trong khi lỗi tồn tại) | Thêm test giá trị vàng tính tay và test tính chất (ví dụ: sốc 1,0× phải bằng hiện trạng) |

## 3. Nợ kỹ thuật

| Mã | Nợ | Số liệu | Vị trí |
|---|---|---|---|
| DEBT-01 | Một file backend gánh bốn tầng | `main.py` 826 dòng: 8 DTO, 19 route, 39 lời gọi `conn.execute(` với SQL viết liền trong handler | `apps/api/app/main.py` |
| DEBT-02 | Một component React chứa toàn bộ ứng dụng | `App.tsx` 1.129 dòng, 22 `useState`, 4 tab render nội tuyến, 7 handler bất đồng bộ cùng một khuôn try/catch/finally (`App.tsx:195-322`) | `apps/web/src/App.tsx` |
| DEBT-03 | Không có migration | DDL 91 dòng chạy `IF NOT EXISTS` mỗi lần khởi động; không thể thêm cột cho DB đã tồn tại | `db.py:41-149` |
| DEBT-04 | Không pool, không cache, nạp toàn bộ lịch sử mỗi request | 6 route gọi `_load_all_analytics()` (`main.py:272`, `324`, `340`, `384`, `414`, `759`); một lần `refreshAll` phía client kích hoạt 2 lần nạp toàn bộ; route dự báo mở 2 kết nối | `main.py:141-147`; `db.py:28-38` |
| DEBT-05 | Trùng lặp logic tính tồn | Khoảng 30 dòng công thức SS/ROP/DoS/đề xuất/phân loại rủi ro được chép giữa hai file, đã lệch nhau (BUG-12) | `analytics.py:114-160` ↔ `simulator.py:35-63` |
| DEBT-06 | Tham số nghiệp vụ cứng trong mã | Hơn 25 hằng số: 0,80/0,95; 0,25/0,55; 0,45/0,55; 30; 10; 120; 15; 180; 2,05/1,65/1,28; 3,0/1,8; 1,5/1,15/0,85; α/β/γ/φ; ±3%; 0,35; 14/42; 1,645; 0,06 | `analytics.py`, `forecast.py` |
| DEBT-07 | Công nghệ khai báo nhiều hơn mức sử dụng | TimescaleDB: 1 lời gọi `create_hypertable`. Polars: 2 biểu thức. 3 cột SQL chết (`days_observed`, `total_units_180d`, `units_90d`) | `db.py:76`; `analytics.py:46-51`, `75-84` |
| DEBT-08 | Bundle frontend lớn | JS 1.313,77 kB (gzip 427,55 kB) do `import * as echarts` | `ForecastChart.tsx:2` |
| DEBT-09 | Tài liệu lệch mã | `docs/architecture.md` chưa có phần PO/RBAC/SSE/simulator; ADR-001 ghi sai thứ tự khoá chính; README còn nhiều chỗ ở mục 1; không có file `LICENSE` | `docs/`, `README.md` |
| DEBT-10 | Mô hình dữ liệu thiếu chuẩn hoá | Nhà cung cấp là chuỗi lặp lại trên `skus` và `purchase_orders`; người dùng tham chiếu bằng email dạng text ở 4 bảng; doanh số không lưu giá | `db.py:58`, `82`, `87-88`, `115`, `122` |
| DEBT-11 | SSE gắn với một tiến trình | Trạng thái subscriber trong bộ nhớ; chạy 2 worker là mất sự kiện | `events.py:13-16` |
| DEBT-12 | Thiếu công cụ chất lượng và vận hành | Không linter/formatter, không kiểm kiểu Python, không `.dockerignore`, không logging có cấu trúc, không metrics; phụ thuộc test lẫn trong image runtime | cây thư mục; `requirements.txt:8-10` |
| DEBT-13 | API thiếu hợp đồng | Không `response_model`; xác thực không khai báo trong OpenAPI; kiểu TypeScript viết tay 180 dòng dễ lệch | `main.py`; `apps/web/src/lib/api.ts:1-180` |

## 4. Lộ trình nâng cấp

Độ lớn: **S** ≤ 0,5 ngày; **M** 1–3 ngày; **L** > 3 ngày.

### Đợt 1 — Sửa đúng và an toàn

> **Tình trạng 2026-12-30:** xong 1.1 đến 1.5 và 1.7, phần lớn 1.8. Xem [kết quả đợt 1](05-ket-qua-nang-cap-dot-1.md).
>
> **Tình trạng 2026-12-31:** xong nốt 1.6, 1.9 và BUG-25. Xem [kết quả đợt 2](06-ket-qua-nang-cap-dot-2.md).

| # | Hạng mục | Mục tiêu | File ảnh hưởng | Cách làm tóm tắt | Tiêu chí hoàn thành | Độ lớn | Phụ thuộc |
|---|---|---|---|---|---|---|---|
| 1.1 | Bật thật lớp test 3–4 | CI và `make` thực sự chạy 7 test DB | `.github/workflows/ci.yml`, `Makefile`, hai file test | Đặt `STOCKPULSE_TEST_DB=1`; thêm bước kiểm "0 skipped"; yêu cầu tên DB test | Log CI hiển thị `4 passed` và `3 passed`, không dòng `skipped`; đặt sai tên DB thì test từ chối chạy | S | — |
| 1.2 | Sửa logic đề xuất đặt hàng (BUG-01, 05, 15) | Không đề xuất khi đã phủ đủ; SKU ngừng bán không bị coi là bán đều | `analytics.py`, `simulator.py`, `test_engine.py` | Trích một hàm `compute_replenishment(...)` dùng chung; chỉ đề xuất khi `raw_need > 0`; bỏ nhánh `else avg`; trả thêm `std_daily_demand` | Test mới: áp kế hoạch vào on-order rồi tối ưu lại → 0 dòng; SKU 30 ngày không bán → nhu cầu = 0,45·avg; sốc 1,0×/1,0× → mọi delta = 0 (đóng luôn BUG-12) | M | — |
| 1.3 | Chuẩn hoá chuỗi thời gian (BUG-06, 07) | Mọi phép tính chạy trên chuỗi ngày liên tục, cửa sổ rõ ràng | `main.py`, `analytics.py`, `forecast.py` | Từ chối `sale_date` tương lai; lấp 0 theo lịch; lọc đúng 180 ngày tính từ ngày tham chiếu; xoá cột chết | Test: SKU một bản ghi 50 → avg ≈ 50/số ngày từ khi tạo; dòng ngày tương lai → 422; chuỗi thiếu ngày giữ được mùa vụ tuần | M | 1.2 |
| 1.4 | Commit an toàn (BUG-02, 03, 17) | Một lần bấm tạo đúng một bộ PO, đúng thứ người dùng đã thấy, trong ngân sách | `main.py`, `apps/web/src/lib/api.ts`, `App.tsx`, `db.py` | UI gửi `items` + `cash_budget_vnd`; server kiểm MOQ và tổng chi dưới khoá; bảng `idempotency_keys` hoặc cột duy nhất trên PO | Test stress mới: 10 request commit cùng khoá idempotent → 1 bộ PO; vượt ngân sách → 422; dưới MOQ → 422 | M | 1.1 |
| 1.5 | Nhập doanh số đúng ngữ nghĩa và sổ kho khớp tồn (BUG-04, 08) | Gửi lại không làm sai tồn; sổ dựng lại được tồn | `main.py`, `db.py` | Trừ tồn theo chênh lệch (mới − cũ); bỏ `GREATEST`, trả 409 khi không đủ tồn; bút toán số dư đầu cho seed và SKU mới | Test: gửi cùng batch 2 lần → tồn giảm 1 lần; với mọi SKU `on_hand = Σ delta_on_hand` | M | 1.1 |
| 1.6 | Sửa khoảng dự báo và chỉ số (BUG-09, 10, 11, 16) | Tên phân vị đúng với ý nghĩa; không có số 0 giả | `forecast.py`, `ForecastChart.tsx`, `api.ts`, `README.md` | z = 1,2816 cho p10/p90 (hoặc đổi tên); phần dư Croston theo ngày; `null` khi không tính được; `zero_ratio` trên tập huấn luyện | Test rolling-origin trên chuỗi tổng hợp: độ phủ dải nằm trong 80% ± 5 điểm; holdout toàn 0 → `wape_pct` là `null` | S | — |
| 1.7 | Bảo mật tối thiểu (SEC-01…05, BUG-18) | Bản triển khai mặc định không còn cửa mở sẵn | `main.py`, `auth.py`, `db.py`, `docker-compose.yml`, `.env.example`, `AuthGate.tsx` | Bắt buộc `JWT_SECRET`; `AUTO_SEED=false` mặc định; nút demo sau cờ build; origin CORS từ env; vé SSE ngắn hạn; giới hạn đăng nhập; nâng vòng PBKDF2; bọc `try` | Khởi động thiếu secret → thoát có thông báo; token rác → luôn 401; đăng nhập sai liên tiếp → 429 | M | — |
| 1.8 | Dọn lỗi nhỏ (BUG-13, 19, 20, 21, 22, 23, 24, 25) | Hết lỗi 500 có thể tránh; UI nhất quán | `main.py`, `analytics.py`, `App.tsx`, `ForecastChart.tsx`, `api.ts` | Theo cột "Hướng sửa" ở mục 2 | Mỗi lỗi có một test hoặc một bước kiểm thủ công ghi trong PR | M | 1.2, 1.3 |
| 1.9 | Đồng bộ tài liệu | README/ADR nói đúng những gì mã làm | `README.md`, `docs/` | Sửa 17 dòng chưa đạt "ĐÚNG" ở mục 1 (12 dòng MỘT PHẦN, 5 dòng KHÔNG CÓ); thêm `LICENSE` | Rà lại bảng mục 1: không còn dòng nào khác "ĐÚNG" | S | 1.1–1.8 |

### Đợt 2 — Hoàn thiện nghiệp vụ và kiến trúc

> **Tình trạng 2026-12-31:** xong 2.3 và 2.4; 2.2 còn bảng nhà cung cấp; 2.1 đã có migration và tách ba nhóm API; 2.7 đã tách tab đơn hàng và sổ kho. Xem [kết quả đợt 3](07-ket-qua-nang-cap-dot-3.md).

| # | Hạng mục | Mục tiêu | File ảnh hưởng | Cách làm tóm tắt | Tiêu chí hoàn thành | Độ lớn | Phụ thuộc |
|---|---|---|---|---|---|---|---|
| 2.1 | Tách tầng backend + pool + migration | Mã thay đổi được mà không sợ vỡ | `app/main.py` → `app/routers/`, `app/services/`, `app/repositories/`; `db.py`; thêm thư mục migration | `APIRouter` theo nhóm; `Depends` cho auth và kết nối; pool kết nối; công cụ migration với bản baseline từ `SCHEMA_DDL`; `response_model` cho mọi route | Không file nào > 300 dòng; `/docs` có nút Authorize; khởi động trên DB cũ tự nâng schema; test hiện có vẫn đạt | L | Đợt 1 |
| 2.2 | Mô hình PO đầy đủ | Phản ánh giao hàng thực tế | `db.py`/migration, service PO, tab PO | Bảng `suppliers` (lead time, MOQ, điều khoản); `expected_arrival_date`; `received_qty` theo dòng + trạng thái `PARTIALLY_RECEIVED`; `REJECTED` kèm lý do; lưu `received_by`, `cancelled_by` | Nhận 2 đợt một PO → tồn và on-order đúng sau mỗi đợt; trạng thái sắp hết hàng tính tới ngày hàng về | L | 2.1 |
| 2.3 | Ngân sách là thực thể | "Trần CFO" có thật | migration, service PO, tab Optimizer | Bảng `budget_periods(kỳ, hạn mức)`; duyệt PO kiểm `Σ PO đã duyệt trong kỳ + PO này ≤ hạn mức` dưới khoá dòng ngân sách | Test đồng thời: hai lệnh duyệt cùng vượt hạn mức → đúng một lệnh thành công | M | 2.1 |
| 2.4 | Sổ kho là nguồn sự thật | Kiểm toán được tồn kho | migration, service kho, route mới | `GET /v1/skus/{id}/movements`; điều chỉnh kho có lý do; CHECK cho `movement_type`; job/route đối soát | Route đối soát trả 0 sai lệch sau toàn bộ bộ test tích hợp | M | 1.5, 2.1 |
| 2.5 | Dùng TimescaleDB đúng nghĩa và bỏ nạp toàn bộ | Thời gian phản hồi không phụ thuộc độ dài lịch sử | `analytics.py`, migration, `main.py` | Tổng hợp bằng SQL với `time_bucket_gapfill`; continuous aggregate theo tuần; bảng snapshot chỉ số SKU làm mới khi có sự kiện ghi; cân nhắc bỏ Polars/DuckDB hoặc giữ cho đường phân tích lô | Sinh 500 SKU × 730 ngày: `/v1/overview` p95 dưới ngưỡng đo trước/sau được ghi lại; kết quả số trùng bản cũ trên seed | L | 1.3, 2.1 |
| 2.6 | Nối dự báo vào bổ sung hàng | Quyết định đặt hàng dùng dự báo và sai số dự báo | `analytics.py`, `forecast.py`, migration (`forecast_runs`) | Nhu cầu trong lead time = tổng dự báo; σ lấy từ sai số dự báo tổng theo kỳ; lưu mỗi lần chạy để so sánh sau | Với SKU có xu hướng tăng trên seed, ROP mới > ROP cũ; test hồi quy cho SKU phẳng cho kết quả tương đương | L | 1.3, 1.6 |
| 2.7 | Tách frontend | Sửa một tab không ảnh hưởng tab khác | `App.tsx` → `features/forecast`, `optimizer`, `orders`, `simulator`; `hooks/` | Mỗi tab một component + hook dữ liệu; hook `useEventStream` độc lập; debounce; ECharts import theo module + lazy; sinh kiểu từ OpenAPI | `App.tsx` < 150 dòng; bundle chính < 300 kB gzip; kéo thanh ngân sách không tạo kết nối SSE mới (kiểm bằng tab Network) | L | 2.1 |
| 2.8 | Quản lý người dùng và phân tách nhiệm vụ | Vận hành được ngoài demo | migration, router `users`, service PO | CRUD người dùng, đổi mật khẩu, khoá; người duyệt ≠ người tạo; audit đăng nhập | Test: tự duyệt PO của mình → 403; người bị khoá mất quyền ngay | M | 2.1 |
| 2.9 | Quan sát và chất lượng | Biết hệ thống đang làm gì | toàn repo | Log JSON có request ID; ruff + mypy + ESLint trong CI; tách requirements runtime/dev; `.dockerignore`; image không chạy root; ghim tag DB | CI có job lint; `docker run` image API không có pytest | M | 2.1 |

### Đợt 3 — Tính năng nâng tầm

| # | Hạng mục | Mục tiêu | File ảnh hưởng | Cách làm tóm tắt | Tiêu chí hoàn thành | Độ lớn | Phụ thuộc |
|---|---|---|---|---|---|---|---|
| 3.1 | Bộ dự báo có kiểm định | Chọn mô hình bằng số liệu, không bằng ngưỡng cứng | `forecast.py` → gói `forecasting/` | Ước lượng α/β/γ/φ bằng tối thiểu hoá sai số; ETS damped đúng chuẩn; thêm seasonal-naive, SES, TSB; rolling-origin; chọn theo MASE; khoảng dự báo từ phân vị thực nghiệm; test đối chiếu với một thư viện tham chiếu ở môi trường dev | Báo cáo backtest theo SKU; MASE < 1 trên ≥ 80% SKU seed; độ phủ dải đạt danh nghĩa ± 5 điểm | L | 1.6, 2.6 |
| 3.2 | Tối ưu PO chính xác | Tuyên bố "tối ưu" trở thành sự thật | `analytics.py` → `optimizer/` | Knapsack theo lô (quy hoạch động hoặc MILP) với mục tiêu là margin kỳ vọng bị mất nếu thiếu hàng; ràng buộc theo nhà cung cấp (giá trị đơn tối thiểu); báo khoảng cách so với tham lam | Phản ví dụ BUG-14 cho 23,5 tr; trên seed, lời giải ≥ tham lam ở mọi mức ngân sách 100–2.500 tr | L | 1.2, 2.2 |
| 3.3 | Mô phỏng Monte Carlo theo thời gian | Trả lời "xác suất hết hàng trong 60 ngày là bao nhiêu" | `simulator.py` → `simulation/`; tab Simulator | Mô phỏng từng ngày: nhu cầu lấy mẫu từ phân phối dự báo, lead time ngẫu nhiên, PO đang về bị trễ theo kịch bản, chính sách (ROP, order-up-to); kịch bản theo từng nhà cung cấp; kết quả: fill rate, số ngày hết hàng, vốn lưu động theo thời gian | Với seed cố định cho kết quả lặp lại; kịch bản 1,0× cho fill rate khớp mức phục vụ mục tiêu trong sai số định trước | L | 2.2, 2.6 |
| 3.4 | Tự động hoá vận hành | Hệ thống chủ động | worker mới, migration | Job hằng đêm: tính lại, lưu snapshot, sinh cảnh báo; nhập doanh số bằng CSV/webhook có khoá idempotent; thông báo khi SKU đổi trạng thái | Job chạy theo lịch trong compose; nhập cùng file hai lần không đổi dữ liệu | L | 2.1, 2.5 |
| 3.5 | Chính sách tồn kho theo chi phí | Mức phục vụ có cơ sở kinh tế | `analytics.py`, cấu hình | Tham số hoá chính sách theo ô ABC-XYZ (bảng cấu hình thay hằng số); fill rate thay cho cycle service level; chi phí lưu kho, EOQ | Đổi cấu hình không cần sửa mã; giao diện hiển thị đánh đổi mức phục vụ ↔ vốn tồn | M | 2.6 |
| 3.6 | Đa kho | Mở rộng mô hình miền | migration lớn, toàn bộ service | Tồn theo (SKU, kho); điều chuyển; phân tích theo kho và tổng | Một bộ test vòng đời điều chuyển giữa hai kho | L | 2.2, 2.4 |

## 5. Năm việc nên làm đầu tiên

1. **Hạng mục 1.1 — bật thật test tích hợp và stress trong CI.** Chi phí vài dòng cấu hình, nhưng là điều kiện để mọi thay đổi phía sau có lưới an toàn. Hiện tại phần giá trị nhất của dự án (vòng đời PO có khoá dòng) không được kiểm chứng tự động, trái với điều README khẳng định.
2. **Hạng mục 1.2 — sửa logic đề xuất đặt hàng (BUG-01, BUG-05, BUG-15).** Đây là lỗi nhìn thấy ngay khi demo: commit xong, hệ thống lại đề xuất mua tiếp đúng những SKU đó. Việc trích hàm dùng chung cũng xoá luôn lỗi mô phỏng (BUG-12) và nợ trùng lặp (DEBT-05).
3. **Hạng mục 1.3 — chuẩn hoá chuỗi thời gian (BUG-06, BUG-07).** Mọi con số của hệ thống (ABC, XYZ, SS, ROP, dự báo) đều sai khi dữ liệu không phải là chuỗi ngày liên tục hoàn hảo như seed; dữ liệu thật không bao giờ như vậy. Phải làm sau 1.2 vì hai lỗi BUG-05 và BUG-07 đang che nhau.
4. **Hạng mục 1.4 và 1.5 — an toàn ghi (BUG-02, 03, 04, 08).** Dự án tự định vị ở tính đúng đắn giao dịch; hai đường ghi phổ biến nhất (commit theo ngân sách, nhập doanh số có trừ tồn) lại là hai đường không idempotent.
5. **Hạng mục 1.7 và 1.6 — secret/tài khoản mặc định và nhãn phân vị.** Cả hai đều rẻ, và đều là những chỗ người đọc mã có kinh nghiệm sẽ phát hiện trong vài phút: một bên là cửa mở sẵn nếu ai đó triển khai thử, một bên là sai số học ngay trong câu mô tả tính năng dự báo.
