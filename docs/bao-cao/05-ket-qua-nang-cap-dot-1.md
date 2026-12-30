# StockPulse — Kết quả nâng cấp đợt 1

- **Ngày:** 2026-12-30
- **Nền:** `main` tại `39a4d0e`
- **Phiên bản:** 2.1.0
- **Phạm vi:** mục 1.1 đến 1.5 và 1.7 trong [lộ trình](04-danh-gia-va-lo-trinh-nang-cap.md), cùng BUG-12, 19, 20, 21, 22, 23, 24 và một nửa BUG-13. Quyết định thiết kế: [ADR-003](../adr/003-day-totals-repeatable-orders-and-one-replenishment-rule.md).

## 1. Tóm tắt

Trước đợt này, đặt hàng theo đề xuất xong thì hệ thống lại đề xuất mua tiếp, mãi không dừng. Bấm đặt nhiều lần tạo nhiều bộ đơn, sửa một con số doanh số làm kho bị trừ hai lần, và 7 test canh giữ phần này chưa bao giờ chạy trong CI. Các lỗi đã được tái hiện bằng cách chạy bản cũ thật, rồi mới sửa.

## 2. Lỗi đã tái hiện trên bản cũ

| Mã | Kết quả chạy thật |
| :-- | :-- |
| BUG-01 | Đặt đủ kế hoạch xong, mỗi lần tính lại vẫn đề xuất thêm 330 đơn vị |
| BUG-02 | 5 yêu cầu cùng lúc: hàng đang về tăng 20.150, gấp 5 lần kế hoạch 4.030 |
| BUG-03 | Nhận đơn 10 triệu đơn vị với ngân sách 1.000 đồng; nhận đơn 1 đơn vị dù mỗi lô là 50 |
| BUG-04 | Nhập bán 12 rồi sửa thành 5: doanh số ghi 5, kho giảm 17 |
| BUG-06 | Mặt hàng mới bán đúng một lần 50 đơn vị: báo sắp hết hàng, đề xuất mua 920 |
| BUG-07 | Một dòng doanh số cho 400 ngày sau: doanh số 30 ngày của mọi mặt hàng khác từ 3.574 về 0 |
| BUG-08 | Kho còn 48, nhập bán 148: kho về 0 nhưng sổ ghi trừ 148 |
| BUG-18, 19, 20, 21 | Token lạ, tạo trùng mã cùng lúc, số quá lớn và cơ sở dữ liệu trống đều gây lỗi 500 |
| SEC-01, SEC-04 | Ký token quản trị bằng khoá mặc định thì đọc được nhật ký; sai mật khẩu 30 lần không bị chặn |
| TEST-01 | 7 test cơ sở dữ liệu luôn bị bỏ qua. Khi bật lên thì cả 7 đạt, nhưng không bắt được lỗi nào ở trên |

## 3. Những gì đã đổi

| Trước | Sau |
| :-- | :-- |
| Đề xuất chỉ nhìn hàng trong kho | Tính cả hàng đang về; đã đặt đủ thì không đề xuất nữa |
| Màn hình chính và phần mô phỏng dùng hai bản công thức đã lệch nhau | Một hàm dùng chung; mô phỏng 1,0×/1,0× không làm đổi con số nào |
| Mặt hàng ngừng bán 30 ngày vẫn tính như đang bán | Nhu cầu giảm theo thực tế |
| Ngày thiếu số liệu bị bỏ qua | Tính là bán 0. Riêng tối đa 7 ngày cuối được coi là chưa nhập |
| Đặt hàng tính kế hoạch trước khi khoá | Tính và kiểm tra trong lúc khoá; gửi lại cùng yêu cầu thì nhận lại đúng câu trả lời cũ |
| Hai người cùng đặt một kế hoạch thì đặt hai lần | Người sau được báo xem lại kế hoạch mới |
| Ngân sách và lô tối thiểu không được kiểm tra | Vượt ngân sách hoặc lẻ lô thì bị từ chối |
| Giao diện gửi ngân sách, máy chủ tự tính lại | Giao diện gửi đúng kế hoạch đang hiện; mất mạng giữa chừng thì chỉ cho gửi lại đơn đó |
| Gửi lại doanh số thì trừ kho lần nữa | Kho chỉ đổi theo chênh lệch; bán nhiều hơn tồn thì báo lỗi, không âm thầm cắt về 0 |
| Sổ kho không có số dư đầu, không khớp tồn | Cộng sổ luôn ra đúng tồn |
| Khoá ký và tài khoản demo công khai dùng được ngay | Thiếu khoá thì không khởi động; tài khoản demo chỉ chạy khi `AUTO_SEED=true` |
| Token nằm trong địa chỉ của luồng sự kiện | Token chỉ đi trong header |
| Mọi trang web gọi được API; không chặn dò mật khẩu | Chỉ địa chỉ được khai báo; sai 5 lần thì chờ 15 phút; băm mật khẩu mạnh hơn 60 lần, tự nâng khi đăng nhập |
| Lần khởi động đầu có thể chết vì cơ sở dữ liệu chưa sẵn sàng | Chờ đến khi khởi tạo xong hẳn |
| `make down` xoá luôn dữ liệu | Giữ dữ liệu; muốn xoá thì dùng `make reset` |

