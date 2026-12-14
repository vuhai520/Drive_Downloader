"""Chuyển tài liệu Office Open XML đã tải xuống khi có LibreOffice."""

import os
import shutil
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from core import Problem, run_process

OFFICE = {
    "application/vnd.openxmlformats-officedocument." + k: v
    for k, v in (
        ("wordprocessingml.document", "docx"),
        ("spreadsheetml.sheet", "xlsx"),
        ("presentationml.presentation", "pptx"),
    )
}


def executable():
    for item in ("soffice.com", "soffice", "libreoffice"):
        path = shutil.which(item)
        if path:
            return path
    for root in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.getenv(root):
            path = Path(os.environ[root]) / "LibreOffice" / "program" / "soffice.com"
            if path.is_file():
                return str(path)
    raise Problem(
        "Cần LibreOffice để chuyển tệp Office sang PDF. Có thể dùng tính năng xuất PDF trong Office rồi chọn tệp cục bộ."
    )


def convert(path, job):
    exe = executable()
    job.stage("Xuất PDF bằng LibreOffice cục bộ", 64)
    try:
        with ZipFile(path) as doc:
            if any(name.lower().endswith("vbaproject.bin") for name in doc.namelist()):
                raise Problem("Không tự động mở tài liệu có macro.")
            if sum(entry.file_size for entry in doc.infolist()) > 512 * 1024**2:
                raise Problem("Tài liệu Office quá lớn để chuyển đổi tự động.")
    except BadZipFile as exc:
        raise Problem("Tệp Office bị hỏng hoặc được bảo vệ.") from exc
    profile = path.parent / "office-profile"
    (profile / "user").mkdir(parents=True)
    (profile / "user/registrymodifications.xcu").write_text(
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
        '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item></oor:items>',
        encoding="utf-8",
    )
    args = [
        exe,
        "-env:UserInstallation=" + profile.as_uri(),
        "--headless",
        "--norestore",
        "--convert-to",
        "pdf",
        "--outdir",
        str(path.parent),
        str(path),
    ]
    if run_process(args, job, 300) or not path.with_suffix(".pdf").is_file():
        raise Problem("LibreOffice không xuất được PDF. Kiểm tra tài liệu và phông chữ.")
    return path.with_suffix(".pdf")
