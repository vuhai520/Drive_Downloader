# Drive Media Downloader · Báo cáo kiểm thử

**Ngày 14/12/2026 · 46/46 bài tự động đạt, không bỏ qua bài nào.** Kiểm tra giao diện bằng Chromium, kiểm tra trình đọc PDF và các phép đo dưới đây chạy riêng. Không tính chúng vào con số 46.

## Môi trường và phạm vi

Debian 13 x64, Python 3.12.14 trong môi trường ảo mới cài từ requirements.txt. Pillow 13.0.0, img2pdf 0.6.3, PyMuPDF 1.27.2.3, pikepdf 10.18.4, imageio-ffmpeg 0.6.0. OCR thật bằng Tesseract 5.5.0 với vie và eng. Kiểm thử trình duyệt bằng Playwright và Chromium 156.0.8078.79. Dữ liệu tổng hợp cục bộ, JSON tiếng Việt theo mẫu và phản hồi HTTP mô phỏng.

| Nhóm | Đạt | Phạm vi chính |
|---|---:|---|
| PDF, ảnh và chữ | 20/20 | Bảo toàn byte, font, vector, bookmark, hyperlink, annotation, Unicode, nhiều khổ giấy, lỗi trang, OCR, hủy, ổ đĩa |
| Mạng, Drive, video và Office | 22/22 | Range, retry, timeout, quyền, checksum, chuyển mã và âm thanh, hàng đợi, kiểm tra bộ gọi LibreOffice |
| HTTP cục bộ | 4/4 | Host, Origin, mã phiên, CORS, giới hạn dữ liệu, thao tác hàng đợi, không lộ khóa trong trạng thái |
| **Tổng** | **46/46** | **Một lượt chạy trong môi trường mới mất 8,435 giây** |

## Tài liệu và ảnh

- Đối chiếu toàn bộ byte PDF gốc hai trang có tiếng Việt, tiếng Anh, ký hiệu công thức, chữ nhỏ, font nhúng, bảng vector, bookmark, liên kết, ghi chú, metadata và trang trắng. Mở lại, xác minh các thành phần chính.
- Ghép A4, A3, Letter, 16:9, 4:3, trang dọc, ngang và tự chọn trong cùng PDF. Kiểm tra kích thước từng trang với dung sai 0,55 pt do làm tròn. Tài liệu 121 trang chứa ảnh 3.200 × 2.400 px mở lại đủ 121 trang.
- Ảnh PNG dưới 1.024 byte và trang trắng vẫn được chấp nhận. Ảnh PNG có tên .jpg và JPEG có tên .png được nhận dạng theo nội dung. Luồng JPEG trích từ PDF giống từng byte. Ảnh alpha có mặt nạ riêng, màu sau ghép nền trắng sai khác tối đa 1 mức trong kiểm tra mẫu.
- JSON lồng nhau và tiền tố XSSI, lặp từ, dữ liệu trống, thiếu trường, tọa độ vượt biên hoặc mơ hồ, yxhw và xywh. Xác minh trích xuất tiếng Việt, Anh, chữ Cyrillic, Nhật, dấu đầu dòng và ký hiệu toán.
- Dữ liệu mẫu xác nhận khung 720 × 405 và thứ tự yxhw vì cách đổi trục còn lại đưa từ ra ngoài khung. Không suy diễn ý nghĩa phần tử 72. Tọa độ “Giới” sau khi lưu so với hình chữ nhật (293, 11, 326, 37) sai lệch dưới 0,15 pt ở cả bốn cạnh.
- Tesseract nhận dạng được “Việt” và “English” trong PDF ảnh. Trang đã có chữ hoặc có JSON hợp lệ không gọi OCR. So sánh ảnh render trước và sau bổ sung OCR cho kết quả bằng nhau.
- Thử cắt đuôi PDF, HTML giả PDF, số trang sai, thiếu count, sai chỉ số, ảnh lỗi, dữ liệu chữ thiếu, checksum sai, đường dẫn ra ngoài, trùng tên, hủy khi ghép. Mô phỏng ổ đầy và từ chối ghi bằng ngoại lệ hệ điều hành. Không công bố tệp dở dang trong các trường hợp lỗi tệp hoặc trang.

