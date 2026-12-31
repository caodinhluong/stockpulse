# StockPulse — Tóm tắt điều hành

- **Ngày phân tích**: 2026-12-26
- **Commit đã phân tích**: `39a4d0e`
- **Tình trạng:** các mục dưới đây mô tả bản 2.0 tại commit trên. Những gì đã sửa nằm trong báo cáo [05](05-ket-qua-nang-cap-dot-1.md), [06](06-ket-qua-nang-cap-dot-2.md) và [07](07-ket-qua-nang-cap-dot-3.md).
- **Phạm vi đọc**: toàn bộ mã nguồn, test, cấu hình, CI và tài liệu trong repo (khoảng 5.200 dòng, không tính lockfile).

## Dự án giải bài toán gì, cho ai

StockPulse là công cụ phân tích tồn kho và lập đơn mua hàng cho một doanh nghiệp bán lẻ/phân phối một kho. Nó phân loại SKU theo ABC-XYZ, tính safety stock và reorder point, dự báo nhu cầu ngày (Holt-Winters hoặc Croston-SBA), phân bổ đơn mua theo trần ngân sách, tính nhanh tác động khi lead time/nhu cầu tăng, và quản lý vòng đời PO (tạo → duyệt → nhận/huỷ) với ba vai trò `VIEWER`, `PLANNER`, `SUPPLY_ADMIN`. Backend là FastAPI trên TimescaleDB; frontend là React + ECharts.

## Trạng thái thực tế

| Hạng mục | Kết quả |
|---|---|
| Frontend: Vitest, `tsc --noEmit`, `vite build` | Đã chạy thật: 3/3 test đạt, 0 lỗi kiểu, build đạt (bundle JS 1,31 MB) |
| Backend: 8 hàm test engine | Không có pytest/Polars/DuckDB trên máy. Gọi trực tiếp: 6 hàm đạt bằng mã thật; 2 hàm đạt qua shim thay DuckDB/Polars |
| Test tích hợp, stress, E2E | Chưa chạy (cần TimescaleDB). Riêng tích hợp và stress **đang tự skip trong CI và `make`** vì thiếu biến `STOCKPULSE_TEST_DB` |
| Kiểm chứng số học | Đã tái tạo dữ liệu seed và chạy lại công thức, dự báo, tối ưu, mô phỏng bằng script tạm; tính tay khớp mã |

## Năm điểm mạnh thật

1. **Khoá dòng cho vòng đời PO được thiết kế đúng**: khoá PO rồi khoá SKU theo `id` tăng dần ở mọi đường ghi; nhận hàng trùng bị chặn bằng kiểm tra trạng thái dưới khoá (`apps/api/app/main.py:570-615`).
2. **Công thức safety stock/ROP đúng chuẩn** với cả phương sai nhu cầu và phương sai lead time; hệ số z khớp mức phục vụ (`apps/api/app/engine/analytics.py:122-126`).
3. **Phần lõi tính toán là hàm thuần**, tách khỏi DB và HTTP, nên kiểm thử và thay thế dễ (`apps/api/app/engine/`).
4. **Backtest không rò dữ liệu ở bước khớp mô hình**: mô hình được khớp lại chỉ trên phần huấn luyện (`apps/api/app/engine/forecast.py:102-107`).
5. **Các chi tiết an toàn cơ bản được làm cẩn thận**: SQL tham số hoá toàn bộ, so sánh hằng thời gian cho mật khẩu và chữ ký, CSV chống công thức, audit ghi trong cùng transaction với thao tác.

## Năm vấn đề lớn nhất

1. **SKU đã đặt đủ vẫn được đề xuất mua thêm 1 MOQ mỗi lần tính** (`analytics.py:144-145`): trên seed, mỗi lần commit lại phát sinh thêm 110,1 triệu VND PO thừa, lặp vô hạn.
2. **Bảy test tích hợp/stress không chạy trong CI** (`apps/api/tests/test_integration.py:17-20`, `.github/workflows/ci.yml:61-84`): tuyên bố "5 lớp kiểm chứng đều chạy sạch" không tái lập được bằng quy trình tự động.
3. **Dữ liệu không liên tục làm sai mọi chỉ số**: ngày thiếu không được tính là 0, ngày tương lai không bị chặn, SKU ngừng bán 30 ngày bị coi như bán đều (`analytics.py:46-50`, `117`; `main.py:93`).
4. **Hai đường ghi chính không idempotent và "trần ngân sách" không được cưỡng chế**: commit theo ngân sách tính kế hoạch trước khi khoá; nhập doanh số ghi đè bản ghi nhưng trừ tồn cộng dồn; commit bằng `items` bỏ qua ngân sách và MOQ (`main.py:410-437`, `696-716`).
5. **Tuyên bố vượt quá mã**: dải "p10/p90" thực chất là p5/p95; bộ "tối ưu" là tham lam và có phản ví dụ; TimescaleDB/Polars/DuckDB được dùng ở mức tối thiểu; secret JWT và tài khoản admin có giá trị mặc định công khai (`forecast.py:129`; `analytics.py:235-267`; `main.py:26`).

## Mục lục

| Báo cáo | Nội dung |
|---|---|
| [01 — Nghiệp vụ](01-nghiep-vu.md) | Bài toán, vai trò và ma trận quyền, mô hình miền, quy trình, 31 quy tắc nghiệp vụ, công thức kèm ví dụ tính tay, khoảng trống nghiệp vụ |
| [02 — Kiến trúc](02-kien-truc.md) | Sơ đồ, mô hình dữ liệu vật lý, 19 API, luồng kỹ thuật, tương tranh, bảo mật, frontend, triển khai, đánh giá quyết định kiến trúc |
| [03 — Công nghệ](03-cong-nghe.md) | Bảng công nghệ và phiên bản, đánh giá cách dùng, phụ thuộc thừa, chiến lược test và kết quả chạy thật, CI, biến môi trường |
| [04 — Đánh giá và lộ trình nâng cấp](04-danh-gia-va-lo-trinh-nang-cap.md) | Đối chiếu README ↔ mã (32 dòng), 36 lỗi/rủi ro có mã, 13 khoản nợ kỹ thuật, lộ trình 3 đợt, 5 việc làm trước |
| [05 — Kết quả nâng cấp đợt 1](05-ket-qua-nang-cap-dot-1.md) | Đề xuất đặt hàng, doanh số theo ngày, đặt hàng và nhập doanh số an toàn, bảo mật tối thiểu (bản 2.1.0) |
| [06 — Kết quả nâng cấp đợt 2](06-ket-qua-nang-cap-dot-2.md) | Dải dự báo đã đo, ngày giao dự kiến, nâng cấp dữ liệu có đánh số (bản 2.2.0) |
| [07 — Kết quả nâng cấp đợt 3](07-ket-qua-nang-cap-dot-3.md) | Nhận hàng nhiều đợt, từ chối đơn, ngân sách tháng, sổ kho và kiểm kê (bản 2.3.0) |
