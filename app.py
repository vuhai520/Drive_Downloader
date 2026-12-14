import urllib.request
import urllib.parse
import json
import re
import threading
import math
import shutil
import os
import sys
import time
import http.server
import webbrowser

# Lock for multi-threaded state management
tracker_lock = threading.Lock()

class QueueItem:
    def __init__(self, item_id: str, drive_url: str, cookie_header: str, preferred_quality: str, threads: int):
        self.id = item_id
        self.drive_url = drive_url
        self.cookie_header = cookie_header
        self.preferred_quality = preferred_quality
        self.threads = threads
        
        self.title = "Đang chờ..."
        self.filename = ""
        self.status = "waiting"  # waiting, fetching, downloading, completed, failed, cancelled
        self.total_size = 0
        self.downloaded_bytes = 0
        self.start_time = 0.0
        self.end_time = 0.0
        self.error_message = ""
        self.logs = []
        self.cancel_event = threading.Event()
        self.speed = 0.0  # Bytes per second
        self.eta = 0.0  # Seconds
        
    def add_log(self, msg: str):
        timestamp = time.strftime("[%H:%M:%S]")
        log_line = f"{timestamp} {msg}"
        try:
            print(log_line)
        except UnicodeEncodeError:
            try:
                encoding = sys.stdout.encoding or 'ascii'
                safe_line = log_line.encode(encoding, errors='replace').decode(encoding)
                print(safe_line)
            except Exception:
                pass
        self.logs.append(log_line)

    def to_dict(self):
        return {
            "id": self.id,
            "drive_url": self.drive_url,
            "title": self.title,
            "filename": self.filename,
            "status": self.status,
            "total_size": self.total_size,
            "downloaded_bytes": self.downloaded_bytes,
            "speed": self.speed,
            "eta": self.eta,
            "error_message": self.error_message,
            "logs": self.logs
        }

# Global queue management
download_queue = []
active_queue_item = None

def parse_cookies_to_header(cookies_input: str) -> str:
    """Robust cookie parser supporting raw cookie header, JSON, and Netscape format."""
    cookies_input = cookies_input.strip()
    if not cookies_input:
        return ""
    
    # 1. Check if it's JSON
    if (cookies_input.startswith('[') and cookies_input.endswith(']')) or (cookies_input.startswith('{') and cookies_input.endswith('}')):
        try:
            data = json.loads(cookies_input)
            cookies_list = []
            if isinstance(data, dict) and "cookies" in data:
                cookies_list = data["cookies"]
            elif isinstance(data, list):
                cookies_list = data
            
            parts = []
            for item in cookies_list:
                if isinstance(item, dict):
                    name = item.get("name")
                    value = item.get("value")
                    if name and value is not None:
                        parts.append(f"{name}={value}")
            if parts:
                return "; ".join(parts)
        except Exception:
            pass # Try other parsers
            
    # 2. Check if it's Netscape cookies.txt format
    if "Netscape" in cookies_input or "\t" in cookies_input:
        parts = []
        lines = cookies_input.splitlines()
        for line in lines:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            tokens = line.split('\t')
            if len(tokens) >= 7:
                name = tokens[5]
                value = tokens[6]
                parts.append(f"{name}={value}")
        if parts:
            return "; ".join(parts)
            
    # 3. Handle raw Cookie header or simple format
    cookies_input = cookies_input.replace('\r', '').replace('\n', ' ').strip()
    if cookies_input.lower().startswith("cookie:"):
        cookies_input = cookies_input[7:].strip()
    return cookies_input

def extract_file_id(url: str) -> str:
    """Extracts the Google Drive file ID from a URL or returns input if it looks like an ID."""
    url = url.strip()
    # Patterns to match standard drive share links and doc links (/d/ or /file/d/ etc.)
    match = re.search(r'/[dD]/([a-zA-Z0-9_-]{28,}|[a-zA-Z0-9_-]{19,})', url)
    if match:
        return match.group(1)
    # uc?id= or open?id= or download?id=
    match = re.search(r'[?&]id=([a-zA-Z0-9_-]{28,}|[a-zA-Z0-9_-]{19,})', url)
    if match:
        return match.group(1)
    # docid=
    match = re.search(r'[?&]docid=([a-zA-Z0-9_-]{28,}|[a-zA-Z0-9_-]{19,})', url)
    if match:
        return match.group(1)
    # Fallback to returning ID itself if matching character set
    if len(url) >= 19 and re.match(r'^[a-zA-Z0-9_-]+$', url):
        return url
    return url

def get_video_info(video_id: str, cookie_header: str) -> dict:
    """Queries the Google Workspace video playback API to retrieve streaming info."""
    url = f"https://content-workspacevideo-pa.googleapis.com/v1/drive/media/{video_id}/playback?key=AIzaSyDVQw45DwoYh632gvsP5vPDqEKvb-Ywnb8"
    req = urllib.request.Request(url)
    req.add_header('Referer', 'https://drive.google.com/')
    req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
    if cookie_header:
        req.add_header('Cookie', cookie_header)
        
    try:
        with urllib.request.urlopen(req) as response:
            data = response.read().decode('utf-8')
            return json.loads(data)
    except urllib.error.HTTPError as e:
        error_body = e.read().decode('utf-8', errors='ignore')
        try:
            error_json = json.loads(error_body)
            error_msg = error_json.get("error", {}).get("message", error_body)
        except Exception:
            error_msg = error_body or str(e)
        raise Exception(f"Google API Error {e.code}: {error_msg}")
    except Exception as e:
        raise Exception(f"Không thể kết nối đến Google Playback API: {str(e)}")

def parse_streams(video_info: dict) -> tuple:
    """Parses API response to extract title and all stream formats."""
    title = video_info.get("mediaMetadata", {}).get("title") or "Unknown_Video.mp4"
    
    # Robustly locate format streaming data
    streaming_data = {}
    sd = video_info.get("mediaStreamingData") or {}
    if "progressiveTranscodes" in sd or "adaptiveTranscodes" in sd:
        streaming_data = sd
    elif "formatStreamingData" in sd:
        streaming_data = sd["formatStreamingData"]
    else:
        streaming_data = video_info.get("formatStreamingData") or {}
        
    streams = []
    
    # 1. Parse progressive transcodes (combined video and audio)
    for index, item in enumerate(streaming_data.get("progressiveTranscodes", [])):
        url = item.get("url")
        if not url:
            continue
        meta = item.get("transcodeMetadata") or item
        width = meta.get("width")
        height = meta.get("height")
        quality = f"{height}p (Video + Âm thanh)" if height else f"Progressive {index+1}"
        mime_type = meta.get("mimeType") or ""
        ext = "mp4"
        if "webm" in mime_type.lower():
            ext = "webm"
            
        size = None
        if "contentLength" in meta:
            try:
                size = int(meta["contentLength"])
            except ValueError:
                pass
                
        streams.append({
            "type": "progressive",
            "is_audio": False,
            "url": url,
            "itag": item.get("itag"),
            "quality": quality,
            "resolution": f"{width}x{height}" if width and height else "unknown",
            "mime_type": mime_type,
            "ext": ext,
            "filesize": size,
            "fps": meta.get("videoFps")
        })
        
    # 2. Parse adaptive transcodes (separate video-only or audio-only)
    for index, item in enumerate(streaming_data.get("adaptiveTranscodes", [])):
        url = item.get("url")
        if not url:
            continue
        meta = item.get("transcodeMetadata") or item
        width = meta.get("width")
        height = meta.get("height")
        mime_type = meta.get("mimeType") or ""
        
        is_audio = "audio" in mime_type.lower()
        
        quality = ""
        ext = "mp4"
        if is_audio:
            quality = "Chỉ Âm thanh (Audio Only)"
            ext = "m4a" if "mp4" in mime_type.lower() else "webm"
        else:
            quality = f"{height}p (Chỉ Video - Video Only)" if height else f"Adaptive Video {index+1}"
            ext = "mp4" if "mp4" in mime_type.lower() else "webm"
            
        size = None
        if "contentLength" in meta:
            try:
                size = int(meta["contentLength"])
            except ValueError:
                pass
                
        streams.append({
            "type": "adaptive",
            "is_audio": is_audio,
            "url": url,
            "itag": item.get("itag"),
            "quality": quality,
            "resolution": f"{width}x{height}" if width and height else "audio",
            "mime_type": mime_type,
            "ext": ext,
            "filesize": size,
            "fps": meta.get("videoFps")
        })
        
    return title, streams

def get_document_title(file_id: str, cookie_header: str) -> str:
    """Fetches the Google Drive view page and extracts the file title from the <title> tag."""
    url = f"https://drive.google.com/file/d/{file_id}/view"
    req = urllib.request.Request(url)
    req.add_header('Referer', 'https://drive.google.com/')
    req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
    if cookie_header:
        req.add_header('Cookie', cookie_header)
        
    try:
        with urllib.request.urlopen(req) as response:
            html = response.read().decode('utf-8', errors='replace')
            match = re.search(r'<title>(.*?)</title>', html, re.IGNORECASE)
            if match:
                title = match.group(1).strip()
                # Clean Google suffixes
                for suffix in (" - Google Drive", " - Google Docs", " - Google Sheets", " - Google Slides"):
                    if title.endswith(suffix):
                        title = title[:-len(suffix)].strip()
                return title
    except Exception as e:
        print(f"[DEBUG] Error fetching document title: {e}")
    return f"document_{file_id}"

