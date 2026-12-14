"""Chạy Tk trên luồng chính của tiến trình riêng để hộp thoại không chặn hàng đợi."""

import sys
import tkinter as tk
from tkinter import filedialog

if __name__ == "__main__":
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        if sys.argv[1] == "file":
            path = filedialog.askopenfilename(
                parent=root,
                title="Chọn PDF, ảnh hoặc manifest",
                filetypes=[("Tài liệu", "*.pdf *.json *.jpg *.jpeg *.png")],
            )
        else:
            path = filedialog.askdirectory(parent=root, title="Chọn thư mục lưu")
        if path:
            sys.stdout.buffer.write(path.encode("utf-8"))
    finally:
        root.destroy()
