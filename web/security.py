"""
Security helpers for Blush's website. Every protection lives here, so it is easy to review.
See "docs/05 Security guide.md" for the plain-language explanation of each one.

    security_headers      tell the browser to block common attacks (XSS, clickjacking, sniffing)
    limit_body_size       refuse oversized requests before they are read
    RateLimiter           slow down anyone sending too many requests (per IP address)
    safe_filename         clean an uploaded file's name so it can't escape its folder
    check_file_contents   catch fake files, zip bombs and huge PDFs before they are parsed
"""

import re
import time
import zipfile
from collections import defaultdict, deque
from io import BytesIO
from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse

# Content-Security-Policy: the page may only load scripts, styles and data from this
# same site. Even if an attacker got text into the page, the browser wouldn't run it.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"        # don't guess file types
    response.headers["X-Frame-Options"] = "DENY"                  # no hiding Blush inside another site
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if is_https(request):
        response.headers["Strict-Transport-Security"] = "max-age=31536000"   # always use https
    return response


def limit_body_size(max_bytes: int):
    async def middleware(request: Request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > max_bytes:
            return JSONResponse({"detail": f"Request too large (limit {max_bytes // 1_000_000} MB)."}, status_code=413)
        return await call_next(request)
    return middleware


def client_ip(request: Request) -> str:
    # Behind a hosting provider's proxy, the real visitor address is the first entry of
    # X-Forwarded-For. Only trust it when TRUST_PROXY=1 (otherwise anyone could fake it).
    import os
    if os.environ.get("TRUST_PROXY") == "1":
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """At most `limit` events per `seconds` for each key (e.g. an IP address)."""

    def __init__(self, limit: int, seconds: int):
        self.limit, self.seconds = limit, seconds
        self.events = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.time()
        q = self.events[key]
        while q and q[0] < now - self.seconds:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True


def safe_filename(name: str) -> str | None:
    """Keep only the file name (no folders) and only ordinary characters. None = refuse."""
    name = Path(name.replace("\\", "/")).name                  # drops "../" and "C:\..." parts
    name = re.sub(r"[^\w .()\-]", "_", name).strip(" .")        # letters, digits, space . _ - ( )
    if not name or len(name) > 120 or name.startswith("."):
        return None
    return name


ZIP_FORMATS = {".docx", ".pptx", ".xlsx"}       # Office files are zip archives inside


def check_file_contents(name: str, data: bytes, max_unzipped_mb: int = 100, max_pdf_pages: int = 300) -> str | None:
    """Return a reason to refuse the file, or None if it looks safe to parse."""
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        if not data.startswith(b"%PDF"):
            return "not a real PDF"
        try:
            from pypdf import PdfReader
            pages = len(PdfReader(BytesIO(data)).pages)
        except Exception:
            return "the PDF is damaged"
        if pages > max_pdf_pages:
            return f"more than {max_pdf_pages} pages"
    elif ext in ZIP_FORMATS:
        if not data.startswith(b"PK"):
            return f"not a real {ext} file"
        try:
            with zipfile.ZipFile(BytesIO(data)) as z:
                infos = z.infolist()
        except zipfile.BadZipFile:
            return "the file is damaged"
        # A "zip bomb" is tiny when packed but enormous when unpacked.
        if len(infos) > 5000 or sum(i.file_size for i in infos) > max_unzipped_mb * 1_000_000:
            return "it unpacks to an unsafe size"
    else:                                         # .txt .md .csv must be readable text
        if b"\x00" in data[:8000]:
            return "not a text file"
    return None
