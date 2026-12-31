# StockPulse — Kết quả nâng cấp đợt 2

- **Ngày:** 2026-12-31
- **Nền:** `main` tại `fc7de77` (đã gộp đợt 1)
- **Phiên bản:** 2.2.0
- **Phạm vi:** phần còn lại của Đợt 1 trong [lộ trình](04-danh-gia-va-lo-trinh-nang-cap.md) (1.6, 1.9, BUG-25), phần ngày giao dự kiến của mục 2.2 và phần migration của mục 2.1. Quyết định thiết kế: [ADR-004](../adr/004-measured-forecast-ranges-arrival-dates-and-migrations.md).

## 1. Tóm tắt

Trước đợt này, dải dự báo "p10–p90" rộng hơn nhiều so với tên gọi, điểm kiểm định báo sai số 0% cả khi chưa kiểm định gì, và mặt hàng sắp có hàng về vẫn bị báo sắp hết như mặt hàng chưa ai đặt. Nay dải dự báo đã được đo trên dữ liệu, mỗi đơn đã duyệt có ngày giao, và cảnh báo hết hàng tính theo ngày đó.

## 2. Đo trước khi sửa

Dự báo từ nhiều mốc trong quá khứ rồi đếm số ngày bán thật nằm trong dải. Dải p10–p90 đúng nghĩa phải chứa khoảng 80%.

| Cách tính | Số ngày nằm trong dải |
| :-- | :-- |
| Bản cũ | 95–99% |
| Chỉ đổi hệ số như báo cáo 04 đề xuất | 88–94% |
| Dùng phân vị của sai số thật, nới 0,02 mỗi ngày (đã chọn) | 75–86% |

Chỉ đổi hệ số là chưa đủ, vì bản cũ còn nới dải quá nhanh theo số ngày dự báo.

## 3. Những gì đã đổi

| Trước | Sau |
| :-- | :-- |
| Dải ghi p10–p90 nhưng rộng hơn nhiều | Chứa khoảng 8 trên 10 ngày, có test đo lại |
| Mặt hàng mới có dải rất hẹp, trông như chắc chắn | Dưới 4 tuần dữ liệu thì không vẽ dải |
| Số trung bình được gọi là trung vị (`p50`) | Gọi đúng là `expected` |
| Chưa kiểm định vẫn ghi sai số 0% | Ghi rõ chưa đủ dữ liệu; kiểm định thì có thêm tổng dự báo và tổng đã bán |
| Mặt hàng bán thưa có sai số tới 712%, không nói lên gì | Bỏ tỷ lệ này, so theo tổng |
| Đơn hàng không có ngày giao | Có ngày dự kiến từ lúc duyệt, sửa được khi nhà cung cấp xác nhận |
| Có hàng về ngày mai vẫn báo sắp hết | Chỉ báo khi hàng về không kịp. Hàng trễ hẹn không được tính cho tới khi có ngày mới |
| Mô phỏng chỉ làm chậm đơn mới | Đơn đang trên đường cũng chậm theo |
| Biểu đồ tồn kho không có hàng về; nhập doanh số trễ thì bắt đầu từ ngày đã qua | Cộng hàng về đúng ngày, luôn bắt đầu từ hôm nay |
| Chú thích biểu đồ in độ rộng của dải như thể đó là p90 | In đúng hai đầu dải |
| Nhãn luôn ghi "30 ngày", nhóm Y ghi "Seasonal" | Theo đúng số ngày đang xem; nhóm Y ghi "Variable"; bỏ số phiên bản "v2.0" đã cũ |
| Thay đổi cấu trúc dữ liệu nằm trong mã khởi động | Tệp SQL đánh số, mỗi tệp chạy đúng một lần |
| Hai tiến trình cùng khởi động trên dữ liệu mẫu mới thì có tiến trình chết | Lần lượt từng tiến trình |
| README ghi giấy phép MIT nhưng không có tệp; nhiều câu vượt quá mã | Có `LICENSE`; README, kiến trúc và các ADR đã sửa theo mã |

## 4. Bằng chứng

| Kiểm tra | Kết quả |
| :-- | :-- |
| Test tính toán và giới hạn đăng nhập | 44/44 |
| Test tích hợp và tranh chấp trên TimescaleDB thật | 60/60 |
| Test web, kiểm tra kiểu, dựng ảnh | 8/8, đạt |
| Trình duyệt thật trên bộ `make demo` | 4/4 hành trình, có bước đổi ngày giao |
| Nâng cấp dữ liệu do mã 2.1 thật tạo ra, 4 tiến trình cùng khởi động | Cả 8 bảng giữ nguyên nội dung, mỗi tệp chạy một lần |
| Test có bắt được lỗi không | Cố ý làm hỏng 32 chỗ, test phát hiện cả 32 |

**Đánh giá độc lập** nêu 8 điểm, đã sửa cả 8. Đáng kể nhất:

1. Doanh số nhập trễ 6 ngày thì biểu đồ tồn kho báo hết hàng trong khi cảnh báo ghi an toàn.
2. Dải dự báo của mặt hàng mới quá hẹp: có 2 ngày dữ liệu thì chỉ chứa khoảng 3 trên 10 ngày.
3. Tệp nâng cấp tính ngày duyệt theo giờ UTC, nên đơn duyệt trước 7 giờ sáng bị ghi ngày giao sớm một ngày.

## 5. Cần làm khi nâng cấp

1. Sao lưu cơ sở dữ liệu.
2. Xem lại ngày giao của các đơn đã duyệt: hệ thống điền theo thời gian giao thông thường, ngày đã qua sẽ hiện là trễ hẹn.
3. Ứng dụng gọi API: đọc `expected` thay cho `p50`; `p10`, `p90` và các số kiểm định có thể là `null`.

## 6. Chưa làm

- Giao hàng nhiều đợt cho một đơn, bảng nhà cung cấp, từ chối đơn kèm lý do (phần còn lại của 2.2).
- Ngân sách theo kỳ (2.3), xem và điều chỉnh sổ kho (2.4), quản lý người dùng (2.8).
- Đề xuất đặt hàng vẫn dùng nhu cầu bình quân, chưa dùng dự báo (2.6). Mức nới dải là một hằng số chung; chọn theo từng mặt hàng thuộc mục 3.1.
- Số lượng đề xuất vẫn tính cả hàng trễ hẹn, để không đặt hai lần. Nếu nhà cung cấp không giao nữa thì cần huỷ đơn.
- Mỗi lượt xem vẫn đọc toàn bộ lịch sử bán (2.5); chưa đo với danh mục lớn.