def download_document_as_pdf(file_id: str, cookie_header: str, tracker: QueueItem):
    """Downloads all pages of a restricted PDF/document using viewerng/image and compiles into a PDF."""
    global tracker_lock
    import shutil
    import json
    try:
        from PIL import Image
    except ImportError:
        raise Exception("Thư viện Pillow (PIL) không được cài đặt trên máy chủ để ghép trang tài liệu.")
        
    import tempfile
    temp_dir = tempfile.mkdtemp(prefix="drive_pdf_", dir=os.getcwd())
    
    pages_downloaded = []
    
    try:
        with tracker_lock:
            tracker.status = "downloading"
            tracker.start_time = time.time()
            tracker.downloaded_bytes = 0
            tracker.speed = 0.0
            tracker.eta = 0.0
            tracker.error_message = ""
            tracker.logs = []
            
        tracker.add_log(f"Bắt đầu tải các trang tài liệu: {tracker.filename}")
        
        # 1. Fetch the Google Drive view page
        url = f"https://drive.google.com/file/d/{file_id}/view"
        headers = {
            'Referer': 'https://drive.google.com/',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }
        if cookie_header:
            headers['Cookie'] = cookie_header
            
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req) as response:
            html = response.read().decode('utf-8', errors='replace')
            
        # 2. Extract upload URL
        regex_url = r'https://drive\.google\.com/viewer(?:ng)?/upload\?[^"\s]+'
        match = re.search(regex_url, html)
        if not match:
            # Try searching for relative paths
            match_rel = re.search(r'/viewer(?:ng)?/upload\?[^"\s]+', html)
            if match_rel:
                upload_url = "https://drive.google.com" + match_rel.group(0)
            else:
                raise Exception("Không tìm thấy viewer session. Vui lòng kiểm tra Cookie hoặc quyền truy cập tài liệu.")
        else:
            upload_url = match.group(0)
            
        # Clean unicode characters or html entities in URL if any
        upload_url = upload_url.replace('\\u003d', '=').replace('\\u0026', '&').replace('&amp;', '&')
        
        tracker.add_log("Đang khởi tạo session xem tài liệu...")
        
        # 3. POST request to viewer/upload to initialize session
        post_req = urllib.request.Request(upload_url, data=b"", headers=headers, method="POST")
        with urllib.request.urlopen(post_req) as post_resp:
            post_data = post_resp.read().decode('utf-8', errors='replace')
            
        def decode_viewer(text):
            return json.loads(re.sub(r"^[\s\ufeff]*\)\s*\]\s*\}\s*'\s*,?\s*", "", text))

        session_data = decode_viewer(post_data)
        
        img_path = session_data.get("img")
        meta_path = session_data.get("meta")
        
        if not img_path:
            raise Exception("Không thể khởi tạo đường dẫn tải ảnh tài liệu.")
            
        # 4. Use the viewer's own per-page image URL. Keep session parameters intact.
        import io
        import hashlib
        import zlib
        from http.client import IncompleteRead
        from urllib.error import HTTPError, URLError
        from PIL import PdfParser as pdf

        def stopped():
            if tracker.cancel_event.is_set() or tracker.status == "cancelled":
                raise InterruptedError("Đã hủy tải tài liệu.")

        def request_viewer(path):
            if path.startswith(("viewer/", "viewerng/")):
                path = "/" + path
            address = urllib.parse.urljoin(upload_url, path)
            req = urllib.request.Request(address, headers={k: v for k, v in headers.items() if k != "Cookie"})
            if cookie_header and urllib.parse.urlsplit(address).netloc == urllib.parse.urlsplit(upload_url).netloc:
                req.add_unredirected_header("Cookie", cookie_header)
            return req

        def count_pages(data):
            for key in ("pages", "pageCount", "totalPages", "numPages"):
                value = data.get(key)
                if isinstance(value, list) and value:
                    return len(value)
                if str(value).isdigit() and int(value) > 0:
                    return int(value)
            return 0

        meta_json = {}
        if meta_path:
            try:
                with urllib.request.urlopen(request_viewer(meta_path), timeout=30) as meta_resp:
                    meta_json = decode_viewer(meta_resp.read().decode("utf-8-sig"))
            except Exception as exc:
                tracker.add_log(f"[WARN] Không đọc được metadata. {exc}")
        if not isinstance(meta_json, dict):
            meta_json = {}
        total_pages = count_pages(meta_json) or count_pages(session_data)
        tracker.add_log(f"Tổng số trang: {total_pages}" if total_pages else
                        "Chưa có tổng số trang. Tiếp tục tải động như bản gốc.")

        def image_request(index, width):
            u = urllib.parse.urlsplit(img_path.replace("&amp;", "&"))
            # Do not decode and re-encode the signed query. Only set page and,
            # for an optional higher-resolution rendition, width.
            skip = {"page"} if width is None else {"page", "w"}
            query = [part for part in u.query.split("&") if part and part.split("=", 1)[0] not in skip]
            query.append(f"page={index}")
            if width is not None:
                query.append(f"w={width}")
            return request_viewer(u._replace(query="&".join(query), fragment="").geturl())

        class ViewerEnd(ValueError):
            pass

        def fetch_image(index, width):
            for attempt in range(3):
                stopped()
                try:
                    with urllib.request.urlopen(image_request(index, width), timeout=30) as response:
                        if response.status != 200:
                            raise ValueError(f"HTTP {response.status}")
                        data = response.read()
                        if "html" in response.info().get("Content-Type", "").lower() or data.lstrip().lower().startswith((b"<!doctype html", b"<html")):
                            raise ViewerEnd("Phản hồi HTML thay vì ảnh.")
                        expected = response.info().get("Content-Length", "")
                        if str(expected).isdigit() and int(expected) != len(data):
                            raise IncompleteRead(b"")
                    with Image.open(io.BytesIO(data)) as im:
                        if im.format == "PNG":
                            im.verify()
                    with Image.open(io.BytesIO(data)) as im:
                        im.load()
                        return im.size, im.format, data
                except HTTPError as exc:
                    exc.close()
                    if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                        raise
                except (TimeoutError, ConnectionError, URLError, IncompleteRead):
                    if attempt == 2:
                        raise
                tracker.add_log(f"Thử lại trang {index+1} ({attempt+1}/2)…")
                tracker.cancel_event.wait(0.6 * (attempt+1))

        def best_page(index):
            # First request the image exactly as advertised, without forcing w=2000.
            # Keep that response on ties. Never resize or sharpen locally.
            best = None
            for width in (None, 4096, 2000):
                if best and best[0][0] >= (width or 0):
                    break
                try:
                    candidate = fetch_image(index, width)
                except InterruptedError:
                    raise
                except HTTPError as exc:
                    if exc.code in (401, 403, 429):
                        if best:
                            break
                        raise
                    if width == 2000 and not best:
                        raise
                    continue
                except (OSError, ValueError, SyntaxError, IncompleteRead):
                    if width == 2000 and not best:
                        raise
                    continue
                (w, h), fmt, data = candidate
                if best is None:
                    best = candidate
                else:
                    bw, bh = best[0]
                    if w >= bw and h >= bh and w*h > bw*bh and abs(w*bh-h*bw) <= .015*w*bh:
                        best = candidate
                del candidate, data
            return best

        # 5. Keep the backend bytes unchanged until the PDF writer consumes them.
        page_index = 0
        uncertain_end = False
        while not total_pages or page_index < total_pages:
            stopped()
            if tracker.cancel_event.wait(.3):
                stopped()
            try:
                (w, h), fmt, data = best_page(page_index)
            except ViewerEnd:
                if not total_pages and page_index:
                    uncertain_end = True
                    break
                raise RuntimeError(f"Trang {page_index+1} trả về HTML thay vì ảnh.")
            except HTTPError as exc:
                if not total_pages and page_index and exc.code in (400, 404, 410, 416):
                    uncertain_end = exc.code == 400
                    break
                raise RuntimeError(f"Trang {page_index+1} trả về HTTP {exc.code}.") from exc
            except InterruptedError:
                raise
            except Exception as exc:
                raise RuntimeError(f"Không lấy được ảnh trang {page_index+1}. {exc}") from exc

            page_path = os.path.join(temp_dir, f"page_{page_index:05d}.img")
            with open(page_path, "wb") as output:
                output.write(data)
            pages_downloaded.append(page_path)
            with tracker_lock:
                tracker.downloaded_bytes += len(data)
                tracker.speed = tracker.downloaded_bytes / max(.01, time.time()-tracker.start_time)
            del data
            page_index += 1
            progress = f" ({page_index*100//total_pages}%)" if total_pages else ""
            tracker.add_log(f"Trang {page_index}/{total_pages or '?'}{progress} · {fmt} · {w} × {h} px")
            if not total_pages and page_index == 500:
                uncertain_end = True
                break

        if not pages_downloaded or (total_pages and len(pages_downloaded) != total_pages):
            raise RuntimeError("Thiếu trang, chưa xuất PDF.")
        if not total_pages:
            tracker.add_log("[WARN] Trình xem không cho biết tổng số trang. Hãy đối chiếu trang cuối.")

        # 6. Use Pillow's PDF object writer, not Image.save(..., 'PDF'), which
        # sends RGB images through JPEG compression again.
        def write_image(doc, raw):
            name = pdf.PdfName
            with Image.open(io.BytesIO(raw)) as im:
                w, h = im.size
                params = dict(Type=name("XObject"), Subtype=name("Image"),
                              Width=w, Height=h, BitsPerComponent=8,
                              ColorSpace=name("DeviceRGB"), Filter=name("FlateDecode"))
                if im.format == "JPEG":
                    payload = raw  # exact JPEG stream, including its original quantization tables
                    params["Filter"] = name("DCTDecode")
                    if im.mode == "L":
                        params["ColorSpace"] = name("DeviceGray")
                    elif im.mode == "CMYK":
                        params["ColorSpace"] = name("DeviceCMYK")
                        if "adobe" in im.info:
                            params["Decode"] = [1, 0] * 4
                elif (im.format == "PNG" and raw[25] in (0, 2) and raw[28] == 0
                      and "transparency" not in im.info):
                    # A standard noninterlaced gray/RGB PNG already contains a
                    # PDF-compatible Flate stream. Reuse its IDAT bytes directly.
                    blocks, offset = [], 8
                    while offset + 12 <= len(raw):
                        size = int.from_bytes(raw[offset:offset+4], "big")
                        tag = raw[offset+4:offset+8]
                        if tag == b"IDAT":
                            blocks.append(raw[offset+8:offset+8+size])
                        if tag == b"IEND":
                            break
                        offset += size + 12
                    payload = b"".join(blocks)
                    if not payload:
                        raise ValueError("PNG thiếu dữ liệu IDAT.")
                    colors = 1 if raw[25] == 0 else 3
                    if colors == 1:
                        params["ColorSpace"] = name("DeviceGray")
                    params["BitsPerComponent"] = raw[24]
                    params["DecodeParms"] = pdf.PdfDict(Predictor=15, Columns=w,
                                                       Colors=colors, BitsPerComponent=raw[24])
                else:
                    # For alpha, indexed and WebP images, compress decoded pixels
                    # losslessly and write a separate 8-bit alpha plane if needed.
                    if "A" in im.getbands() or "transparency" in im.info:
                        with im.convert("RGBA") as rgba:
                            alpha = rgba.getchannel("A").tobytes()
                        params["SMask"] = doc.write_obj(None, stream=zlib.compress(alpha),
                            Type=name("XObject"), Subtype=name("Image"), Width=w, Height=h,
                            BitsPerComponent=8, ColorSpace=name("DeviceGray"), Filter=name("FlateDecode"))
                        del alpha
                    with im.convert("RGB") as rgb:
                        payload = zlib.compress(rgb.tobytes())
                ref = doc.write_obj(None, stream=payload, **params)
                return ref, w, h, hashlib.sha256(payload).digest()

        def page_size(index, w, h):
            items = meta_json.get("pages")
            if isinstance(items, list) and index < len(items) and isinstance(items[index], dict):
                entry = items[index]
                pw, ph = entry.get("widthPt"), entry.get("heightPt")
                if entry.get("unit") in ("pt", "points"):
                    pw, ph = entry.get("width"), entry.get("height")
                if all(isinstance(n, (float, int)) and 0 < n <= 14400 for n in (pw, ph)):
                    return pw, ph
            # As in the original, do not invent a paper size without metadata.
            return w, h

        stopped()
        tracker.add_log("Đang ghép ảnh nguyên độ phân giải…")
        output_pdf = tracker.filename or f"document_{file_id}.pdf"
        if uncertain_end:
            output_pdf = os.path.splitext(output_pdf)[0] + ".partial.pdf"
        draft = os.path.join(temp_dir, "document.pdf")
        checks = []
        with pdf.PdfParser(filename=draft, mode="w+b") as doc:
            doc.start_writing()
            doc.write_header()
            refs = [doc.next_object_id(0) for _ in pages_downloaded]
            doc.pages.extend(refs)
            doc.write_catalog()
            for i, path in enumerate(pages_downloaded):
                stopped()
                with open(path, "rb") as source:
                    image_ref, w, h, digest = write_image(doc, source.read())
                pw, ph = page_size(i, w, h)
                scale = min(pw/w, ph/h)
                dw, dh = w*scale, h*scale
                transform = f"q {dw:.6f} 0 0 {dh:.6f} {(pw-dw)/2:.6f} {(ph-dh)/2:.6f} cm /Im Do Q\n"
                content = doc.write_obj(None, stream=transform.encode("ascii"))
                doc.write_page(refs[i], MediaBox=[0, 0, pw, ph], Contents=content,
                               Resources=pdf.PdfDict(XObject=pdf.PdfDict(Im=image_ref)))
                checks.append((w, h, digest))
                os.remove(path)
            doc.write_xref_and_trailer()

        with pdf.PdfParser(filename=draft, mode="rb") as saved:
            if len(saved.pages) != len(checks):
                raise RuntimeError("Số trang PDF sau khi ghép không khớp.")
            for i, ref in enumerate(saved.pages):
                stopped()
                page = saved.read_indirect(ref)
                stream = saved.read_indirect(page[b"Resources"][b"XObject"][b"Im"])
                actual = (stream.dictionary[b"Width"], stream.dictionary[b"Height"],
                          hashlib.sha256(stream.buf).digest())
                if actual != checks[i]:
                    raise RuntimeError(f"Ảnh trang {i+1} không khớp sau khi ghép.")
                saved.cached_objects.clear()
                del stream
        with tracker_lock:
            stopped()
            os.replace(draft, output_pdf)
            if uncertain_end:
                tracker.status = "failed"
                tracker.error_message = f"Chưa xác nhận trang cuối. Đã giữ {len(checks)} trang trong {output_pdf}."
                tracker.add_log("[WARN] " + tracker.error_message)
            else:
                tracker.status = "completed"
                tracker.add_log(f"Đã lưu {len(checks)} trang tại {os.path.abspath(output_pdf)}")
    except Exception as exc:
        with tracker_lock:
            if tracker.cancel_event.is_set() or tracker.status == "cancelled":
                tracker.status = "cancelled"
                tracker.add_log("Tải xuống đã bị hủy.")
            else:
                tracker.status = "failed"
                tracker.error_message = str(exc)
                tracker.add_log(f"[ERROR] {exc}")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

