# Drive Media Downloader · Nhật ký thay đổi

## 2.0 · 14/12/2026

### PDF và văn bản

- Ưu tiên tệp Drive gốc, phân biệt bản gốc và bản tái tạo. Giữ nguyên byte của PDF gốc, xác minh số trang và cấu trúc bằng hai thư viện.
- Thêm chế độ tự động, Original PDF, Lossless, High Quality, Balanced và Compact. Phân biệt độ phân giải thực, khổ trang và DPI hiệu dụng.
- Ghép PNG/JPEG theo chỉ số, kiểm tra tệp ảnh thực và hỗ trợ trang trắng. Lưu từng đợt trên ổ đĩa.
- Đọc JSON có tiền tố XSSI, kiểm tra biên tọa độ, chuẩn hóa Unicode và nhúng chữ ẩn. Thêm OCR Việt/Anh tùy chọn trên trang thiếu chữ.
- Thêm nguồn cục bộ và bộ dữ liệu thử trong thư mục example.

### Tải, giao diện và bảo mật

- Thay cách lấy dữ liệu xem trước và khóa cố định bằng Drive API v3 có kiểm tra quyền, OAuth Desktop với PKCE hoặc khóa riêng cho dữ liệu công khai.
- Giữ hàng đợi tuần tự, nhiều liên kết, 1–16 luồng video, tốc độ, ETA tải, hủy và dọn. Thêm thử lại, xác minh checksum, đối chiếu từng đoạn và kiểm tra luồng FFmpeg.
- Mức độ phân giải video hiện là giới hạn chiều cao đầu ra sau khi tải nguyên tệp. Bản tốt nhất giữ dữ liệu gốc.
- Tách máy chủ, hàng đợi, tải Drive, xử lý tài liệu, video và Dashboard. Giữ lệnh python app.py.
- Kiểm tra Host, Origin, mã phiên, đường dẫn và kích thước dữ liệu. Không lưu cookie hoặc token. Không tải tài nguyên giao diện từ bên ngoài.
- Giao diện tối tiếng Việt, thông tin tệp, nhật ký từng tác vụ, chọn thư mục và mở kết quả trên Windows. Đồng bộ tên sản phẩm, bỏ footer và thành phần thừa.
- Thêm start.bat, hướng dẫn cấu hình, kiểm thử tự động, báo cáo đo và so sánh.