Vì tắt demo thì không còn tài khoản nào, đợt này thêm lệnh `python -m app.create_user` để tạo tài khoản đầu tiên.

## 4. Bằng chứng

| Kiểm tra | Kết quả |
| :-- | :-- |
| Test tính toán và giới hạn đăng nhập | 35/35, phủ 99% phần tính toán |
| Test tích hợp và tranh chấp trên TimescaleDB thật | 53/53; sau mỗi test, sổ kho của mọi mặt hàng phải khớp tồn |
| Test web, kiểm tra kiểu, dựng bản phát hành | 6/6, đạt |
| Trình duyệt thật trên bộ `make demo` | 4/4 hành trình, 3 lần liên tiếp, mỗi lần trên dữ liệu mới |
| Dữ liệu mẫu, bản cũ so với bản mới | 12/12 mặt hàng ra cùng con số. Phép tính chỉ đổi ở chỗ dữ liệu có lỗ hổng |
| Nâng cấp dữ liệu do bản 2.0 thật tạo ra | Tồn kho không đổi, sổ khớp tồn. Ngày bị trừ hai lần được trả lại phần thừa khi gửi lại |
| Test có bắt được lỗi không | Phá 37 chỗ, cả 37 đều bị bắt. Lượt đầu lọt 2, đã bổ sung test |

**Đánh giá độc lập** nêu 15 điểm. Đã sửa 13, trong đó đáng kể:

1. Nhập doanh số hôm nay cho một mặt hàng làm mọi mặt hàng khác có thêm một ngày bán 0; dự báo của SKU-EL-001 tụt từ 1.039 xuống 594.
2. Cách cài đặt trong README không chạy được với khoá ký bắt buộc.
3. Mất câu trả lời khi đặt hàng rồi bấm lại thì đặt thêm một kế hoạch khác, vượt ngân sách.
4. Trang mở qua nửa đêm ghi đè doanh số ngày hôm trước.
5. Giới hạn đăng nhập theo địa chỉ cho phép người lạ khoá cả văn phòng.

Hai điểm chưa xử lý trọn:

- Ngày bị cắt về 0 ở bản cũ: không có gì ghi lại số thật đã trừ, nên sửa giảm một ngày như vậy sẽ trả kho quá nhiều. Đã ghi trong hướng dẫn nâng cấp.
- Kế hoạch cũ vẫn được nhận nếu trong lúc đó có người đặt **và** nhận xong hàng của đúng mặt hàng ấy. Rất khó xảy ra vì cần cả tạo, duyệt và nhận.

## 5. Cần làm khi nâng cấp

1. Sao lưu cơ sở dữ liệu. Lần khởi động đầu thêm một cột và số dư đầu; sau đó không quay lại bản 2.0 trên cùng dữ liệu.
2. Chạy `make env` để có khoá ký riêng. Mọi người phải đăng nhập lại.
3. Nếu đang dùng tài khoản demo, tạo tài khoản thật bằng `create_user`.
4. Kiểm kê các mặt hàng từng về 0.
5. Ứng dụng gọi API: đặt hàng phải kèm `cash_budget_vnd`, `units_sold` là tổng của cả ngày, không gửi token trong địa chỉ.

## 6. Chưa làm

- Phần còn lại của Đợt 1: khoảng dự báo và chỉ số kiểm định (1.6), nhãn giao diện sai ngữ cảnh (BUG-25), tệp giấy phép và phần tài liệu còn lệch (1.9).
- Đơn hàng chưa có ngày giao dự kiến, nên mặt hàng đã đặt đủ vẫn hiện "sắp hết hàng" cho tới khi hàng về (2.2).
- Ngân sách mới chỉ giới hạn từng đơn, chưa giới hạn theo kỳ (2.3).
- Chưa có công cụ migration (2.1) và màn hình quản lý người dùng (2.8). Bộ chặn đăng nhập và luồng sự kiện nằm trong bộ nhớ, nên chỉ chạy một tiến trình API.
- Chưa ghim phiên bản ảnh TimescaleDB: ghim thấp hơn bản đang dùng sẽ làm hỏng cơ sở dữ liệu có sẵn. Trên máy này ảnh `latest-pg16` tải lỗi, nên mọi kiểm tra chạy trên `2.17.2-pg16`; bản `latest-pg16` sẽ do CI kiểm tra.
