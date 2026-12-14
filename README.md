# Drive Media Downloader

Ứng dụng Python chạy cục bộ trên Windows để lưu video, PDF và tài liệu được phép tải từ Google Drive. Có thể ghép PNG/JPEG thành PDF có lớp chữ từ dữ liệu tọa độ hoặc Tesseract. Giao diện tiếng Việt, nền tối, không dùng CDN.

## Bắt đầu trên Windows 10/11

1. Cài Python 3.12 x64 từ [python.org](https://www.python.org/downloads/windows/). Bật tùy chọn thêm Python vào PATH. Giữ thành phần Tcl/Tk nếu muốn dùng hộp thoại chọn thư mục. Nên dùng Python 3.11–3.13 x64.
2. Giải nén **toàn bộ** ZIP vào thư mục có quyền ghi. Mở Terminal tại thư mục chứa `app.py`. Không chạy riêng tệp Python trong cửa sổ xem ZIP.
3. Cài thư viện và khởi động.

```bat
pip install -r requirements.txt
python app.py
```

Có thể dùng `python -m pip install -r requirements.txt` để bảo đảm cài đúng Python. Người dùng môi trường ảo có thể chạy `python -m venv .venv`, sau đó `.venv\Scripts\activate.bat` trong CMD trước khi cài. Các lần sau có thể bấm đúp `start.bat`. Tệp này ưu tiên `.venv` trong thư mục dự án và không tự cài phần mềm.

Trình duyệt mở địa chỉ [http://127.0.0.1:5000](http://127.0.0.1:5000). Nếu cổng đang bận, chạy `python app.py --port 5050`. Dùng đúng địa chỉ 127.0.0.1 và cổng in ở terminal. Dùng `--no-browser` để không tự mở tab. Nhấn Ctrl+C trong terminal để hủy tác vụ và đóng máy chủ. Đóng tab không dừng hàng đợi.

### Thử trong một phút, không cần tài khoản

1. Chọn **Tệp trên máy** → **Chọn tệp** → `example\mau.json`. Giữ cùng thư mục với `trang-1.png` và `chu-1.json`.
2. Chọn **Lossless**, giữ **Text Layer** bật và **OCR dự phòng** tắt. Chọn thư mục đích, nhấn **Thêm vào hàng đợi**.
3. Chọn tác vụ đã xong rồi **Mở tệp**. Dùng Ctrl+F tìm “Giới thiệu khóa học”, thử bôi đen và sao chép “Lập trình Back-end là gì?”.

Nếu thiếu Tk, dán đường dẫn tuyệt đối đến nguồn hoặc thư mục đích. Mặc định ứng dụng lưu vào `Downloads\Drive Media Downloader` trong thư mục người dùng. Tên trùng được thêm (1), (2)… Chỉ mở các tệp bạn tin cậy.

## Kết nối Google Drive

Bật **Google Drive API** trong [Google Cloud Console](https://console.cloud.google.com/apis/library/drive.googleapis.com) của dự án do bạn kiểm soát. Cần một trong hai phương thức dưới đây. Không dán cookie trình duyệt. Không gửi khóa hoặc tệp OAuth cho người khác.

### Tệp riêng tư và tệp được chia sẻ

1. Trong Google Auth Platform, cấu hình màn hình đồng ý, khai báo người dùng thử nếu dự án ở chế độ thử nghiệm. Đăng ký phạm vi `https://www.googleapis.com/auth/drive.readonly`. Phạm vi này cho phép đọc các tệp mà tài khoản có thể truy cập. Ứng dụng chỉ yêu cầu ID bạn nhập. Quản trị viên tổ chức có thể giới hạn cấp quyền.
2. Tạo OAuth Client **Desktop app**. Tải JSON của ứng dụng, lưu riêng trong thư mục cá nhân có quyền truy cập hạn chế, bên ngoài dự án.
3. Trong PowerShell tại thư mục dự án, đặt biến môi trường cho phiên hiện hành trước khi chạy. Thay đường dẫn bằng tệp thật.

```powershell
$env:DRIVE_CLIENT_JSON = "D:\CaNhan\drive-desktop.json"
python app.py
```

4. Mở **Google Drive → Quyền truy cập Drive → Đăng nhập Google**, duyệt yêu cầu trong trình duyệt. Quay lại Dashboard sau khi Google chuyển về địa chỉ cục bộ. Nếu cấu hình bằng biến phiên, cần chạy từ đúng terminal đó.
5. Dán liên kết hoặc ID. Tách bằng xuống dòng, dấu phẩy hoặc khoảng trắng. Hỗ trợ đường dẫn Drive, Docs, Sheets và Slides thông dụng, kể cả tham số resourcekey. Không hỗ trợ tải cả thư mục.

Dùng OAuth với PKCE và state dùng một lần, hết hạn sau 5 phút. Token truy cập và token làm mới chỉ ở RAM. **Ngắt kết nối** xóa phiên cục bộ. Có thể thu hồi quyền đã cấp ở [trang kết nối tài khoản Google](https://myaccount.google.com/connections). Không ngắt kết nối khi đang tải nếu muốn tác vụ tiếp tục.

### Tệp công khai

Tạo API key của dự án đã bật Drive API và giới hạn khóa cho Drive API. Mở **Quyền truy cập Drive**, nhập khóa rồi nhấn **Kết nối**. Cũng có thể truyền qua biến môi trường `DRIVE_API_KEY`. Khóa chỉ nhận diện dự án. Nếu Drive yêu cầu danh tính người dùng, hãy đăng nhập OAuth. Trạng thái “Tệp công khai” xác nhận đã nhận khóa, tính hợp lệ được kiểm tra ở yêu cầu đầu tiên.

### Quyền và loại tệp

| Nguồn | Xử lý |
|---|---|
| PDF gốc | Drive v3 files.get với alt=media. Kiểm tra kích thước, checksum nếu có, cấu trúc và số trang. Giữ từng byte khi không thêm OCR. |
| Google Docs, Sheets, Slides, Drawings | files.export sang PDF. Gắn nhãn Reconstructed PDF. Google giới hạn bản xuất ở 10 MB. Bố cục tùy bộ xuất của Google. |
| DOCX, XLSX, PPTX trên Drive | Cần [LibreOffice](https://www.libreoffice.org/download/download-libreoffice/) cài riêng. Chuyển cục bộ với hồ sơ tạm. Chỉ dùng tài liệu tin cậy. Tài liệu có macro VBA bị từ chối. Phông chữ thiếu có thể làm thay đổi phân trang. |
| PNG, JPEG | Dùng tệp ảnh gốc. Ảnh riêng lẻ tạo một trang. Dùng manifest cục bộ để ghép nhiều trang. |
| Video | Tải bản người dùng được phép tải. Kiểm tra phân đoạn, kích thước, checksum và luồng bằng FFmpeg. |

Nếu Google không xác nhận `capabilities.canDownload=true`, tác vụ dừng. Ứng dụng không lấy dữ liệu xem trước, không dùng khóa đóng gói sẵn và không thử chuyển một lỗi video thành lượt tải tài liệu. Tài liệu chỉ cho xem, tệp có mật khẩu, nội dung DRM hoặc không được cấp quyền xử lý nằm ngoài phạm vi. Chỉ đưa vào chế độ cục bộ các tệp và dữ liệu chữ bạn có quyền lưu và xử lý.

## Chọn chất lượng

| Chế độ | Hành vi |
|---|---|
| Tốt nhất · tự động | Ưu tiên PDF gốc. Nếu là tài liệu có hỗ trợ xuất hoặc ảnh, dùng nguồn được cấp và ghi rõ loại đầu ra. |
| Original PDF | Chỉ nhận PDF gốc, giữ nguyên font, vector, liên kết, đánh dấu, chú thích, metadata, chữ ký và lớp chữ. Tắt bổ sung OCR. Từ chối khi không có PDF gốc. |
| Lossless | Giữ nguyên số pixel, nhúng JPEG tương thích và PNG không trong suốt phù hợp trực tiếp. Ảnh có alpha dùng mặt nạ và nén không mất dữ liệu. |
| High Quality | Ưu tiên độ trung thực, không giảm kích thước, không làm nét nhân tạo. Với PNG/JPEG được hỗ trợ, kết quả có thể giống Lossless. |
| Balanced | Nén lại các luồng Flate và tối ưu cấu trúc bản tái tạo. Chỉ dùng kết quả khi dung lượng giảm. |
| Compact | Với ảnh RGB hoặc xám phù hợp, thử JPEG 88 không giảm mẫu màu. Chỉ dùng nếu nhỏ hơn. Có thể mất chi tiết. Không ép nén ảnh có alpha hoặc hồ sơ ICC. |
| Text Layer | Tạo chữ vô hình trên nền ảnh từ JSON có tọa độ. Tắt để không tạo lớp mới. Chữ đã có trong PDF luôn được giữ lại. |
| OCR dự phòng | Tùy chọn. Chỉ dùng khi trang không có chữ trích xuất được hoặc JSON không dùng được. Nếu thêm chữ vào PDF có sẵn, bản lưu mang nhãn Reconstructed PDF. |

Các chế độ ảnh áp dụng khi tạo lại PDF. Khi đã có PDF gốc, ứng dụng luôn giữ nguyên nếu không cần bổ sung OCR. Muốn lưu cả bản gốc và bản có OCR, tải lần đầu ở **Original PDF**, sau đó xử lý bản đã lưu ở chế độ **Tự động** với OCR. PDF có chữ ký hoặc hạn chế xử lý có thể bị từ chối ở bước tạo bản có OCR. Tên bản tái tạo có hậu tố `- reconstructed`.

Ảnh được đọc theo dữ liệu nhị phân. Thứ tự ưu tiên khổ giấy là `size_pt` từng trang, lựa chọn giao diện, DPI đáng tin cậy trong ảnh. Thiếu dữ liệu kích thước sẽ dùng giả định 150 DPI để bố trí và ghi cảnh báo. Công thức DPI hiệu dụng là số pixel × 72 / chiều dài trang tính bằng pt. Nếu tỷ lệ lệch nhẹ do làm tròn, có thể điều chỉnh chiều cao để khớp ảnh. Lệch trên 1,2% sẽ dừng. Không upscale hoặc cắt ảnh. Ảnh có hướng EXIF không chuẩn cần được chuẩn hóa trước. Ảnh quá nhỏ khi phóng lớn vẫn có thể mờ.

### PDF từ nhiều ảnh và tọa độ chữ

Dùng **Tệp trên máy** để mở manifest UTF-8 như `example\mau.json`. Ví dụ hai trang có khổ khác nhau được khai báo như sau.

```json
{
  "count": 2,
  "layout": "yxhw",
  "pages": [
    {"index": 1, "image": "01.png", "text": "01.json", "size_pt": [720, 405]},
    {"index": 2, "image": "02.jpg", "size_pt": [612, 792]}
  ]
}
```

- `count` là tổng trang đã xác nhận. `index` bắt đầu từ 1 và phải tăng liên tục. Nếu thiếu trang, sai thứ tự, ảnh hỏng hoặc sai SHA-256, ứng dụng dừng và không lưu bản dở dang. Trang trắng hợp lệ vẫn được giữ. Có thể thêm `sha256` dạng hex chữ thường cho từng ảnh.
- Các đường dẫn phải nằm trong thư mục manifest hoặc thư mục con. Mỗi `text` là đường dẫn đến JSON của một trang, có thể bỏ qua. Mảng ngoài gồm mã nguồn chưa xác định, chiều rộng, chiều cao và các khối chữ. Phần tử đầu không được dùng để tính DPI.
- Với `yxhw`, mỗi từ có dạng `[[y, x, cao, rộng], "Giới"]` tính từ góc trên trái. `xywh` dùng x, y, rộng, cao. Có thể đặt riêng từng trang. `auto` kiểm tra biên, tỷ lệ và vị trí từ cùng dòng. Khi không phân biệt được, lớp chữ đó sẽ bị bỏ qua kèm cảnh báo hoặc chuyển OCR nếu đã bật. Tiền tố XSSI ở đầu được loại trước khi đọc JSON.
- Giữ thứ tự nguồn và bỏ các cặp chữ–tọa độ trùng nhau. Nên kiểm tra vùng chọn sau khi tạo. Hỗ trợ tiếng Việt, Anh và nhiều ký tự Unicode. Từ thiếu glyph được cảnh báo, bố cục chữ dọc, chữ viết từ phải sang trái và bảng phức tạp có thể cần hiệu chỉnh. Lớp chữ không tự tăng độ nét của ảnh.
- Giới hạn mỗi JSON đầu vào 8 MiB, mỗi tài liệu 20.000 trang, mỗi ảnh 85 triệu pixel và 30.000 từ mỗi trang. Dữ liệu chữ sai có thể làm trang đó không tìm kiếm được. Chọn **Đối chiếu số trang** nếu biết tổng số trang từ nguồn độc lập.

### OCR tùy chọn

Cài Tesseract 5 cho Windows theo [tài liệu Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html). Chọn gói `vie` và `eng`, thêm thư mục chương trình vào PATH nếu cần. Kiểm tra bằng `tesseract --list-langs`. Khởi động lại ứng dụng, bật **Text Layer → OCR dự phòng** và chọn ngôn ngữ. Nếu phần mềm hoặc ngôn ngữ bị thiếu khi cần OCR, tác vụ báo lỗi để bạn quyết định cài thêm hoặc tắt. Không gửi ảnh cho dịch vụ OCR. Có thể nhận dạng sai chữ nhỏ, dấu và công thức. Trang đã có một phần chữ sẽ không được OCR chồng thêm.

### Video, hàng đợi và dung lượng

**Tốt nhất** giữ nguyên video, mọi luồng âm thanh và dữ liệu gốc. 1080p, 720p và 360p giới hạn chiều cao bằng chuyển mã H.264/AAC trên máy nếu bản nguồn cao hơn. Quá trình dùng luồng hình chính và các luồng âm thanh, không giữ mọi phụ đề, track phụ hay metadata. FFmpeg đi cùng gói imageio-ffmpeg cho Windows x64. Drive API không cung cấp danh sách biến thể phát, vì vậy các mức này đều tải toàn bộ tệp gốc trước.

Tối đa 50 liên kết mỗi lượt, 100 tác vụ trong danh sách, 1–16 luồng cho video. Hàng đợi xử lý một tệp mỗi lần. Khi thiếu checksum hoặc máy chủ bỏ qua phép thử Range, dùng một luồng. Nếu một đoạn đã tải bị ngắt, chỉ nối khi khớp Content-Range. Có tối đa hai lần thử lại sau yêu cầu đầu, timeout mạng 18 giây mỗi thao tác. Tôn trọng Retry-After, dừng để người dùng thử sau khi máy chủ yêu cầu đợi hơn 60 giây. Không khôi phục tệp tạm qua lần thoát chương trình.

Chọn từng tác vụ để xem thông tin, tốc độ tải trung bình, ETA tải và tối đa 150 dòng nhật ký gần nhất. ETA bỏ trống khi không đủ dữ liệu hoặc đã chuyển sang bước xử lý. Thông tin DPI của PDF có sẵn chỉ hiện khi có ảnh đơn phủ gần hết trang. Mỗi tác vụ tạo thư mục tạm riêng trên ổ đích, nên để trống ít nhất 2–3 lần kích thước tệp dự kiến. Hủy có thể phải chờ một lệnh thư viện hoặc một lần đọc mạng kết thúc. **Dọn đã xong** chỉ dọn các mục đã kết thúc, giữ tệp đã lưu.

## Bảo mật và giới hạn

Máy chủ chỉ lắng nghe 127.0.0.1. Giao diện kiểm tra Host, Origin và mã phiên, chặn yêu cầu khác nguồn. Không đưa máy chủ lên Internet. Chỉ chạy trên máy cá nhân tin cậy. Không sử dụng máy tính công cộng để xử lý tài liệu riêng tư. Tùy chọn luồng, độ phân giải, khổ giấy và thư mục đích lưu trong localStorage. Không lưu URL, cookie, khóa hoặc token trong cấu hình. JSON OAuth do người dùng quản lý riêng. Ứng dụng không ghi nội dung HTTP vào nhật ký.

Google không luôn cung cấp tổng trang độc lập. Kiểm tra cấu trúc và số trang đầu ra không thể xác minh rằng một PDF vốn đã thiếu nội dung trước khi tải là đầy đủ. Bộ kiểm tra nghiêm ngặt có thể từ chối tệp mà trình đọc tự sửa được. Nếu có số trang chính xác, hãy nhập để đối chiếu. Một số tài liệu bị giới hạn xuất, video có codec lạ hoặc tệp cần xin quyền có thể không xử lý được.

## Cấu trúc và kiểm thử

- `app.py` khởi động máy chủ và API cục bộ. `web/` chứa HTML, CSS, JavaScript và biểu tượng.
- `auth.py`, `drive.py` quản lý quyền và tải. `queue_manager.py`, `core.py` xử lý tác vụ, hủy và ghi tệp.
- `documents.py`, `text_layer.py`, `fonts/` xử lý trang, Unicode và OCR. `office.py`, `video.py` gọi công cụ cục bộ. `picker.py` mở hộp thoại Windows.
- `example/` có bộ dữ liệu minh họa. `tests/` chứa kiểm thử và công cụ đo. Xem [báo cáo](TEST_REPORT.md), [so sánh](COMPARISON.md), [nhật ký thay đổi](CHANGELOG.md) và [giấy phép](THIRD_PARTY.md).

Chạy `python -m unittest discover -v`. Phần OCR thực sẽ được bỏ qua nếu thiếu Tesseract hoặc vie/eng. Kiểm tra giao diện riêng bằng `python -m tests.browser` sau khi cài Playwright và trình duyệt Chromium trong môi trường kiểm thử. Các lệnh đo được mô tả trong báo cáo.
