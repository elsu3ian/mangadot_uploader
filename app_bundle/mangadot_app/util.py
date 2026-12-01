"""Small shared helpers with no natural home in auth/net/parser/uploader -
string formatting and sensitive-data redaction used by more than one module."""
import os
import re
import tempfile
import urllib.parse
from pathlib import Path

_HOME_DIR_STR = str(Path.home())

COUNTRY_NAMES = {
    "KR": "South Korea", "JP": "Japan", "CN": "China", "TW": "Taiwan",
    "US": "United States", "GB": "United Kingdom", "FR": "France",
    "TH": "Thailand", "ID": "Indonesia", "VN": "Vietnam",
}
LANGUAGES = [
    ("ar", "Arabic"), ("bn", "Bengali"), ("bg", "Bulgarian"), ("my", "Burmese"),
    ("zh", "Chinese (Simplified)"), ("zh-hk", "Chinese (Traditional)"), ("cs", "Czech"),
    ("da", "Danish"), ("nl", "Dutch"), ("en", "English"), ("tl", "Filipino"),
    ("fi", "Finnish"), ("fr", "French"), ("ka", "Georgian"), ("de", "German"),
    ("el", "Greek"), ("he", "Hebrew"), ("hi", "Hindi"), ("hu", "Hungarian"),
    ("id", "Indonesian"), ("it", "Italian"), ("ja", "Japanese"), ("ko", "Korean"),
    ("la", "Latin"), ("lt", "Lithuanian"), ("ms", "Malay"), ("mn", "Mongolian"),
    ("no", "Norwegian"), ("fa", "Persian"), ("pl", "Polish"), ("pt", "Portuguese"),
    ("pt-br", "Portuguese (Brazil)"), ("ro", "Romanian"), ("ru", "Russian"),
    ("es", "Spanish"), ("es-la", "Spanish (Latin America)"), ("sv", "Swedish"),
    ("th", "Thai"), ("tr", "Turkish"), ("uk", "Ukrainian"), ("vi", "Vietnamese")
]

def format_origin(code):
    if not code:
        return ""
    return COUNTRY_NAMES.get(code.strip().upper(), code.strip().upper())


def redact_home_path(text):
    text = str(text)
    if _HOME_DIR_STR and _HOME_DIR_STR in text:
        text = text.replace(_HOME_DIR_STR, "~")
    return text


def redact_proxy_url(proxy_url):
    try:
        parsed = urllib.parse.urlsplit(proxy_url)
        if parsed.username or parsed.password:
            netloc = parsed.hostname or ""
            if parsed.port:
                netloc += f":{parsed.port}"
            return urllib.parse.urlunsplit((parsed.scheme, f"[REDACTED]@{netloc}", parsed.path, parsed.query, parsed.fragment))
        return proxy_url
    except ValueError:
        return proxy_url


_STRIP_ANSI_RE = re.compile(r'\033\[[0-9;?]*[A-Za-z]')


def strip_ansi(text):
    return _STRIP_ANSI_RE.sub('', str(text))


def fmt_size(bytes_: int) -> str:
    if bytes_ == 0:
        return "0 B"
    gb = bytes_ / (1024 ** 3)
    if gb >= 1:
        return f"{gb:.2f} GB"
    mb = bytes_ / (1024 ** 2)
    if mb >= 1:
        return f"{mb:.2f} MB"
    kb = bytes_ / 1024
    if kb >= 1:
        return f"{kb:.2f} KB"
    return f"{bytes_} B"


def fmt_duration(seconds) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h: return f"{h}h {m}m {s}s"
    if m: return f"{m}m {s}s"
    return f"{s}s"


def clean_token(token) -> str:
    """Sanitizes a pasted upload token (strips quotes, whitespace, newlines, and Bearer prefix)."""
    t = re.sub(r"[\r\n]+", "", str(token or "")).strip()
    t = t.strip("'\"").strip()
    if t.lower().startswith("bearer "):
        t = t[7:].strip().strip("'\"").strip()
    return t


def mask_token(token) -> str:
    """Masks an upload token for safe UI/API/log display (e.g. 'mdot_jIyj...cFxd')."""
    t = str(token or "").strip()
    if not t:
        return ""
    if len(t) <= 10:
        return t[:2] + "..." + t[-2:] if len(t) > 4 else "***"
    return f"{t[:9]}...{t[-4:]}"


_TOKEN_SECRET_RE = re.compile(r"\bmdot_[A-Za-z0-9_-]{6,}\b")


def redact_tokens(text) -> str:
    """Replaces any raw mdot_... upload tokens embedded in text with their masked form."""
    if text is None:
        return ""
    return _TOKEN_SECRET_RE.sub(lambda m: mask_token(m.group(0)), str(text))


def atomic_write_bytes(path, data: bytes) -> Path:
    """Writes bytes atomically: temp file in the same directory + fsync + os.replace."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=p.name + ".tmp.", dir=str(p.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return p


def atomic_write_text(path, text: str, encoding="utf-8") -> Path:
    """Atomic text-file write (see atomic_write_bytes)."""
    return atomic_write_bytes(path, str(text).encode(encoding))