def get_stream_file_size(url: str) -> int:
    """Gets total size of stream using range request for 0-0 bytes."""
    req = urllib.request.Request(url)
    req.add_header('Range', 'bytes=0-0')
    req.add_header('Referer', 'https://drive.google.com/')
    req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
    try:
        with urllib.request.urlopen(req) as response:
            content_range = response.headers.get('Content-Range')
            if content_range:
                return int(content_range.split('/')[-1])
            content_length = response.headers.get('Content-Length')
            if content_length:
                return int(content_length)
    except Exception as e:
        print(f"[DEBUG] Error getting file size: {e}")
    return 0

def download_range_worker(url: str, start: int, end: int, part_path: str, tracker: QueueItem, chunk_size: int = 64 * 1024):
    """Worker thread downloading a byte-range chunk to a temporary part file."""
    req = urllib.request.Request(url)
    req.add_header('Range', f'bytes={start}-{end}')
    req.add_header('Referer', 'https://drive.google.com/')
    req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
    
    try:
        downloaded = 0
        if os.path.exists(part_path):
            downloaded = os.path.getsize(part_path)
            if downloaded >= (end - start + 1):
                # Already complete
                with tracker_lock:
                    tracker.downloaded_bytes += downloaded
                return
            else:
                # Resume
                req.add_header('Range', f'bytes={start + downloaded}-{end}')
        
        file_mode = 'ab' if downloaded > 0 else 'wb'
        with urllib.request.urlopen(req) as response:
            with open(part_path, file_mode) as f:
                while not tracker.cancel_event.is_set():
                    chunk = response.read(chunk_size)
                    if not chunk:
                        break
                    f.write(chunk)
                    with tracker_lock:
                        tracker.downloaded_bytes += len(chunk)
                        
    except Exception as e:
        with tracker_lock:
            # If not already failed or cancelled, flag it
            if tracker.status == "downloading":
                tracker.status = "failed"
                tracker.error_message = str(e)

