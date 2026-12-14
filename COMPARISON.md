# Drive Media Downloader · Đối chiếu trước và sau

| Hạng mục | Mã ban đầu | Bản 2.0 |
|---|---|---|
| Truy xuất tài liệu | Dò phiên xem, yêu cầu ảnh rộng 2.000 px | Kiểm tra canDownload, tải PDF gốc, xuất tài liệu chính thức hoặc dùng ảnh được phép |
| Phân loại | Gặp lỗi video có thể tự chuyển sang PDF | Chọn bộ xử lý bằng MIME từ metadata. Lỗi quyền, mạng và định dạng được báo riêng |
| Số trang | Nếu thiếu metadata dùng mốc 500. Có thể bỏ trang lỗi hoặc dừng khi ảnh nhỏ hơn 1.024 byte | Đối chiếu count và index, kiểm tra tệp, mở lại bằng hai bộ đọc. Không xuất bản thiếu trang |
| Chất lượng | Pillow xuất PDF từ ảnh, có thể nén JPEG lần nữa | Giữ byte bản gốc. Khi tái tạo, dùng ảnh gốc và chỉ nén có mất dữ liệu nếu chọn Compact |
| Khổ giấy | Kích thước có thể bám theo số pixel ở 72 DPI | size_pt theo từng trang, tùy chọn giao diện, DPI metadata hoặc giả định có cảnh báo |
| Chữ | Không đặt văn bản từ tọa độ | Chữ ẩn Unicode, tìm kiếm và sao chép. OCR cục bộ tùy chọn |
| Video | Chọn luồng phát có hình và tiếng, không xác minh Content-Range đầy đủ | Tải bản gốc được cấp quyền. Kiểm tra 206, từng đoạn, dung lượng, checksum và các luồng. Có thể giới hạn độ phân giải trên máy |
| Bộ nhớ | Mở danh sách ảnh cùng lúc để ghép | Từng ảnh, lưu tăng dần theo đợt tối đa 12 trang hoặc khi tổng vượt 18 MiB, sau đó giải phóng |
| Hủy và ghi tệp | Có thể đụng tên, xóa nhầm tệp đích khi hủy, dọn khi luồng chưa kết thúc | Thư mục riêng, chờ dừng luồng, chỉ công bố tệp đã kiểm tra và tự thêm số khi trùng tên |
| Dashboard | Có trường không được API trả về, nhật ký ẩn sau khi hoàn tất | Trạng thái và nhật ký chọn theo tác vụ, cấu hình riêng cho PDF và video, hiển thị thông tin thực |
| Máy chủ | Localhost, CORS mở và dựng bảng từ chuỗi HTML | Chỉ loopback, kiểm tra Host/Origin/phiên, dùng textContent, không CDN |

## Kết quả đo trên cùng nguồn

Một PNG tổng hợp 1.440 × 810 px, 41.908 byte, khổ mục tiêu 720 × 405 pt. Phép đo dùng đúng cách xuất Pillow trong mã cũ trên dữ liệu cục bộ. Không đo mạng hoặc so sánh hai nguồn tải khác nhau.

| Chỉ tiêu | Pillow trước đây | Lossless không chữ | Lossless có chữ |
|---|---:|---:|---:|
| Số trang | 1 | 1 | 1 |
| Điểm ảnh nhúng | 1.440 × 810 | 1.440 × 810 | 1.440 × 810 |
| Khổ trang (pt) | 1.440 × 810 | 720 × 405 | 720 × 405 |
| DPI hiệu dụng | 72 | 144 | 144 |
| Dung lượng PDF (byte) | 65.198 | 42.731 | 76.735 |
| Trang có chữ tìm được | 0 | 0 | 1 |
| Sai số trung bình RGB ở đúng kích thước ảnh nguồn | 0,61983 | 0 | 0 |
| Thời gian một lần chạy (giây) | 0,0353 | 0,0278 | 0,0513 |

DPI thay đổi vì khổ in được đặt đúng theo dữ liệu trang. Không có pixel mới được tạo. Bản có chữ lớn hơn do nhúng font và dữ liệu vị trí.

## Thử tải nặng

16 PNG nhiễu RGB có hạt giống cố định, mỗi ảnh 2.000 × 1.500 px, không OCR. Đo hai tiến trình riêng. RAM đỉnh bao gồm Python, thư viện và bước tạo dữ liệu. Thời gian chỉ tính từ khi bắt đầu ghép. Bản mới thực hiện thêm bước kiểm tra PDF.

| Chỉ tiêu | Pillow trước đây | Bản mới |
|---|---:|---:|
| Số trang mở lại | 16 | 16 |
| Dung lượng (byte) | 28.932.066 | 144.058.804 |
| RAM đỉnh (MiB) | 250,79 | 136,94 |
| Thời gian (giây) | 0,760 | 2,193 |

Dữ liệu nhiễu rất khó nén không mất dữ liệu. Kết quả minh họa đánh đổi dung lượng và thời gian khi giữ nguyên điểm ảnh. Không dùng tỷ lệ này để dự báo dung lượng tài liệu thực. [Xem phương pháp và giới hạn kiểm thử](TEST_REPORT.md).
