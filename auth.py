"""OAuth Desktop + PKCE. Không có kho token trên đĩa."""

import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from core import Problem


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def send(request):
    return urllib.request.build_opener(NoRedirect).open(request, timeout=18)


class Auth:
    def __init__(self):
        self.lock = threading.RLock()
        self.pending = None
        self.client = None
        self.token = ""
        self.refresh = ""
        self.expiry = 0
        self.key = os.getenv("DRIVE_API_KEY", "")
        path = os.getenv("DRIVE_CLIENT_JSON")
        if path:
            try:
                obj = json.loads(Path(path).read_text("utf-8-sig"))["installed"]
                self.client = dict(client_id=obj["client_id"], client_secret=obj["client_secret"])
                if not re.fullmatch(r"[\w.-]+\.apps\.googleusercontent\.com", self.client["client_id"]):
                    raise ValueError()
            except (OSError, ValueError, KeyError, TypeError) as e:
                raise Problem("DRIVE_CLIENT_JSON phải trỏ tới JSON OAuth loại Desktop của Google.") from e

    def info(self):
        with self.lock:
            return {"desktop": bool(self.client), "connected": bool(self.token), "public": bool(self.key)}

    def begin(self, base):
        if not self.client:
            raise Problem("Chưa cấu hình DRIVE_CLIENT_JSON cho đăng nhập Google.")
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        )
        state = secrets.token_urlsafe(32)
        redirect = base + "/oauth/callback"
        with self.lock:
            self.pending = (state, verifier, redirect, time.monotonic() + 300)
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(
            dict(
                client_id=self.client["client_id"],
                redirect_uri=redirect,
                response_type="code",
                scope="https://www.googleapis.com/auth/drive.readonly",
                state=state,
                code_challenge=challenge,
                code_challenge_method="S256",
                access_type="offline",
            )
        )

    def _exchange(self, **params):
        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=urllib.parse.urlencode({**self.client, **params}).encode(),
        )
        try:
            with send(req) as res:
                data = json.loads(res.read(65536))
            expiry = time.monotonic() + int(data["expires_in"]) - 90
            token = data["access_token"]
            if not isinstance(token, str) or not token:
                raise ValueError()
        except (OSError, ValueError, TypeError, KeyError) as e:
            if isinstance(e, urllib.error.HTTPError):
                e.close()
            raise Problem("Không lấy được quyền OAuth. Kiểm tra mạng và đăng nhập lại.") from e
        self.token = token
        self.expiry = expiry
        self.refresh = data.get("refresh_token", self.refresh if "refresh_token" in params else "")

    def callback(self, query):
        with self.lock:
            p = self.pending
            if not p or time.monotonic() > p[3] or query.get("state") != [p[0]]:
                raise Problem("Yêu cầu đăng nhập không hợp lệ hoặc đã hết hạn.")
            self.pending = None
            if not query.get("code"):
                raise Problem("Bạn chưa cấp quyền cho ứng dụng.")
            self._exchange(
                grant_type="authorization_code",
                code=query["code"][0],
                code_verifier=p[1],
                redirect_uri=p[2],
            )

    def clear(self):
        with self.lock:
            self.pending = None
            self.token = self.refresh = self.key = ""

    def set_key(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{15,160}", key):
            raise Problem("API key không hợp lệ.")
        with self.lock:
            self.key = key

    def headers(self):
        with self.lock:
            if self.token:
                if time.monotonic() >= self.expiry:
                    if not self.refresh:
                        raise Problem("Phiên OAuth đã hết hạn. Đăng nhập lại rồi thử lại tác vụ.")
                    self._exchange(grant_type="refresh_token", refresh_token=self.refresh)
                return {"Authorization": "Bearer " + self.token}
            if self.key:
                return {"X-Goog-Api-Key": self.key}
            raise Problem("Hãy đăng nhập Google hoặc nhập API key cho tệp công khai.")
