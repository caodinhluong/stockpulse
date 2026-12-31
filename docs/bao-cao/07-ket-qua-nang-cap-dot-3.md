# StockPulse — Kết quả nâng cấp đợt 3

- **Ngày:** 2026-12-31
- **Nền:** `main` tại `20313e6` (đã gộp đợt 2)
- **Phiên bản:** 2.3.0
- **Phạm vi:** quy trình mua hàng và sổ kho, gồm phần lớn mục 2.2, các mục 2.3, 2.4 và một phần 2.1, 2.7 trong [lộ trình](04-danh-gia-va-lo-trinh-nang-cap.md). Quyết định thiết kế: [ADR-005](../adr/005-partial-deliveries-monthly-budgets-and-stock-counts.md).

## 1. Tóm tắt

Trước đợt này, một đơn hàng chỉ có thể về đủ hoặc chưa về, "trần ngân sách" chỉ là con số gõ tay cho từng kế hoạch, và tồn kho sai thì không có cách sửa trong hệ thống. Nay đơn nhận được nhiều đợt, việc duyệt đơn bị chặn bởi ngân sách tháng, và mỗi mặt hàng có sổ kho xem được, kiểm kê được, đối soát được.

## 2. Những gì đã đổi

| Trước | Sau |
| :-- | :-- |
| Nhận hàng chỉ có một lần, đủ cả đơn | Nhận từng phần theo từng mặt hàng; phần còn lại vẫn tính là đang về |
| Nhà cung cấp giao thiếu thì đơn treo mãi hoặc phải ghi sai | Huỷ phần còn lại; đơn thành `CLOSED_SHORT`, hàng đã nhận giữ nguyên |
| Không muốn duyệt thì chỉ có thể huỷ, không rõ vì sao | Từ chối, bắt buộc có lý do; đơn lưu người đóng và lý do |
| Không có gì giới hạn tổng tiền đã duyệt | Ngân sách theo tháng, kiểm tra khi duyệt; tháng chưa đặt thì không giới hạn |
| Sổ biến động kho có trong cơ sở dữ liệu nhưng không ai xem được | Xem ngay dưới biểu đồ của từng mặt hàng, kèm số tồn sau mỗi lần |
| Hàng hỏng, mất không sửa được tồn | Nhập số đếm trên kệ kèm lý do, hệ thống tự tính chênh lệch |
| Không biết tồn, sổ kho và đơn hàng có khớp không | Có mục đối soát ở tab Audit và API `GET /v1/stock/check` |
| `main.py` gần 1.100 dòng, `App.tsx` gần 1.300 dòng | Tách đơn hàng, ngân sách, sổ kho thành tệp riêng; `main.py` còn khoảng 550 dòng |

## 3. Chống ghi trùng

- **Nhận hàng:** mỗi lần nhận gửi kèm số đã nhận trước đó. Gửi lại cùng một lần nhận, hoặc hai người cùng ghi một chuyến, thì chỉ lần đầu được tính.
- **Duyệt đơn:** các lần duyệt trong tháng chờ nhau, nên hai đơn không thể cùng dùng phần ngân sách cuối cùng.
- **Kiểm kê:** gửi kèm số tồn đã so. Nếu vừa có giao dịch chen vào thì bị từ chối, không ghi đè.

## 4. Bằng chứng

| Kiểm tra | Kết quả |
| :-- | :-- |
| Test tính toán và giới hạn đăng nhập | 44/44 |
| Test tích hợp và tranh chấp trên TimescaleDB thật | 88/88 (28 test mới) |
| Test web, kiểm tra kiểu, dựng bản chính thức | 10/10, đạt |
| Trình duyệt thật trên dữ liệu mẫu mới | 4/4 hành trình, có nhận từng phần, ngân sách, kiểm kê, từ chối |
| Tách mã | Trước khi thêm tính năng: OpenAPI trùng khớp, toàn bộ test cũ đạt |
| Nâng cấp từ dữ liệu do mã thật 2.0, 2.1 và 2.2 tạo ra, 4 tiến trình cùng khởi động | Dữ liệu cũ giữ nguyên, đối soát không lệch |
| Test có bắt được lỗi không | Cố ý làm hỏng 29 chỗ; lần đầu lọt 2, đã bổ sung test, nay bắt được cả 29 |

**Đánh giá độc lập** nêu 8 điểm. Trong lần chạy 40 giây với 10 luồng trộn mọi thao tác, không có lỗi máy chủ và đối soát không lệch. Các điểm đáng kể, đều đã xử lý:

1. Bấm "Set Budget" hai lần làm mất hạn mức của tháng. Nay ô số tiền là bắt buộc và gỡ hạn mức có nút riêng.
2. Đặt hạn mức cho nhiều tháng tới thì tháng hiện tại biến khỏi bảng ngân sách. Nay tháng hiện tại luôn đứng đầu.
3. Dữ liệu từ bản 2.0 hiện tồn âm trong sổ kho, do số dư đầu được ghi sau các biến động cũ.
4. Ký tự không lưu được trong ô lý do làm máy chủ báo lỗi 500. Nay báo rõ cho người nhập.
5. Kiểm kê trước rồi mới nhập doanh số trong ngày thì hàng bị trừ hai lần. Đây là giới hạn của cách nhập tổng theo ngày; biểu mẫu nay nhắc nhập doanh số trước khi đếm.

## 5. Cần làm khi nâng cấp

1. Sao lưu cơ sở dữ liệu.
2. Đặt ngân sách tháng nếu muốn dùng; chưa đặt thì duyệt đơn như cũ.
3. Ứng dụng gọi API: có thêm ba trạng thái đơn (`PARTIALLY_RECEIVED`, `REJECTED`, `CLOSED_SHORT`) và ba cột cuối trong tệp CSV đơn hàng.

## 6. Chưa làm

- Bảng nhà cung cấp riêng (phần còn lại của 2.2): thời gian giao và lô tối thiểu vẫn nằm ở từng mặt hàng.
- Quản lý người dùng và tách người tạo khỏi người duyệt (2.8): quản trị viên vẫn tự duyệt được đơn của mình.
- Nhận nhiều hơn số đặt: bị từ chối, phần dư ghi bằng kiểm kê.
- Một đơn chỉ có một ngày giao; sau đợt đầu, ngày đó áp dụng cho phần còn lại.
- Dự báo vào đề xuất đặt hàng (2.6), hiệu năng với danh mục lớn (2.5), phần còn lại của việc tách `App.tsx` (2.7).
