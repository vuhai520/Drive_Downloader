"""Tệp Drive gốc trước, giới hạn độ cao trên máy khi được chọn."""

import re
from dataclasses import dataclass

from imageio_ffmpeg import get_ffmpeg_exe

from core import Problem, run_process

EXTENSIONS = {
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/quicktime": "mov",
    "video/x-msvideo": "avi",
    "video/x-matroska": "mkv",
    "video/mpeg": "mpg",
    "video/3gpp": "3gp",
    "video/x-ms-wmv": "wmv",
    "video/mp2t": "ts",
    "video/x-m4v": "m4v",
    "video/x-flv": "flv",
}
FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,asf,flv"


@dataclass
class VideoInfo:
    width: int
    height: int
    audio: int
    duration: float


def command(path):
    return [
        get_ffmpeg_exe(),
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-xerror",
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        FORMATS,
        "-i",
        str(path),
        "-map",
        "0:V:0",
        "-map",
        "0:a?",
    ]


def inspect_video(path, job):
    log = path.parent / "inspect.log"
    args = command(path) + ["-progress", "pipe:1", "-c", "copy", "-f", "null", "-"]
    if run_process(args, job, 3600, log) != 0:
        raise Problem("Không đọc được toàn bộ luồng video hoặc âm thanh. Kiểm tra định dạng tệp.")
    with log.open("rb") as f:
        first = f.read(131072)
        f.seek(max(0, log.stat().st_size - 8192))
        tail = f.read().decode("utf8", "replace")
    info = first.decode("utf8", "replace").split("Output #")[0]
    match = re.search(r"Video: [^\n]*?\b(\d{1,6})x(\d{1,6})\b", info)
    times = re.findall(r"out_time_us=(\d+)", tail)
    payload = re.findall(r"video:\s*(\d+)", tail)
    if (
        not match
        or "progress=end" not in tail
        or not times
        or not payload
        or (not int(payload[-1]) and not int(times[-1]))
    ):
        raise Problem("Không xác minh được hình ảnh hoặc thời lượng video.")
    audio = len(re.findall(r"Stream #0:[^\n]*?: Audio:", info))
    return VideoInfo(int(match[1]), int(match[2]), audio, int(times[-1]) / 1e6)


def prepare_video(path, meta, job):
    job.stage("Kiểm tra luồng hình và âm thanh", 68)
    src = inspect_video(path, job)
    duration = int(meta.get("videoMediaMetadata", {}).get("durationMillis") or 0) / 1000
    if duration and src.duration < duration - max(2, duration * 0.01):
        raise Problem("Thời lượng dữ liệu ngắn hơn thông tin video từ Drive.")
    job.log(f"Nguồn {src.width} × {src.height} px · {src.audio} luồng âm thanh · {src.duration:.2f} s.")
    pref = job.options.video
    if pref == "best" or src.height <= int(pref[:-1]):
        job.update(quality=f"Gốc · {src.width} × {src.height} px")
        job.log("Giữ nguyên dữ liệu video gốc. Không phóng lớn.")
        return path, EXTENSIONS[meta["mimeType"]]
    height = int(pref[:-1])
    dest = path.parent / "scaled.mp4"
    job.stage(f"Mã hóa trên máy · tối đa {height}p", 75)
    args = command(path) + [
        "-vf",
        f"scale=-2:min(ih\\,{height}):flags=lanczos",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "17",
        "-pix_fmt",
        "yuv420p",
        "-threads",
        "4",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(dest),
    ]
    if run_process(args, job, 24 * 3600) or not dest.is_file():
        raise Problem(
            "FFmpeg không tạo được MP4 đã chọn. Kiểm tra ổ đĩa hoặc chọn Tốt nhất để giữ bản gốc."
        )
    job.stage("Kiểm tra bản video đã chuyển đổi", 92)
    out = inspect_video(dest, job)
    if (
        out.height > height
        or out.audio != src.audio
        or abs(src.duration - out.duration) > max(0.6, 0.002 * src.duration)
    ):
        raise Problem("Video đã chuyển đổi bị sai kích thước, thiếu âm thanh hoặc sai thời lượng.")
    job.update(quality=f"MP4 · {out.width} × {out.height} px")
    return dest, "mp4"