## Kiểm tra trực quan, Ctrl+F và clipboard

Đã render bằng MuPDF và Poppler. Quan sát khung trang, lề, đường kẻ, màu, bảng, chữ nhỏ và dấu tiếng Việt ở 100%, 200% và vùng chữ 400%. Không thấy cắt mép, chữ ẩn lộ ra hoặc khung bị méo trên mẫu. Ở 400% vẫn thấy giới hạn điểm ảnh của nguồn. Bản có lớp chữ và bản không có chữ được so sánh từng byte RGB trên **toàn trang** ở cả ba mức. Tại 200%, kích thước render trùng PNG nguồn, kết quả RGB của bản mới khớp tuyệt đối.

| Mức phóng | Rộng × cao | Sai số RGB trung bình của bản cũ | Sai số biên ngang của bản cũ | Sai số RGB / biên do thêm chữ |
|---|---|---:|---:|---:|
| 100% | 720 × 405 | 0,46837 | 0,48497 | 0 / 0 |
| 200% | 1.440 × 810 | 0,61983 | 1,58403 | 0 / 0 |
| 400% | 2.880 × 1.620 | 0,58909 | 0,51908 | 0 / 0 |

Chuẩn tham chiếu là PDF nhúng trực tiếp PNG, không lớp chữ. Quy đổi bản cũ về cùng kích thước hiển thị trước khi so sánh. Sai số RGB là MAE trung bình ba kênh trên thang 0–255. Sai số biên là RMS của chênh lệch giữa hai bản đồ độ lớn biến thiên độ sáng giữa các pixel kề nhau theo chiều ngang. Phép đo này phản ánh sai lệch chi tiết theo mẫu, không phải thước đo độ nét tuyệt đối. [Bảng dung lượng, thời gian và RAM](COMPARISON.md).

Đã mở bản có chữ trong Mozilla PDF.js 5.6.205 chạy cục bộ bằng Chromium. Nhấn Ctrl+F tìm “Giới thiệu khóa học” được đúng một kết quả. Vùng đánh dấu trùng vị trí chữ. Ctrl+A, Ctrl+C và đọc lại clipboard cho hai dòng dưới đây. Poppler pdftotext cũng trích được cả hai. pdffonts xác nhận font CID TrueType được nhúng dạng tập con và có ánh xạ Unicode.

```text
1.1. Giới thiệu khóa học
Lập trình Back-end là gì?
```

## Tải và giao diện

- Mô phỏng Drive v3 từ phía hàm gửi HTTP. Kiểm tra files.get, files.export, từ chối canDownload=false, OAuth state/PKCE, chặn chuyển hướng, HTTP 401/403/404/429/503, Retry-After dài, timeout, đứt đoạn và tiếp tục đúng offset. Phản hồi 200 thay cho 206 khi đã chia đoạn, sai Content-Range, thiếu byte và sai checksum bị từ chối.
- Tạo video MP4 H.264/AAC 800 × 450 có âm thanh bằng FFmpeg. Best, 1080p, 720p giữ tệp thử nguyên byte. 360p cho 640 × 360, vẫn có một luồng âm thanh. Ba video liên tiếp chạy qua hàng đợi với 1, 3, 5 luồng, giữ nguyên byte và tên tệp không đè nhau. Kiểm tra hủy, tệp video hỏng và trường hợp máy chủ bỏ qua Range.
- Chromium chạy ứng dụng thật trên loopback. Thử các thao tác kết nối khóa giả trong bộ nhớ, thêm nhiều ID, hủy một, thử lại, hủy hết, dọn, chuyển nguồn, đổi chất lượng, tắt/bật lớp chữ và OCR, thêm manifest, chờ đầu ra thật, kiểm tra tiến trình 100%, tải lại trang và kiểm tra tên chứa ký tự HTML. Không có ngoại lệ JavaScript. Không có phần tử tràn trong các vùng được kiểm tra ở 320, 375, 540, 768, 910, 1.024, 1.366 và 1.920 px cho ba trạng thái.
- Kiểm tra cú pháp JavaScript bằng Node, phân tích Python bằng Ruff (E9, F, I). Xác nhận pip có thể tải đầy đủ các wheel Windows x64 cho Python 3.12, kể cả phụ thuộc gián tiếp. Không đóng gói wheel.