def run_download(url: str, output_filename: str, num_threads: int, tracker: QueueItem):
    """Main download coordinator runs for a specific QueueItem."""
    try:
        with tracker_lock:
            tracker.cancel_event.clear()
            tracker.status = "downloading"
            tracker.filename = output_filename
            tracker.start_time = time.time()
            tracker.downloaded_bytes = 0
            tracker.speed = 0.0
            tracker.eta = 0.0
            tracker.error_message = ""
            tracker.logs = []
            tracker.add_log(f"Đang chuẩn bị tải xuống: {output_filename}")
            
        total_size = get_stream_file_size(url)
        with tracker_lock:
            tracker.total_size = total_size
            tracker.add_log(f"Đã xác định kích thước tệp: {total_size} bytes ({total_size / (1024*1024):.2f} MB)")
            
        # Fallback to single threaded if unable to determine range/size
        if total_size <= 0:
            with tracker_lock:
                tracker.add_log("[WARN] Không thể lấy kích thước tệp hoặc máy chủ không hỗ trợ tải dải dữ liệu. Chuyển sang chế độ tải đơn luồng...")
            num_threads = 1
            
        if num_threads == 1:
            req = urllib.request.Request(url)
            req.add_header('Referer', 'https://drive.google.com/')
            req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
            with urllib.request.urlopen(req) as response:
                with open(output_filename, 'wb') as f:
                    while not tracker.cancel_event.is_set():
                        chunk = response.read(64 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        with tracker_lock:
                            tracker.downloaded_bytes += len(chunk)
                            elapsed = time.time() - tracker.start_time
                            if elapsed > 0:
                                tracker.speed = tracker.downloaded_bytes / elapsed
                                if tracker.total_size > 0:
                                    remaining = tracker.total_size - tracker.downloaded_bytes
                                    tracker.eta = remaining / tracker.speed
                                    
            if tracker.cancel_event.is_set():
                with tracker_lock:
                    tracker.status = "cancelled"
                    tracker.add_log("Tải xuống đã bị hủy bởi người dùng.")
                if os.path.exists(output_filename):
                    os.remove(output_filename)
            else:
                with tracker_lock:
                    tracker.status = "completed"
                    tracker.add_log("Tải xuống hoàn tất thành công!")
            return
            
        # Multi-threaded range downloading
        part_size = math.ceil(total_size / num_threads)
        threads = []
        part_files = []
        
        with tracker_lock:
            tracker.add_log(f"Bắt đầu tải đa luồng với {num_threads} tiến trình...")
            
        for i in range(num_threads):
            start = i * part_size
            end = min(start + part_size - 1, total_size - 1)
            part_path = f"{output_filename}.part{i}"
            part_files.append(part_path)
            
            t = threading.Thread(
                target=download_range_worker,
                args=(url, start, end, part_path, tracker),
                daemon=True
            )
            threads.append(t)
            t.start()
            
        # Monitor threads and calculate speeds/ETA
        while any(t.is_alive() for t in threads):
            time.sleep(0.5)
            with tracker_lock:
                if tracker.status in ("failed", "cancelled") or tracker.cancel_event.is_set():
                    break
                elapsed = time.time() - tracker.start_time
                if elapsed > 0:
                    tracker.speed = tracker.downloaded_bytes / elapsed
                    remaining = tracker.total_size - tracker.downloaded_bytes
                    if tracker.speed > 0:
                        tracker.eta = remaining / tracker.speed
                        
        # Handle Cancellation
        if tracker.cancel_event.is_set() or tracker.status == "cancelled":
            with tracker_lock:
                tracker.status = "cancelled"
                tracker.add_log("Đang hủy tải xuống và dọn dẹp các tệp tạm...")
            for t in threads:
                t.join(timeout=1.0)
            for pf in part_files:
                if os.path.exists(pf):
                    try:
                        os.remove(pf)
                    except Exception:
                        pass
            return
            
        # Handle Thread Failure
        if tracker.status == "failed":
            with tracker_lock:
                tracker.add_log(f"[ERROR] Quá trình tải thất bại: {tracker.error_message}")
            for t in threads:
                t.join(timeout=1.0)
            for pf in part_files:
                if os.path.exists(pf):
                    try:
                        os.remove(pf)
                    except Exception:
                        pass
            return
            
        # Merge parts
        with tracker_lock:
            tracker.add_log("Tải xong các phần. Đang ghép file...")
            
        try:
            with open(output_filename, 'wb') as outfile:
                for pf in part_files:
                    with open(pf, 'rb') as infile:
                        shutil.copyfileobj(infile, outfile)
            # Clean up parts
            for pf in part_files:
                os.remove(pf)
                
            with tracker_lock:
                tracker.status = "completed"
                tracker.add_log(f"Ghép file thành công. File đã lưu tại: {os.path.abspath(output_filename)}")
                tracker.add_log("Tải xuống hoàn thành xuất sắc!")
        except Exception as e:
            with tracker_lock:
                tracker.status = "failed"
                tracker.error_message = f"Lỗi khi ghép file: {str(e)}"
                tracker.add_log(f"[ERROR] {tracker.error_message}")
                
    except Exception as e:
        with tracker_lock:
            tracker.status = "failed"
            tracker.error_message = str(e)
            tracker.add_log(f"[ERROR] Lỗi hệ thống: {str(e)}")

def queue_worker():
    """Background thread running sequential download tasks in queue."""
    global active_queue_item
    while True:
        # 1. Find the next waiting item
        next_item = None
        with tracker_lock:
            for item in download_queue:
                if item.status == "waiting":
                    next_item = item
                    break
                    
        if not next_item:
            time.sleep(1.0)
            continue
            
        # 2. Process the waiting item
        with tracker_lock:
            active_queue_item = next_item
            
        try:
            with tracker_lock:
                next_item.status = "fetching"
            next_item.add_log("Đang kết nối đến Google Playback API để lấy thông tin...")
            
            video_id = extract_file_id(next_item.drive_url)
            if not video_id:
                raise Exception("URL Google Drive không hợp lệ hoặc thiếu File ID.")
                
            is_video = False
            title = ""
            selected_stream = None
            
            try:
                info = get_video_info(video_id, next_item.cookie_header)
                title, streams = parse_streams(info)
                is_video = True
                
                with tracker_lock:
                    next_item.title = title
                    # Sanitize filename
                    clean_title = re.sub(r'[<>:"/\\|?*\x00-\x1F]', '', title)
                    clean_title = re.sub(r'[. ]+$', '', clean_title) or "video.mp4"
                    next_item.filename = clean_title
                    
                # Filter progressive streams
                prog_streams = [s for s in streams if s["type"] == "progressive"]
                if not prog_streams:
                    raise Exception("Không tìm thấy luồng progressive (Video + Âm thanh).")
                    
                # Sort progressive streams by resolution/height descending
                def get_height(s):
                    match = re.search(r'(\d+)p', s["quality"])
                    return int(match.group(1)) if match else 0
                prog_streams.sort(key=get_height, reverse=True)
                
                # Select stream based on preferred quality
                pref = next_item.preferred_quality
                if pref == "best":
                    selected_stream = prog_streams[0]
                else:
                    try:
                        target_h = int(pref.replace("p", ""))
                        matching = [s for s in prog_streams if get_height(s) <= target_h]
                        selected_stream = matching[0] if matching else prog_streams[-1]
                    except Exception:
                        selected_stream = prog_streams[0]
                        
                next_item.add_log(f"Đã chọn độ phân giải: {selected_stream['quality']}")
                
            except Exception as video_err:
                next_item.add_log(f"[INFO] Tệp không phải là video hoặc không thể tải dưới dạng luồng video. Chuyển sang chế độ tải Tài liệu (PDF/Docs/Word)...")
                is_video = False
                
            # Execute download based on format detection
            if is_video and selected_stream:
                run_download(selected_stream["url"], next_item.filename, next_item.threads, next_item)
            else:
                title = get_document_title(video_id, next_item.cookie_header)
                # Ensure the filename ends with .pdf
                clean_title = re.sub(r'[<>:"/\\|?*\x00-\x1F]', '', title)
                clean_title = re.sub(r'[. ]+$', '', clean_title) or "document"
                if not clean_title.lower().endswith(".pdf"):
                    clean_title = f"{clean_title}.pdf"
                    
                with tracker_lock:
                    next_item.title = title
                    next_item.filename = clean_title
                    
                download_document_as_pdf(video_id, next_item.cookie_header, next_item)
                
        except Exception as e:
            with tracker_lock:
                next_item.status = "failed"
                next_item.error_message = str(e)
            next_item.add_log(f"[ERROR] Quá trình tải thất bại: {str(e)}")
            
        finally:
            with tracker_lock:
                active_queue_item = None

# Start queue worker background daemon thread
threading.Thread(target=queue_worker, daemon=True).start()

# HTML, CSS, JS embedded UI Dashboard
INDEX_HTML = r"""
<!DOCTYPE html>
<html lang="vi">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Drive Media Downloader</title>
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;500;600;700&family=Plus+Jakarta+Sans:wght@300;400;500;600;700&display=swap');
        
        :root {
            --bg-color: #0b0f19;
            --card-bg: rgba(22, 28, 45, 0.6);
            --border-color: rgba(255, 255, 255, 0.08);
            --accent-gradient: linear-gradient(135deg, #6366f1, #3b82f6);
            --accent-color: #6366f1;
            --accent-glow: rgba(99, 102, 241, 0.4);
            --text-primary: #f8fafc;
            --text-secondary: #94a3b8;
            --success-color: #10b981;
            --error-color: #ef4444;
            --warning-color: #f59e0b;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }

        body {
            background-color: var(--bg-color);
            background-image: 
                radial-gradient(at 0% 0%, rgba(99, 102, 241, 0.15) 0px, transparent 50%),
                radial-gradient(at 100% 100%, rgba(59, 130, 246, 0.1) 0px, transparent 50%);
            color: var(--text-primary);
            font-family: 'Plus Jakarta Sans', sans-serif;
            min-height: 100vh;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            overflow-x: hidden;
        }

        header {
            padding: 24px;
            text-align: center;
            border-bottom: 1px solid var(--border-color);
            backdrop-filter: blur(12px);
            position: sticky;
            top: 0;
            z-index: 100;
            background: rgba(11, 15, 25, 0.8);
        }

        .logo-container {
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 12px;
        }

        .logo-icon {
            font-size: 28px;
            background: var(--accent-gradient);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            filter: drop-shadow(0 2px 8px var(--accent-glow));
        }

        header h1 {
            font-family: 'Outfit', sans-serif;
            font-size: 24px;
            font-weight: 700;
            letter-spacing: -0.5px;
            background: linear-gradient(to right, #ffffff, #94a3b8);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }

        .container {
            max-width: 1000px;
            width: 100%;
            margin: 40px auto;
            padding: 0 24px;
            flex: 1;
            display: flex;
            flex-direction: column;
            gap: 32px;
        }

        .card {
            background: var(--card-bg);
            backdrop-filter: blur(16px);
            -webkit-backdrop-filter: blur(16px);
            border: 1px solid var(--border-color);
            border-radius: 20px;
            padding: 32px;
            box-shadow: 0 10px 40px -10px rgba(0, 0, 0, 0.5);
            transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
        }

        .card:hover {
            border-color: rgba(99, 102, 241, 0.2);
            box-shadow: 0 12px 45px -8px rgba(99, 102, 241, 0.08);
        }

        .section-title {
            font-family: 'Outfit', sans-serif;
            font-size: 20px;
            font-weight: 600;
            margin-bottom: 24px;
            display: flex;
            align-items: center;
            gap: 10px;
            color: #fff;
        }

        .section-title i {
            color: var(--accent-color);
        }

        .form-group {
            margin-bottom: 24px;
        }

        .form-group label {
            display: block;
            font-size: 14px;
            font-weight: 500;
            color: var(--text-secondary);
            margin-bottom: 8px;
        }

        .input-container {
            position: relative;
            display: flex;
            align-items: center;
        }

        .input-icon {
            position: absolute;
            left: 16px;
            color: var(--text-secondary);
            font-size: 18px;
        }

        .form-control {
            width: 100%;
            padding: 14px 16px 14px 48px;
            background: rgba(15, 23, 42, 0.6);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            color: var(--text-primary);
            font-family: inherit;
            font-size: 15px;
            transition: all 0.2s ease;
        }

        .form-control:focus {
            outline: none;
            border-color: var(--accent-color);
            box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.15);
            background: rgba(15, 23, 42, 0.8);
        }

        /* Cookie Tabs */
        .tabs-header {
            display: flex;
            gap: 8px;
            margin-bottom: 12px;
            border-bottom: 1px solid var(--border-color);
            padding-bottom: 8px;
        }

        .tab-btn {
            background: none;
            border: none;
            color: var(--text-secondary);
            padding: 6px 12px;
            font-family: inherit;
            font-size: 13px;
            font-weight: 600;
            cursor: pointer;
            border-radius: 8px;
            transition: all 0.2s;
        }

        .tab-btn.active {
            color: var(--text-primary);
            background: rgba(255, 255, 255, 0.05);
        }

        .tab-content {
            display: none;
        }

        .tab-content.active {
            display: block;
        }

        .cookie-textarea {
            width: 100%;
            height: 120px;
            background: rgba(15, 23, 42, 0.6);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            color: var(--text-primary);
            padding: 12px;
            font-family: 'JetBrains Mono', 'Fira Code', monospace;
            font-size: 13px;
            resize: vertical;
            transition: all 0.2s;
        }

        .cookie-textarea:focus {
            outline: none;
            border-color: var(--accent-color);
            background: rgba(15, 23, 42, 0.8);
        }

        .instructions {
            font-size: 12px;
            color: var(--text-secondary);
            margin-top: 8px;
            line-height: 1.5;
        }

        /* Threads slider */
        .slider-container {
            display: flex;
            align-items: center;
            gap: 16px;
        }

        .slider {
            flex: 1;
            height: 6px;
            background: rgba(255, 255, 255, 0.1);
            border-radius: 5px;
            outline: none;
            -webkit-appearance: none;
        }

        .slider::-webkit-slider-thumb {
            -webkit-appearance: none;
            width: 18px;
            height: 18px;
            border-radius: 50%;
            background: var(--accent-color);
            cursor: pointer;
            box-shadow: 0 0 10px var(--accent-color);
            transition: transform 0.1s;
        }

        .slider::-webkit-slider-thumb:hover {
            transform: scale(1.2);
        }

        .slider-value {
            font-family: 'Outfit', sans-serif;
            font-size: 18px;
            font-weight: 600;
            color: var(--text-primary);
            min-width: 24px;
        }

        /* Buttons */
        .btn {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            gap: 10px;
            padding: 14px 28px;
            font-family: inherit;
            font-size: 15px;
            font-weight: 600;
            border-radius: 12px;
            border: none;
            cursor: pointer;
            transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
            width: 100%;
        }

        .btn-primary {
            background: var(--accent-gradient);
            color: #fff;
            box-shadow: 0 4px 15px rgba(99, 102, 241, 0.3);
        }

        .btn-primary:hover {
            transform: translateY(-2px);
            box-shadow: 0 6px 20px rgba(99, 102, 241, 0.5);
        }

        .btn-primary:active {
            transform: translateY(0);
        }

        .btn-danger {
            background: var(--error-color);
            color: #fff;
            box-shadow: 0 4px 15px rgba(239, 68, 68, 0.2);
        }

        .btn-danger:hover {
            transform: translateY(-2px);
            box-shadow: 0 6px 20px rgba(239, 68, 68, 0.4);
        }

        .btn:disabled {
            opacity: 0.5;
            cursor: not-allowed;
            transform: none !important;
            box-shadow: none !important;
        }

        /* Alerts */
        .alert {
            padding: 16px;
            border-radius: 12px;
            margin-bottom: 24px;
            display: flex;
            align-items: flex-start;
            gap: 12px;
            font-size: 14px;
            line-height: 1.5;
            border: 1px solid transparent;
            animation: fadeIn 0.3s ease;
        }

        .alert-error {
            background: rgba(239, 68, 68, 0.1);
            border-color: rgba(239, 68, 68, 0.2);
            color: #fca5a5;
        }

        .alert-error i {
            color: var(--error-color);
            font-size: 18px;
        }

        .alert-success {
            background: rgba(16, 185, 129, 0.1);
            border-color: rgba(16, 185, 129, 0.2);
            color: #a7f3d0;
        }

        .alert-success i {
            color: var(--success-color);
            font-size: 18px;
        }

        /* Video Info Panel */
        .video-info-box {
            display: flex;
            flex-direction: column;
            gap: 20px;
            animation: slideDown 0.4s cubic-bezier(0.16, 1, 0.3, 1);
        }

        .video-title {
            font-size: 18px;
            font-weight: 600;
            color: #fff;
            display: flex;
            align-items: center;
            gap: 10px;
            word-break: break-all;
        }

        .video-title i {
            color: #f59e0b;
        }

        .stream-option {
            background: rgba(15, 23, 42, 0.4);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            padding: 16px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            cursor: pointer;
            transition: all 0.2s;
            margin-bottom: 12px;
        }

        .stream-option:hover {
            background: rgba(99, 102, 241, 0.05);
            border-color: rgba(99, 102, 241, 0.3);
        }

        .stream-option.selected {
            background: rgba(99, 102, 241, 0.1);
            border-color: var(--accent-color);
            box-shadow: 0 0 10px rgba(99, 102, 241, 0.1);
        }

        .stream-left {
            display: flex;
            align-items: center;
            gap: 12px;
        }

        .stream-radio {
            appearance: none;
            width: 18px;
            height: 18px;
            border: 2px solid var(--border-color);
            border-radius: 50%;
            outline: none;
            display: flex;
            align-items: center;
            justify-content: center;
            cursor: pointer;
            transition: all 0.2s;
        }

        .stream-radio:checked {
            border-color: var(--accent-color);
        }

        .stream-radio:checked::after {
            content: '';
            width: 10px;
            height: 10px;
            border-radius: 50%;
            background: var(--accent-color);
        }

        .stream-details {
            display: flex;
            flex-direction: column;
            gap: 4px;
        }

        .stream-quality {
            font-size: 15px;
            font-weight: 600;
            color: #fff;
        }

        .stream-meta {
            font-size: 12px;
            color: var(--text-secondary);
            display: flex;
            gap: 8px;
        }

        .stream-badge {
            background: rgba(255, 255, 255, 0.05);
            padding: 2px 6px;
            border-radius: 4px;
            font-weight: 500;
        }

        .badge-recommended {
            background: rgba(16, 185, 129, 0.2);
            color: #a7f3d0;
        }

        .stream-size {
            font-family: 'Outfit', sans-serif;
            font-size: 16px;
            font-weight: 600;
            color: #fff;
        }

        /* Download Dashboard */
        .progress-section {
            display: flex;
            flex-direction: column;
            gap: 24px;
            animation: fadeIn 0.3s ease;
        }

        .status-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
        }

        .status-badge {
            padding: 6px 14px;
            border-radius: 20px;
            font-size: 13px;
            font-weight: 600;
            display: flex;
            align-items: center;
            gap: 6px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }

        .badge-idle { background: rgba(148, 163, 184, 0.1); color: var(--text-secondary); }
        .badge-waiting { background: rgba(148, 163, 184, 0.1); color: var(--text-secondary); }
        .badge-fetching { background: rgba(139, 92, 246, 0.15); color: #a78bfa; animation: pulse 2s infinite; }
        .badge-downloading { background: rgba(59, 130, 246, 0.15); color: #60a5fa; animation: pulse 2s infinite; }
        .badge-completed { background: rgba(16, 185, 129, 0.15); color: #34d399; }
        .badge-failed { background: rgba(239, 68, 68, 0.15); color: #f87171; }
        .badge-cancelled { background: rgba(245, 158, 11, 0.15); color: #fbbf24; }

        .progress-bar-container {
            width: 100%;
            height: 10px;
            background: rgba(255, 255, 255, 0.05);
            border-radius: 5px;
            overflow: hidden;
            position: relative;
        }

        .progress-bar {
            height: 100%;
            background: var(--accent-gradient);
            width: 0%;
            border-radius: 5px;
            box-shadow: 0 0 10px var(--accent-color);
            transition: width 0.3s ease;
        }

        .progress-percent {
            text-align: right;
            font-family: 'Outfit', sans-serif;
            font-size: 24px;
            font-weight: 700;
            color: #fff;
        }

        .stats-grid {
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 16px;
        }

        .stat-card {
            background: rgba(15, 23, 42, 0.4);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            padding: 16px;
        }

        .stat-label {
            font-size: 12px;
            color: var(--text-secondary);
            margin-bottom: 6px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }

        .stat-value {
            font-family: 'Outfit', sans-serif;
            font-size: 18px;
            font-weight: 600;
            color: #fff;
        }

        /* Console Terminal Box */
        .terminal-box {
            background: #05070f;
            border: 1px solid rgba(255, 255, 255, 0.05);
            border-radius: 12px;
            padding: 16px;
            height: 160px;
            overflow-y: auto;
            font-family: 'JetBrains Mono', 'Fira Code', monospace;
            font-size: 12px;
            line-height: 1.6;
            color: #34d399;
            box-shadow: inset 0 2px 8px rgba(0, 0, 0, 0.8);
        }

        .terminal-box::-webkit-scrollbar {
            width: 6px;
        }

        .terminal-box::-webkit-scrollbar-thumb {
            background: rgba(255, 255, 255, 0.1);
            border-radius: 3px;
        }

        /* Animations */
        @keyframes fadeIn {
            from { opacity: 0; }
            to { opacity: 1; }
        }

        @keyframes slideDown {
            from { opacity: 0; transform: translateY(-10px); }
            to { opacity: 1; transform: translateY(0); }
        }

        @keyframes pulse {
            0% { opacity: 0.6; }
            50% { opacity: 1; }
            100% { opacity: 0.6; }
        }

        /* Responsive */
        @media (max-width: 768px) {
            .container {
                margin: 20px auto;
            }
            .card {
                padding: 20px;
            }
            .stats-grid {
                grid-template-columns: 1fr;
            }
        }
    </style>
</head>
<body>
    <header>
        <div class="logo-container">
            <i class="fa-solid fa-cloud-arrow-down logo-icon"></i>
            <h1>Drive Media Downloader</h1>
        </div>
    </header>

    <div class="container">
        <!-- Input configuration card -->
        <div class="card" id="configCard">
            <div class="section-title">
                <i class="fa-solid fa-gear"></i>
                <h2>Cấu hình tải xuống</h2>
            </div>
            
            <div id="errorAlert" class="alert alert-error" style="display: none;">
                <i class="fa-solid fa-triangle-exclamation"></i>
                <span id="errorMessage">Lỗi xảy ra!</span>
            </div>

            <!-- Gdrive URL/ID inputs (textarea for batch) -->
            <div class="form-group">
                <label for="videoUrls">Danh sách đường dẫn Google Drive (Tách bằng khoảng trắng, dấu phẩy hoặc xuống dòng)</label>
                <div class="input-container" style="align-items: flex-start;">
                    <i class="fa-solid fa-link input-icon" style="top: 15px;"></i>
                    <textarea id="videoUrls" class="cookie-textarea" style="height: 100px; padding-left: 45px; padding-top: 12px; font-family: inherit;" placeholder="Dán các đường dẫn Google Drive cần tải vào đây (hỗ trợ phân tách bằng khoảng trắng, dấu phẩy hoặc xuống dòng)&#10;Ví dụ:&#10;https://drive.google.com/file/d/xxxxxx/view, https://drive.google.com/file/d/yyyyyy/view" required></textarea>
                </div>
            </div>



            <!-- Priority Quality Preference selection -->
            <div class="form-group">
                <label for="qualityPref">Độ phân giải ưu tiên</label>
                <div class="input-container">
                    <i class="fa-solid fa-list-check input-icon"></i>
                    <select id="qualityPref" class="form-control" style="background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.1); color: #fff; padding-left: 45px; cursor: pointer;">
                        <option value="best" style="background: #111;">Tốt nhất (Mặc định)</option>
                        <option value="1080p" style="background: #111;">1080p (Nếu có)</option>
                        <option value="720p" style="background: #111;">720p (Nếu có)</option>
                        <option value="360p" style="background: #111;">360p</option>
                    </select>
                </div>
                <div class="instructions">Hệ thống sẽ tự động chọn chất lượng này cho tất cả video, hoặc chất lượng tốt nhất tiếp theo nếu không có.</div>
            </div>

            <!-- Slider for thread count -->
            <div class="form-group">
                <label for="threadSlider">Số luồng tải song song trên mỗi video (Threads)</label>
                <div class="slider-container">
                    <input type="range" id="threadSlider" class="slider" min="1" max="16" value="4" oninput="updateThreadValue(this.value)">
                    <span id="threadValue" class="slider-value">4</span>
                </div>
                <div class="instructions">Số luồng càng lớn tải càng nhanh, nhưng quá nhiều luồng có thể bị Google tạm khóa IP. Khuyên dùng: 4 - 8 luồng.</div>
            </div>

            <button id="addQueueBtn" class="btn btn-primary" onclick="addToQueue()">
                <i class="fa-solid fa-plus"></i> Thêm vào hàng đợi tải xuống
            </button>
        </div>

        <!-- Progress Tracker Dashboard -->
        <div class="card" id="progressCard" style="display: none;">
            <div class="section-title" style="display: flex; justify-content: space-between; align-items: center; width: 100%;">
                <div style="display: flex; align-items: center; gap: 10px;">
                    <i class="fa-solid fa-circle-down"></i>
                    <h2>Hàng đợi tải xuống</h2>
                </div>
                <div style="display: flex; gap: 8px;">
                    <button class="btn btn-danger" style="padding: 6px 12px; font-size: 12px; height: auto;" onclick="clearCompleted()">
                        <i class="fa-solid fa-trash-can"></i> Dọn danh sách xong
                    </button>
                    <button class="btn btn-danger" style="padding: 6px 12px; font-size: 12px; height: auto; background: linear-gradient(135deg, #d32f2f 0%, #b71c1c 100%);" onclick="cancelAll()">
                        <i class="fa-solid fa-ban"></i> Hủy tất cả
                    </button>
                </div>
            </div>
            
            <div class="progress-section">
                <!-- Queue table -->
                <div style="overflow-x: auto; margin-bottom: 20px;">
                    <table style="width: 100%; border-collapse: collapse; text-align: left; color: rgba(255,255,255,0.8); font-size: 14px;">
                        <thead>
                            <tr style="border-bottom: 1px solid rgba(255,255,255,0.1); color: rgba(255,255,255,0.5);">
                                <th style="padding: 12px 8px;">Tên Video / Link</th>
                                <th style="padding: 12px 8px; width: 100px;">Luồng</th>
                                <th style="padding: 12px 8px; width: 100px;">Độ phân giải</th>
                                <th style="padding: 12px 8px; width: 120px;">Trạng thái</th>
                                <th style="padding: 12px 8px; min-width: 150px;">Tiến trình</th>
                                <th style="padding: 12px 8px; width: 80px; text-align: center;">Hành động</th>
                            </tr>
                        </thead>
                        <tbody id="queueTableBody">
                            <!-- Queued items will populate here -->
                        </tbody>
                    </table>
                </div>

                <!-- Active task details (speed, ETA, logs) -->
                <div id="activeTaskDetails" style="display: none; border-top: 1px solid rgba(255,255,255,0.1); padding-top: 20px;">
                    <h3 style="color: #fff; font-size: 16px; margin-bottom: 15px; display: flex; align-items: center; gap: 8px;">
                        <i class="fa-solid fa-circle-play text-primary"></i> Đang tải: <span id="activeTaskTitle" style="font-weight: 500;"></span>
                    </h3>
                    <div class="stats-grid">
                        <div class="stat-card">
                            <div class="stat-label">Tốc độ tải</div>
                            <div class="stat-value" id="statSpeed">0 KB/s</div>
                        </div>
                        <div class="stat-card">
                            <div class="stat-label">Đã tải / Tổng dung lượng</div>
                            <div class="stat-value" id="statSize">0 MB / 0 MB</div>
                        </div>
                        <div class="stat-card">
                            <div class="stat-label">Thời gian còn lại (ETA)</div>
                            <div class="stat-value" id="statEta">Đang tính...</div>
                        </div>
                        <div class="stat-card">
                            <div class="stat-label">Trạng thái chi tiết</div>
                            <div class="stat-value" id="statDetail">Kết nối...</div>
                        </div>
                    </div>

                    <div class="form-group" style="margin-top: 20px;">
                        <label>Nhật ký tải xuống (Console logs):</label>
                        <pre class="terminal-box" id="consoleLog" style="height: 150px;"></pre>
                    </div>
                </div>
            </div>
        </div>
    </div>

    <script>
        let pollingInterval = null;
        let lastActiveTaskId = "";
        let lastLogCount = 0;

        function switchTab(evt, tabId) {
            const contents = document.getElementsByClassName("tab-content");
            for (let i = 0; i < contents.length; i++) {
                contents[i].classList.remove("active");
            }
            
            const buttons = document.getElementsByClassName("tab-btn");
            for (let i = 0; i < buttons.length; i++) {
                buttons[i].classList.remove("active");
            }
            
            document.getElementById(tabId).classList.add("active");
            evt.currentTarget.classList.add("active");
        }

        function updateThreadValue(val) {
            document.getElementById("threadValue").innerText = val;
        }

        function getActiveCookies() {
            const activeTab = document.querySelector(".tab-content.active textarea");
            return activeTab ? activeTab.value : "";
        }

        function showError(msg) {
            document.getElementById("errorMessage").innerText = msg;
            document.getElementById("errorAlert").style.display = "flex";
            window.scrollTo({ top: 0, behavior: 'smooth' });
        }

        function hideError() {
            document.getElementById("errorAlert").style.display = "none";
        }

        function formatBytes(bytes, decimals = 2) {
            if (bytes === 0) return '0 Bytes';
            const k = 1024;
            const dm = decimals < 0 ? 0 : decimals;
            const sizes = ['Bytes', 'KB', 'MB', 'GB', 'TB'];
            const i = Math.floor(Math.log(bytes) / Math.log(k));
            return parseFloat((bytes / Math.pow(k, i)).toFixed(dm)) + ' ' + sizes[i];
        }

        function formatSeconds(seconds) {
            if (isNaN(seconds) || !isFinite(seconds) || seconds < 0) return 'Đang tính...';
            if (seconds < 60) return Math.round(seconds) + 's';
            const mins = Math.floor(seconds / 60);
            const secs = Math.round(seconds % 60);
            return mins + 'm ' + secs + 's';
        }

        function getStatusText(status) {
            if (status === "waiting") return "Đang chờ";
            if (status === "fetching") return "Lấy thông tin";
            if (status === "downloading") return "Đang tải";
            if (status === "completed") return "Hoàn thành";
            if (status === "failed") return "Lỗi";
            if (status === "cancelled") return "Đã hủy";
            return "Không rõ";
        }

        function getStatusIcon(status) {
            if (status === "waiting") return "fa-clock";
            if (status === "fetching") return "fa-spinner fa-spin";
            if (status === "downloading") return "fa-arrow-down-long fa-bounce";
            if (status === "completed") return "fa-circle-check";
            if (status === "failed") return "fa-circle-exclamation";
            if (status === "cancelled") return "fa-ban";
            return "fa-ellipsis";
        }

        async function addToQueue() {
            const urlsInput = document.getElementById("videoUrls").value.trim();
            if (!urlsInput) {
                showError("Vui lòng nhập ít nhất một đường dẫn Google Drive.");
                return;
            }

            hideError();
            // Tách theo khoảng trắng (space, tab, newline) lẫn dấu phẩy ','
            const urls = urlsInput.split(/[\s,]+/).map(u => u.trim()).filter(u => u.length > 0);
            if (urls.length === 0) {
                showError("Vui lòng nhập ít nhất một đường dẫn Google Drive hợp lệ.");
                return;
            }
            const cookies = getActiveCookies();
            const preferred_quality = document.getElementById("qualityPref").value;
            const threads = parseInt(document.getElementById("threadSlider").value);

            const addQueueBtn = document.getElementById("addQueueBtn");
            addQueueBtn.disabled = true;
            addQueueBtn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Đang thêm vào hàng đợi...';

            try {
                const response = await fetch('/api/queue/add', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        urls: urls,
                        cookies: cookies,
                        preferred_quality: preferred_quality,
                        threads: threads
                    })
                });

                const data = await response.json();
                if (!response.ok) {
                    throw new Error(data.error || "Không thể thêm vào hàng đợi.");
                }

                // Success! Clear URL textarea
                document.getElementById("videoUrls").value = "";
                
                // Start status polling
                if (!pollingInterval) {
                    pollingInterval = setInterval(pollQueueStatus, 1500);
                }
                pollQueueStatus();

            } catch (err) {
                showError(err.message);
            } finally {
                addQueueBtn.disabled = false;
                addQueueBtn.innerHTML = '<i class="fa-solid fa-plus"></i> Thêm vào hàng đợi tải xuống';
            }
        }

        async function pollQueueStatus() {
            try {
                const response = await fetch('/api/queue/status');
                if (!response.ok) return;

                const data = await response.json();
                const queue = data.queue || [];

                if (queue.length === 0) {
                    document.getElementById("progressCard").style.display = "none";
                    if (pollingInterval) {
                        clearInterval(pollingInterval);
                        pollingInterval = null;
                    }
                    return;
                }

                // Show queue manager card
                document.getElementById("progressCard").style.display = "block";

                const tbody = document.getElementById("queueTableBody");
                tbody.innerHTML = "";

                let activeItem = null;

                queue.forEach(item => {
                    if (item.status === "downloading" || item.status === "fetching") {
                        activeItem = item;
                    }

                    const tr = document.createElement("tr");
                    tr.style.borderBottom = "1px solid rgba(255,255,255,0.05)";

                    // Truncate drive url for display if no title yet
                    let displayName = item.title;
                    if (displayName === "Đang chờ...") {
                        const fileIdMatch = item.drive_url.match(/\/file\/d\/([a-zA-Z0-9_-]+)/) || [null, item.drive_url];
                        displayName = fileIdMatch[1] ? `ID: ${fileIdMatch[1].substring(0, 15)}...` : item.drive_url.substring(0, 25) + '...';
                    }

                    // Progress calculations
                    let percent = 0;
                    if (item.status === "completed") {
                        percent = 100;
                    } else if (item.total_size > 0) {
                        percent = Math.floor((item.downloaded_bytes / item.total_size) * 100);
                    }

                    // Action button
                    let actionHtml = "";
                    if (item.status === "waiting" || item.status === "fetching" || item.status === "downloading") {
                        actionHtml = `<button onclick="cancelQueueItem('${item.id}')" class="btn btn-danger" style="padding: 4px 8px; font-size: 11px; width: auto; height: auto;"><i class="fa-solid fa-ban"></i> Hủy</button>`;
                    } else {
                        actionHtml = `<span style="color: rgba(255,255,255,0.2);">--</span>`;
                    }

                    tr.innerHTML = `
                        <td style="padding: 10px 8px; word-break: break-all; max-width: 250px;">
                            <a href="${item.drive_url}" target="_blank" style="color: #60a5fa; text-decoration: none;"><i class="fa-solid fa-square-arrow-up-right" style="margin-right: 4px;"></i>${displayName}</a>
                        </td>
                        <td style="padding: 10px 8px; text-align: center;">${item.threads}</td>
                        <td style="padding: 10px 8px; text-align: center; text-transform: uppercase;">${item.preferred_quality}</td>
                        <td style="padding: 10px 8px;">
                            <span class="status-badge badge-${item.status}">
                                <i class="fa-solid ${getStatusIcon(item.status)}"></i> ${getStatusText(item.status)}
                            </span>
                        </td>
                        <td style="padding: 10px 8px; vertical-align: middle;">
                            <div style="display: flex; align-items: center; gap: 8px;">
                                <div class="progress-bar-container" style="flex-grow: 1; height: 6px; margin: 0;">
                                    <div class="progress-bar" style="width: ${percent}%;"></div>
                                </div>
                                <span style="font-size: 11px; font-weight: 500; min-width: 30px; text-align: right;">${percent}%</span>
                            </div>
                        </td>
                        <td style="padding: 10px 8px; text-align: center;">${actionHtml}</td>
                    `;
                    tbody.appendChild(tr);
                });

                // Update active task panel
                const activeDetails = document.getElementById("activeTaskDetails");
                if (activeItem) {
                    activeDetails.style.display = "block";
                    document.getElementById("activeTaskTitle").innerText = activeItem.filename || activeItem.title;

                    // Update stats
                    document.getElementById("statSpeed").innerText = formatBytes(activeItem.speed) + "/s";
                    const dlText = formatBytes(activeItem.downloaded_bytes);
                    const totText = activeItem.total_size > 0 ? formatBytes(activeItem.total_size) : "Không rõ";
                    document.getElementById("statSize").innerText = `${dlText} / ${totText}`;
                    document.getElementById("statEta").innerText = activeItem.status === "downloading" ? formatSeconds(activeItem.eta) : "--";

                    let detText = "Đang kết nối...";
                    if (activeItem.status === "downloading") {
                        detText = "Đang tải các phân đoạn...";
                    } else if (activeItem.status === "fetching") {
                        detText = "Đang lấy thông tin phát từ Google...";
                    }
                    document.getElementById("statDetail").innerText = detText;

                    // Render terminal logs
                    if (activeItem.id !== lastActiveTaskId) {
                        lastActiveTaskId = activeItem.id;
                        lastLogCount = 0;
                        document.getElementById("consoleLog").innerText = "";
                    }

                    const consoleLog = document.getElementById("consoleLog");
                    if (activeItem.logs && activeItem.logs.length > lastLogCount) {
                        for (let i = lastLogCount; i < activeItem.logs.length; i++) {
                            consoleLog.innerText += activeItem.logs[i] + "\n";
                        }
                        lastLogCount = activeItem.logs.length;
                        consoleLog.scrollTop = consoleLog.scrollHeight;
                    }
                } else {
                    activeDetails.style.display = "none";
                    lastActiveTaskId = "";
                    lastLogCount = 0;
                }

            } catch (err) {
                console.error("Error polling queue: ", err);
            }
        }

        async function cancelQueueItem(id) {
            try {
                await fetch('/api/queue/cancel', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ id: id })
                });
                pollQueueStatus();
            } catch (err) {
                console.error("Error cancelling item: ", err);
            }
        }

        async function cancelAll() {
            if (!confirm("Bạn có chắc chắn muốn hủy tất cả tiến trình tải xuống trong hàng đợi?")) {
                return;
            }
            try {
                await fetch('/api/queue/cancel', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({})
                });
                pollQueueStatus();
            } catch (err) {
                console.error("Error cancelling all: ", err);
            }
        }

        async function clearCompleted() {
            try {
                await fetch('/api/queue/clear', {
                    method: 'POST'
                });
                pollQueueStatus();
            } catch (err) {
                console.error("Error clearing completed: ", err);
            }
        }

        // Auto-poll queue status on page load
        window.addEventListener('DOMContentLoaded', () => {
            pollQueueStatus();
            pollingInterval = setInterval(pollQueueStatus, 1500);
        });
    </script>
</body>
</html>
"""

class RequestHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_GET(self):
        parsed_path = urllib.parse.urlparse(self.path)
        path = parsed_path.path
        if path == '/':
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Expires', '0')
            self.end_headers()
            self.wfile.write(INDEX_HTML.encode('utf-8'))
            
        elif path == '/api/queue/status':
            with tracker_lock:
                queue_data = [item.to_dict() for item in download_queue]
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(json.dumps({"queue": queue_data}).encode('utf-8'))
            
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        global download_queue
        parsed_path = urllib.parse.urlparse(self.path)
        path = parsed_path.path
        if path == '/api/info':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length).decode('utf-8')
            
            try:
                data = json.loads(post_data)
                url = data.get("url", "")
                raw_cookies = data.get("cookies", "")
                
                video_id = extract_file_id(url)
                if not video_id:
                    raise Exception("Đường dẫn Google Drive không hợp lệ hoặc thiếu File ID.")
                    
                cookie_header = parse_cookies_to_header(raw_cookies)
                
                # Fetch info
                info = get_video_info(video_id, cookie_header)
                title, streams = parse_streams(info)
                
                response_data = {
                    "title": title,
                    "streams": streams
                }
                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(response_data).encode('utf-8'))
                
            except Exception as e:
                self.send_response(400)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                
        elif path == '/api/queue/add':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length).decode('utf-8')
            
            try:
                data = json.loads(post_data)
                raw_urls = data.get("urls", [])
                raw_cookies = data.get("cookies", "")
                preferred_quality = data.get("preferred_quality", "best")
                threads = int(data.get("threads", 4))
                
                # Tách theo khoảng trắng lẫn dấu phẩy
                if isinstance(raw_urls, str):
                    raw_urls = [raw_urls]
                    
                urls = []
                for item in raw_urls:
                    if isinstance(item, str):
                        for sub in re.split(r'[\s,]+', item):
                            sub = sub.strip()
                            if sub:
                                urls.append(sub)
                                
                if not urls:
                    raise Exception("Không có URL nào để thêm vào hàng đợi.")
                    
                cookie_header = parse_cookies_to_header(raw_cookies)
                
                added_ids = []
                with tracker_lock:
                    for index, url in enumerate(urls):
                        item_id = f"{int(time.time() * 1000)}_{index}_{len(download_queue)}"
                        item = QueueItem(item_id, url, cookie_header, preferred_quality, threads)
                        download_queue.append(item)
                        added_ids.append(item_id)
                        
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"status": "added", "ids": added_ids}).encode('utf-8'))
                
            except Exception as e:
                self.send_response(400)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                
        elif path == '/api/queue/cancel':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length).decode('utf-8')
            
            try:
                data = json.loads(post_data)
                item_id = data.get("id")
                
                with tracker_lock:
                    if not item_id:
                        # Cancel all
                        for item in download_queue:
                            item.cancel_event.set()
                            if item.status in ("waiting", "fetching"):
                                item.status = "cancelled"
                                item.add_log("Tải xuống đã bị hủy bởi người dùng.")
                            elif item.status == "downloading":
                                item.status = "cancelled"
                                item.add_log("Đang gửi lệnh hủy tải xuống...")
                    else:
                        for item in download_queue:
                            if item.id == item_id:
                                item.cancel_event.set()
                                if item.status in ("waiting", "fetching"):
                                    item.status = "cancelled"
                                    item.add_log("Tải xuống đã bị hủy bởi người dùng.")
                                elif item.status == "downloading":
                                    item.status = "cancelled"
                                    item.add_log("Đang gửi lệnh hủy tải xuống...")
                                break
                                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"status": "cancelled"}).encode('utf-8'))
                
            except Exception as e:
                self.send_response(400)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                
        elif path == '/api/queue/clear':
            with tracker_lock:
                new_queue = []
                for item in download_queue:
                    if item.status in ("waiting", "fetching", "downloading"):
                        new_queue.append(item)
                    elif active_queue_item and item.id == active_queue_item.id:
                        new_queue.append(item)
                download_queue = new_queue
                
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(json.dumps({"status": "cleared"}).encode('utf-8'))
            
        else:
            self.send_response(404)
            self.end_headers()

def open_browser(port=5000):
    time.sleep(1.5)
    print(f"\n[SYSTEM] Opening browser at: http://localhost:{port}")
    webbrowser.open(f"http://localhost:{port}")

def main():
    import argparse
    parser = argparse.ArgumentParser(prog="Drive Media Downloader")
    parser.add_argument("--port", type=int, default=5000)
    port = parser.parse_args().port
    if not 1 <= port <= 65535:
        parser.error("--port phải từ 1 đến 65535")
    threading.Thread(target=open_browser, args=(port,), daemon=True).start()

    server_address = ('127.0.0.1', port)
    httpd = http.server.HTTPServer(server_address, RequestHandler)
    print("\n" + "="*60)
    print("  Drive Media Downloader")
    print(f"  Please open: http://localhost:{port}")
    print("  Press Ctrl+C in this terminal to stop.")
    print("="*60 + "\n")
    
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[SYSTEM] Shutting down server...")
        httpd.server_close()
        print("[SYSTEM] Shutdown complete.")

if __name__ == '__main__':
    main()