## Chưa kiểm chứng trực tiếp

- Không có máy Windows 10/11 thật trong phiên thử. Chưa thực thi start.bat, hộp thoại Tk, thao tác mở bằng ứng dụng mặc định, ACL, khóa tệp hoặc giới hạn đường dẫn riêng của Windows.
- Không dùng tài khoản, khóa hay tài liệu Drive thật. Chưa kiểm tra cấp quyền Google trực tuyến, giới hạn thật của tổ chức, băng thông và dữ liệu thực tế trên Drive. Máy chủ Google và lỗi mạng được mô phỏng. Chưa thử video HDR, nhiều ngôn ngữ âm thanh hoặc tệp cực dài.
- Không có LibreOffice cài sẵn. Đã mô phỏng lời gọi xuất và kiểm tra từ chối macro, chưa đánh giá bố cục Office bằng bộ chuyển đổi thực.
- OCR, độ khớp chữ và kết quả render chỉ xác nhận trên mẫu đã nêu. Không đảm bảo mọi PDF đầu vào có đủ nội dung trước khi tải. Chưa thử mất điện, mất tiến trình hoặc kích thước tối đa 20.000 trang.

## Chạy lại

Trong thư mục dự án sau khi cài thư viện, chạy các lệnh sau. Mỗi thư mục đo phải chưa tồn tại.

```bat
python -m unittest discover -v
python -m tests.benchmark ket-qua
python -m tests.benchmark lon-moi --large
python -m tests.benchmark lon-cu --large --legacy
```

Hai lượt đo lớn dùng ảnh nhiễu được tạo với cùng hạt giống. Nên chuẩn bị ít nhất 1 GB trống. Các tệp đo được giữ trong thư mục đã chọn. Trên Linux, chương trình in thêm RSS đỉnh. Trên Windows có thể theo dõi bộ nhớ ở Task Manager. Thời gian, kích thước và RSS có thể thay đổi theo hệ thống.

Để chạy bài trình duyệt riêng, cài các thành phần thử tùy chọn trong môi trường thử nghiệm.

```bat
python -m pip install playwright
python -m playwright install chromium
python -m tests.browser
```

Để thử tìm kiếm thủ công, mở `ket-qua\search\text.pdf` trong trình đọc hỗ trợ tìm kiếm, dùng Ctrl+F rồi Ctrl+A và Ctrl+C. Bản đo sử dụng hai dòng chữ từ tests/sample.json. Bộ minh họa example bổ sung cả nhãn trong bảng.

## Tài liệu kỹ thuật đã đối chiếu

- [Google Drive API · tải và xuất tệp](https://developers.google.com/workspace/drive/api/guides/manage-downloads) và [OAuth cho ứng dụng cài trên máy](https://developers.google.com/identity/protocols/oauth2/native-app).
- [img2pdf · bảng nhúng ảnh và nén](https://pypi.org/project/img2pdf/), [PyMuPDF · chế độ chữ ẩn](https://github.com/pymupdf/PyMuPDF/blob/1.26.6/docs/shape.rst) và [lưu tăng dần](https://github.com/pymupdf/PyMuPDF/blob/1.26.6/docs/document.rst).
- [pikepdf · kiểm tra cấu trúc và luồng](https://github.com/pikepdf/pikepdf/blob/main/src/pikepdf/_methods.py), [FFmpeg · chọn luồng](https://ffmpeg.org/ffmpeg.html#Stream-selection).
