"""Image and comic compressor, and the MangaDot compression every upload goes through.

No Qt and no imports from this package: mangadot.py loads this file by path, and
it also runs on its own (`python compressor.py --help`).

Two jobs:
  make_upload_copy()  the exact settings MangaDot uses on its side, applied
                      before the upload. A page that would not get smaller stays
                      as it is, and so does the archive as a whole.
  process_file()      the standalone compressor and converter, driven by Options.

The source file is only ever replaced when process_file() is told to. Pillow is
required, 7-Zip for rar and 7z comics, and ffmpeg for videos. mozjpeg, oxipng,
pillow-heif and pillow-jxl-plugin are used when they are installed.

Three parts are in files of their own: compressor_jpeg.py turns and crops a JPEG
without loss, compressor_video.py runs ffmpeg, and compressor_stitch.py finds and
joins double pages.
"""
import argparse
import concurrent.futures as futures
import contextlib
import ctypes
import importlib.util
import io
import itertools
import json
import logging
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
import zlib
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)


def _part(name):
    """One of this file's helpers beside it, also when this file was loaded by its path."""
    if __package__:
        return importlib.import_module(f".{name}", __package__)
    full = f"_mangadot_{name}"
    if full not in sys.modules:
        spec = importlib.util.spec_from_file_location(full, Path(__file__).with_name(f"{name}.py"))
        sys.modules[full] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[full])
    return sys.modules[full]


compressor_jpeg, compressor_video = _part("compressor_jpeg"), _part("compressor_video")
compressor_stitch = _part("compressor_stitch")
VideoOptions = compressor_video.VideoOptions

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".avif", ".jxl", ".heic", ".heif", ".tif", ".tiff")
# Also opened, but never touched inside a comic.
MORE_IMAGE_EXTS = (".jfif", ".jpe", ".apng", ".dib", ".tga", ".psd", ".jp2", ".j2k", ".jpx", ".ico", ".icns", ".cur", ".dds",
                   ".ppm", ".pgm", ".pbm", ".pnm", ".pcx", ".qoi", ".sgi", ".xbm", ".xpm")
ALL_IMAGE_EXTS = IMAGE_EXTS + MORE_IMAGE_EXTS
VIDEO_EXTS = compressor_video.VIDEO_EXTS
ARCHIVE_EXTS = (".cbz", ".zip", ".cb7", ".7z", ".cbr", ".rar")
EXT_FOR = {"jpeg": ".jpg", "png": ".png", "webp": ".webp", "avif": ".avif", "jxl": ".jxl"}
# Formats that are only for converting to: they make files larger. Pillow's name, ending, and ours.
OTHER_FORMATS = {
    "gif": ("GIF", ".gif", "GIF"), "bmp": ("BMP", ".bmp", "BMP"), "tiff": ("TIFF", ".tiff", "TIFF"),
    "jp2": ("JPEG2000", ".jp2", "JPEG 2000"), "heic": ("HEIF", ".heic", "HEIC"), "ico": ("ICO", ".ico", "ICO (icon)"),
    "icns": ("ICNS", ".icns", "ICNS (Mac icon)"), "tga": ("TGA", ".tga", "TGA"), "dds": ("DDS", ".dds", "DDS"),
    "qoi": ("QOI", ".qoi", "QOI"), "ppm": ("PPM", ".ppm", "PPM"), "pcx": ("PCX", ".pcx", "PCX"), "sgi": ("SGI", ".sgi", "SGI"),
    "pdf": ("PDF", ".pdf", "PDF"), "eps": ("EPS", ".eps", "EPS"),
}
WEBP_MAX_SIDE = 16383

# What MangaDot does to every page (libvips): WebP, effort 6, metadata stripped,
# lossless for black and white and lossy for colour, both at quality 82.
MANGADOT_QUALITY = 82
MANGADOT_EFFORT = 6

# Scores from similarity(): 100 is identical.
VISUALLY_LOSSLESS_SCORE = 94.0
# The score is a rough guide, so "looks the same" never goes below these either.
VISUAL_FLOOR = {"jpeg": 80, "webp": 75, "avif": 55, "jxl": 80}
MIN_QUALITY, MAX_QUALITY = 20, 98
# How close "looks the same" has to be: the score, and how far that moves the floor.
LOOKS = {"closest": (97.0, 8), "normal": (VISUALLY_LOSSLESS_SCORE, 0), "smaller": (89.0, -15)}


class CompressorError(Exception):
    pass


class Stopped(Exception):
    """The caller asked to stop (pause, cancel or a closed window)."""


@dataclass(frozen=True)
class Options:
    mode: str = "lossless"          # lossless | visual | quality | target | convert (always write fmt, larger or not)
    fmt: str = "best"               # best | keep | jpeg | png | webp | avif | jxl | one of OTHER_FORMATS
    quality: int = 82               # quality mode
    target_bytes: int = 0           # target mode: the most the whole file may be
    effort: str = "normal"          # fast | normal | max
    max_width: int = 0              # never enlarges; 0 = no limit
    max_height: int = 0
    crop: tuple = ()                # the part to keep: left, top, right, bottom from 0 to 1, or in pixels
    exact_crop: bool = False        # encode a JPEG again rather than crop it on its block grid
    trim: bool = False              # cut plain borders off
    rotate: int = 0                 # clockwise: 0, 90, 180 or 270
    mirror: bool = False            # left to right
    flip: bool = False              # top to bottom
    shape: tuple = ()               # stretch to these proportions, such as (2, 3)
    smart_resize: str = ""          # shrink to the size the picture's own detail needs: gentle | balanced | strong
    split: str = ""                 # cut double pages of comics in two: "rtl" or "ltr" reading order
    bw_shades: int = 0              # 0 = keep all; 16, 8 or 4 grey levels on B&W pages
    metadata: str = "none"          # none | no-location | keep; a colour profile always stays
    look: str = "normal"            # visual mode: closest | normal | smaller
    sharp_colour: bool = True       # keep coloured edges crisp in lossy WebP
    near_lossless: int = 0          # lossless mode: pixels may be off by this much: 1, 2 or 4
    keep_rgb: bool = False          # don't store grey pictures as greyscale
    video: VideoOptions = VideoOptions()
    min_saving: int = 0             # percent a page must shrink by, or it stays as it is
    allow_bigger: bool = False      # converting: write the new format even if it is larger

    @property
    def keep_metadata(self) -> bool:
        return self.metadata != "none"

    @property
    def edits(self) -> bool:
        """Whether the picture itself is changed, not only how it is stored."""
        return bool(self.crop or self.trim or self.rotate or self.mirror or self.flip or self.shape
                    or self.smart_resize or self.split or self.max_width or self.max_height)


@dataclass
class ImageResult:
    data: bytes
    ext: str
    how: str                        # what was done, for people
    changed: bool
    tried: tuple = ()               # (description, bytes) of everything that was made


@dataclass
class FileResult:
    source: Path
    output: Path | None
    before: int
    after: int
    how: str
    error: str = ""
    pages: int = 0
    pages_changed: int = 0
    tried: tuple = ()               # see ImageResult; empty for comics
    start: float = 0.0              # videos: where in the source the result starts


# ------------------------------------------------------------------ libraries

@lru_cache(maxsize=None)
def _pil():
    try:
        from PIL import Image
    except ImportError as e:
        raise CompressorError("Pillow is not installed (pip install Pillow).") from e
    with contextlib.suppress(ImportError):
        import pillow_heif
        # AVIF is Pillow's own; this one only adds HEIC reading.
        pillow_heif.register_heif_opener()
    with contextlib.suppress(ImportError):
        import pillow_jxl  # noqa: F401  (registers itself)
    Image.init()
    return Image


@lru_cache(maxsize=None)
def _mozjpeg():
    try:
        import mozjpeg_lossless_optimization
        return mozjpeg_lossless_optimization
    except ImportError:
        return None


@lru_cache(maxsize=None)
def _oxipng():
    try:
        import oxipng
        return oxipng
    except ImportError:
        return None


def available() -> bool:
    try:
        _pil()
        return True
    except CompressorError:
        return False


def output_formats() -> list[str]:
    """The formats this computer can write."""
    names = {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP", "avif": "AVIF", "jxl": "JXL"}
    save = _pil().SAVE
    return [f for f, pil_name in names.items() if pil_name in save]


def other_formats() -> list[str]:
    """More formats this computer can write, for converting."""
    save = _pil().SAVE
    more = [f for f, (pil_name, _ext, _name) in OTHER_FORMATS.items() if pil_name in save]
    return (["jxl"] if "JXL" not in save and compressor_video.can_write_jxl() else []) + more


def _open(data, ext=""):
    """Pillow's picture, also for HEIC and JPEG XL without their plugins when there is an ffmpeg."""
    try:
        return _pil().open(io.BytesIO(data))
    except _pil().DecompressionBombError:
        raise
    except Exception:
        if ext.lower() not in (".heic", ".heif", ".jxl", ".avif", ".psd", ".dds"):
            raise
        png = compressor_video.read_picture(data, ext.lower())
        if not png:
            raise
        im = _pil().open(io.BytesIO(png))
        im.format = "HEIF" if ext.lower() in (".heic", ".heif") else ext[1:].upper()
        im.by_ffmpeg = True
        return im


# ------------------------------------------------------------------ worker threads

_pool_lock = threading.Lock()
_pool_instance = None
images_at_once = 0                  # 0 = one fewer than the processor has threads


def set_images_at_once(count):
    global images_at_once, _pool_instance
    with _pool_lock:
        if count != images_at_once:
            images_at_once = count
            old, _pool_instance = _pool_instance, None
            if old is not None:
                old.shutdown(wait=False)        # what it has started is still finished


def _stay_fast():
    """Asks Windows not to move this process to the slow cores while its window is in the
    background. On a laptop with both kinds that makes compressing take twice as long."""
    if os.name != "nt":
        return
    try:
        state = (ctypes.c_uint32 * 3)(1, 1, 0)      # version, "execution speed", off
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetProcessInformation(ctypes.c_void_p(kernel.GetCurrentProcess()), 4, ctypes.byref(state), ctypes.sizeof(state))
    except (AttributeError, OSError):
        pass                                        # an older Windows, without this


def _pool():
    """One pool for the whole app, so four uploads at once don't start four times
    as many threads. Encoding releases the GIL, so threads really run in parallel."""
    global _pool_instance
    with _pool_lock:
        if _pool_instance is None:
            workers = images_at_once or max(1, min(12, (os.cpu_count() or 2) - 1))
            _stay_fast()
            _pool_instance = futures.ThreadPoolExecutor(workers, thread_name_prefix="compress")
        return _pool_instance


def _map_in_order(fn, items, stop=None):
    """fn over items on the pool, results in order. Only a few items are in memory
    at once. Raises Stopped soon after stop() turns true."""
    pool = _pool()
    window = pool._max_workers + 2
    items = iter(items)
    running = []
    try:
        while True:
            if stop is not None and stop():
                raise Stopped
            for item in itertools.islice(items, window - len(running)):
                running.append(pool.submit(fn, item))
            if not running:
                return
            while stop is not None:
                if stop():
                    raise Stopped
                if futures.wait(running[:1], timeout=0.2).done:
                    break
            yield running.pop(0).result()
    finally:
        for f in running:
            f.cancel()


# ------------------------------------------------------------------ looking at an image

def _has_other_profile(icc) -> bool:
    """A colour profile that changes how the image looks (anything but sRGB)."""
    return bool(icc) and b"sRGB" not in icc and "sRGB".encode("utf-16-be") not in icc


def _is_deep(im, data) -> bool:
    """More than 8 bits per channel, or an unusual gamma: Pillow would lose that."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        gamma = im.info.get("gamma")
        return data[24] == 16 or (gamma is not None and abs(gamma - 0.45455) > 0.005 and "srgb" not in im.info)
    if im.format == "TIFF":
        return any(b > 8 for b in (im.tag_v2.get(258) or (1,)))
    return im.mode[:1] in ("I", "F")


def _lossy_webp(data) -> bool:
    return data[:4] == b"RIFF" and data[8:12] == b"WEBP" and b"VP8 " in data[12:4096]


def _plain(im):
    """The same picture as L, RGB, LA or RGBA."""
    if im.mode in ("L", "RGB", "LA", "RGBA"):
        return im
    if im.mode == "1":
        return im.convert("L")
    if im.mode[:1] == "I":
        return im.convert("I").point(lambda v: v * (1 / 256)).convert("L")
    if "transparency" in im.info or im.mode in ("PA", "RGBa", "La"):
        return im.convert("RGBA")
    return im.convert("RGB")


def _channels_equal(im) -> bool:
    from PIL import ImageChops
    r, g, b = im.split()[:3]
    return ImageChops.difference(r, g).getbbox() is None and ImageChops.difference(g, b).getbbox() is None


def is_black_and_white(im) -> bool:
    """True when the page has no real colour. JPEG leaves faint colour noise on grey
    pages, so it is averaged out first and a tiny coloured share is allowed."""
    if im.mode in ("1", "L", "LA"):
        return True
    from PIL import ImageChops
    small = im.convert("RGB")
    if min(small.size) >= 32:
        small = small.reduce(4)
    r, g, b = small.split()
    high = ImageChops.lighter(ImageChops.lighter(r, g), b)
    low = ImageChops.darker(ImageChops.darker(r, g), b)
    spread = ImageChops.subtract(high, low).histogram()
    return sum(spread[17:]) <= small.width * small.height // 1000


def similarity(a, b) -> float:
    """How alike two same-size pictures look, 0 to 100 (100 = identical).

    SSIM over 8x8 blocks. Half of the score is the average and half the worst
    twentieth, so one badly damaged area counts. The colour channels are checked
    too, at half size because the eye sees colour less sharply, and the lowest of
    the three decides."""
    from PIL import ImageMath
    Image = _pil()

    def blocks(im):
        return im.reduce(8) if min(im.size) >= 8 else im

    def channel(x, y):
        x, y = x.convert("F"), y.convert("F")
        run = ImageMath.lambda_eval
        mx, my = blocks(x), blocks(y)
        xx = blocks(run(lambda v: v["x"] * v["x"], x=x))
        yy = blocks(run(lambda v: v["y"] * v["y"], y=y))
        xy = blocks(run(lambda v: v["x"] * v["y"], x=x, y=y))
        ssim = run(
            lambda v: 1000.0 * ((2 * v["mx"] * v["my"] + 6.5025) * (2 * (v["xy"] - v["mx"] * v["my"]) + 58.5225))
            / ((v["mx"] * v["mx"] + v["my"] * v["my"] + 6.5025)
               * (v["xx"] - v["mx"] * v["mx"] + v["yy"] - v["my"] * v["my"] + 58.5225)),
            mx=mx, my=my, xx=xx, yy=yy, xy=xy)
        values = sorted(max(0.0, v) for v in memoryview(ssim.tobytes()).cast("f"))
        worst = values[:max(1, len(values) // 20)]
        return (sum(values) / len(values) + sum(worst) / len(worst)) / 20.0

    if a.size != b.size:
        return 0.0
    if "A" in a.mode or "A" in b.mode:
        white = Image.new("RGBA", a.size, "white")
        a, b = (Image.alpha_composite(white, i.convert("RGBA")) for i in (a, b))
    if a.mode == "L" and b.mode == "L":
        return min(100.0, channel(a, b))
    (ya, *colour_a), (yb, *colour_b) = (i.convert("RGB").convert("YCbCr").split() for i in (a, b))
    scores = [channel(ya, yb)]
    for x, y in zip(colour_a, colour_b):
        scores.append(channel(x.reduce(2), y.reduce(2)))
    return min(100.0, *scores)


class _ArrowArray(ctypes.Structure):
    """Where the pixels are, as Pillow hands them out without a copy."""


_ArrowArray._fields_ = [(name, ctypes.c_int64) for name in ("length", "nulls", "offset", "n_buffers", "n_children")] + [
    ("buffers", ctypes.POINTER(ctypes.c_void_p)), ("children", ctypes.POINTER(ctypes.POINTER(_ArrowArray)))]


def _same_memory(a, b) -> bool:
    """Whether two pictures hold the same bytes. Unlike tobytes() this copies nothing and
    lets the other threads run. False can also mean that it can't tell."""
    try:
        pointer = ctypes.pythonapi.PyCapsule_GetPointer
        pointer.restype, pointer.argtypes = ctypes.c_void_p, [ctypes.py_object, ctypes.c_char_p]
        compare = (ctypes.cdll.msvcrt if os.name == "nt" else ctypes.CDLL(None)).memcmp
        compare.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        capsules = [im.__arrow_c_array__() for im in (a, b)]        # these keep the memory in place
        spots = []
        for _schema, capsule in capsules:
            array = ctypes.cast(pointer(capsule, b"arrow_array"), ctypes.POINTER(_ArrowArray)).contents
            if array.n_children:
                array = array.children[0].contents
            spots.append(array.buffers[1])
        size = a.width * a.height * (1 if a.mode == "L" else 4)
        return all(spots) and compare(*spots, size) == 0
    except (AttributeError, ValueError, OSError):       # an older Pillow, or pixels in several places
        return False


def _same_pixels(im, data) -> bool:
    try:
        with _pil().open(io.BytesIO(data)) as other:
            if other.size != im.size:
                return False
            mode = im.mode if im.mode == other.mode and im.mode in ("L", "RGB") else "RGBA"
            other.load()
            # convert() copies even when there is nothing to convert.
            a, b = (p if p.mode == mode else p.convert(mode) for p in (im, other))
            return _same_memory(a, b) or a.tobytes() == b.tobytes()
    except Exception:
        return False


def _same_file_pixels(data, other) -> bool:
    with _pil().open(io.BytesIO(data)) as im:
        return _same_pixels(im, other)


# ------------------------------------------------------------------ encoders

_WEBP_METHOD = {"fast": 2, "normal": 4, "max": 6}
_AVIF_SPEED = {"fast": 8, "normal": 8, "max": 6}
_JXL_EFFORT = {"fast": 3, "normal": 7, "max": 9}
# (method, quality) for lossless WebP, where quality is only how hard it tries, for grey
# and colour pages. Measured on seven kinds of pages: on colour, method 5 saves 2 to 4%
# over 4, and a higher quality only takes longer. Grey pages need a high quality.
_WEBP_LOSSLESS = {"fast": ((4, 80), (4, 50)), "normal": ((6, 90), (5, 50)), "max": ((6, 100), (6, 100))}


def _save(im, fmt, **kwargs) -> bytes:
    out = io.BytesIO()
    im.save(out, format=fmt, **kwargs)
    return out.getvalue()


def _mozjpeg_run(data, keep_markers) -> bytes:
    moz = _mozjpeg()
    return moz.optimize(data, copy=moz.COPY_MARKERS.ALL if keep_markers else moz.COPY_MARKERS.NONE)


def _repack_jpeg(data, keep_metadata, has_profile, ours=False) -> bytes | None:
    """Smaller JPEG with the same pixels: only its internal packing is redone. None when
    that isn't possible. A damaged picture can end the process mozjpeg runs in, so one
    that isn't `ours`, made here a moment ago, goes to a helper process."""
    if _mozjpeg() is None:
        return None
    if ours:
        return _mozjpeg_run(data, keep_metadata or has_profile)
    try:
        return _helpers.run(data, "mozjpeg", keep_metadata or has_profile)
    except (OSError, struct.error):
        logger.info("mozjpeg can't read this JPEG", exc_info=True)
        return None


def _oxipng_run(data, effort, keep_metadata) -> bytes:
    oxi = _oxipng()
    strip = oxi.StripChunks.none() if keep_metadata else oxi.StripChunks.safe()
    # No filter suits line art, Bigrams and Sub suit colour, Entropy suits noisy scans.
    # The other filters win little. Packing each of them in full (level 6) wins nothing more in twice the time.
    names = [n for n in dir(oxi.RowFilter) if n[0] != "_"] if effort == "max" else ["NoOp", "Bigrams", "Sub", "Entropy"]
    return oxi.optimize_from_memory(
        data, strip=strip, filter=[getattr(oxi.RowFilter, n) for n in names], fast_evaluation=True,
        deflate=oxi.Deflaters.libdeflater(8 if effort == "fast" else 12))


class _Helpers:
    """Small processes for the work that keeps Python's lock: oxipng, and turning a JPEG
    without loss. In this process pages would wait for each other and the window would freeze.
    Also for mozjpeg, which ends its process when a JPEG is damaged in the wrong place.

    A helper is this file (or the .exe) started with --png-helper. It reads jobs from
    its stdin and ends when that closes, so none is left behind if the app dies."""

    IDLE_SECONDS = 20

    def __init__(self):
        self._lock, self._idle, self._timer = threading.Lock(), [], None

    @staticmethod
    def _start():
        frozen = getattr(sys, "frozen", False)
        command = [sys.executable, HELPER_FLAG] if frozen else [sys.executable, os.path.abspath(__file__), HELPER_FLAG]
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env={**os.environ, "RAYON_NUM_THREADS": "2"}, **flags)

    def run(self, data, effort, keep_metadata) -> bytes | None:
        """The smaller PNG, or None when oxipng refuses it. Raises OSError when the
        helper can't be used."""
        with self._lock:
            helper = self._idle.pop()[1] if self._idle else None
        if helper is None or helper.poll() is not None:
            helper = self._start()
        try:
            helper.stdin.write(_HELPER_HEADER.pack(len(data), effort.encode(), keep_metadata))
            helper.stdin.write(data)
            helper.stdin.flush()
            size = _HELPER_SIZE.unpack(_read_exactly(helper.stdout, _HELPER_SIZE.size))[0]
            result = _read_exactly(helper.stdout, size) if size else None
        except BaseException:
            helper.kill()
            self._end(helper)
            raise
        with self._lock:
            self._idle.append((time.monotonic(), helper))
            if self._timer is None:
                self._schedule()
        return result

    def _schedule(self):
        self._timer = threading.Timer(self.IDLE_SECONDS, self._tidy)
        self._timer.daemon = True
        self._timer.start()

    def _tidy(self):
        with self._lock:
            limit = time.monotonic() - self.IDLE_SECONDS + 1
            old = [h for used, h in self._idle if used < limit]
            self._idle = [(used, h) for used, h in self._idle if used >= limit]
            self._timer = None
            if self._idle:
                self._schedule()
        for helper in old:
            self._end(helper)

    @staticmethod
    def _end(helper):
        for pipe in (helper.stdin, helper.stdout):
            with contextlib.suppress(OSError):
                pipe.close()
        with contextlib.suppress(subprocess.TimeoutExpired):
            helper.wait(5)


HELPER_FLAG = "--png-helper"
_HELPER_HEADER = struct.Struct("<Q8s?")         # size, effort, keep metadata
_HELPER_SIZE = struct.Struct("<Q")
_helpers = _Helpers()


def _read_exactly(stream, size) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise OSError("the PNG helper stopped")
    return data


def png_helper() -> int:
    """What a helper process does: jobs in on stdin, results out on stdout."""
    _stay_fast()
    # A windowed .exe has no sys.stdin or sys.stdout, but the pipes are there.
    jobs = sys.stdin.buffer if sys.stdin else open(0, "rb")
    results = sys.stdout.buffer if sys.stdout else open(1, "wb")
    while header := jobs.read(_HELPER_HEADER.size):
        size, effort, keep_metadata = _HELPER_HEADER.unpack(header)
        data = _read_exactly(jobs, size)
        try:
            kind = effort.rstrip(b"\0").decode()
            result = (_moved_jpeg(data) if kind == "jpeg" else _mozjpeg_run(data, keep_metadata) if kind == "mozjpeg"
                      else _oxipng_run(data, kind, keep_metadata))
        except Exception:
            result = b""
        results.write(_HELPER_SIZE.pack(len(result)))
        results.write(result)
        results.flush()
    return 0


def _repack_png(data, effort, keep_metadata=False) -> bytes | None:
    if _oxipng() is None:
        return None
    try:
        return _helpers.run(data, effort, keep_metadata)
    except (OSError, struct.error):
        logger.info("the PNG helper is not available, working without it", exc_info=True)
    try:
        return _oxipng_run(data, effort, keep_metadata)
    except Exception:
        return None


def _encode_png(im, extra) -> bytes:
    """The smallest PNG Pillow can make with exactly these pixels: real greyscale
    for grey pages and a palette for pages with few colours."""
    Image = _pil()
    versions = [im]
    flat = im
    if "A" in flat.mode and flat.getchannel("A").getextrema()[0] == 255:
        flat = flat.convert(flat.mode[:-1])
        versions = [flat]
    if "icc_profile" not in extra and flat.mode == "RGB" and _channels_equal(flat):
        flat = flat.getchannel("R")
        versions = [flat]
    if flat.mode in ("L", "RGB"):
        colours = flat.getcolors(256)
        if colours and flat.mode == "L" and len(colours) <= 16:
            levels = sorted(c for _n, c in colours)
            table = [0] * 256
            for i, level in enumerate(levels):
                table[level] = i
            paletted = flat.point(table)
            paletted.putpalette([v for level in levels for v in (level,) * 3])
            versions.append(paletted)
        elif colours and flat.mode == "RGB":
            versions.append(flat.convert("P", palette=Image.Palette.ADAPTIVE, colors=len(colours)))
    best = None
    for version in versions:
        kwargs = dict(extra)
        if version.mode == "P":
            used = len(version.getcolors())
            kwargs["bits"] = 1 if used <= 2 else 2 if used <= 4 else 4 if used <= 16 else 8
        encoded = _save(version, "PNG", optimize=True, **kwargs)
        if (best is None or len(encoded) < len(best)) and (version is im or _same_pixels(im, encoded)):
            best = encoded
    return best or _save(im, "PNG", optimize=True, **extra)


def _encode_lossless(im, fmt, extra, effort) -> bytes | None:
    """None when the format can't hold these pixels unchanged."""
    if fmt == "webp" and max(im.size) <= WEBP_MAX_SIDE:
        settings = {_WEBP_LOSSLESS[effort][0 if is_black_and_white(im) else 1]}
        if effort == "max":
            settings.add((5, 50))       # now and then smaller than the slowest setting
        return min((_save(im, "WEBP", lossless=True, exact=True, method=m, quality=q, **extra) for m, q in settings), key=len)
    if fmt == "jxl":
        return _save(im, "JXL", lossless=True, effort=_JXL_EFFORT[effort], num_threads=1,
                     use_original_profile=True, **extra)
    return None


def _encode_lossy(im, fmt, quality, extra, effort) -> bytes | None:
    if fmt == "jpeg":
        Image = _pil()
        if "A" in im.mode:
            rgba = im.convert("RGBA")
            im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), rgba).convert("RGB")
        if max(im.size) > 65500:
            return None
        encoded = _save(im, "JPEG", quality=min(quality, 95), optimize=True, progressive=True,
                        subsampling=0 if quality >= 90 else 2, **extra)
        if _mozjpeg() is not None:
            repacked = _repack_jpeg(encoded, bool(extra), False, ours=True)
            encoded = min(encoded, repacked, key=len)
        return encoded
    if fmt == "webp" and max(im.size) <= WEBP_MAX_SIDE:
        return _save(getattr(im, "sharper", im), "WEBP", quality=quality, method=_WEBP_METHOD[effort], **extra)
    if fmt == "avif":
        return _save(im, "AVIF", quality=quality, speed=_AVIF_SPEED[effort], max_threads=1,
                     subsampling="4:4:4" if quality >= 90 else "4:2:0", **extra)
    if fmt == "jxl":
        return _save(im, "JXL", quality=quality, effort=_JXL_EFFORT[effort], num_threads=1, **extra)
    return None


def _decoded(data):
    with _pil().open(io.BytesIO(data)) as im:
        im.load()
        return _plain(im)


_TILE, _TILE_EDGE = 192, 16


def _sample(im):
    """A small picture made of tiles from all over the page. The quality search runs on
    it instead of the whole page, which is several times faster."""
    tile, (width, height) = _TILE, im.size
    columns, rows = width // tile, height // tile
    count = 12 if columns * rows < 100 else 16
    if columns * rows < count * 2:
        return im
    if hasattr(im, "sharper"):
        plain = _sample(_pil().merge(im.mode, im.split()))
        plain.sharper = _sample(im.sharper)
        return plain
    mosaic = _pil().new(im.mode, (4 * tile, count // 4 * tile))
    for i in range(count):
        spot = (2 * i + 1) * columns * rows // (2 * count)
        row = spot // columns
        left, top = (spot + row) % columns * tile, row * tile
        mosaic.paste(im.crop((left, top, left + tile, top + tile)), (i % 4 * tile, i // 4 * tile))
    return mosaic


def _sharpen_colour(im):
    """Lossy WebP stores colour at half the size, which blurs coloured lines and letters.
    When that shows, `im.sharper` becomes a copy with the loss made up for beforehand,
    and that copy is what gets encoded."""
    from PIL import ImageChops
    if im.mode != "RGB" or max(im.size) > WEBP_MAX_SIDE or is_black_and_white(im):
        return

    def made_up_for(picture):
        back = _decoded(_save(picture, "WEBP", quality=100, method=0)).convert("RGB")
        half = [v // 2 for v in range(256)] * 3
        return ImageChops.subtract(ImageChops.add(picture, ImageChops.subtract(picture, back).point(half)),
                                   ImageChops.subtract(back, picture).point(half))

    sample = _sample(im)
    shown = _tile_insides if sample is not im else lambda picture: picture
    original, sharper = shown(sample), made_up_for(sample)
    results = []
    for candidate in (sample, sharper):
        encoded = _save(candidate, "WEBP", quality=80, method=2)
        results.append((similarity(original, shown(_decoded(encoded))), len(encoded)))
    (score, size), (new_score, new_size) = results
    if new_score - score > 0.3 + 25 * (new_size / size - 1):    # it has to be worth its bytes
        im.sharper = made_up_for(im)


def _nearly(im, off):
    """The picture with pixels changed by at most `off` (1, 2 or 4), where that makes
    it easier to pack. Smooth areas stay exact, or bands would show in them."""
    from PIL import ImageChops
    step = off * 2
    table = [min(255, (v + off) // step * step) for v in range(256)]
    channels = im.split()
    colours = channels[:-1] if "A" in im.mode else channels
    busy = _pil().new("L", im.size, 0)
    for channel in colours:
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            busy = ImageChops.lighter(busy, ImageChops.difference(channel, ImageChops.offset(channel, dx, dy)))
    busy = busy.point([0 if v < step else 255 for v in range(256)])
    rounded = [_pil().composite(channel.point(table), channel, busy) for channel in colours]
    return _pil().merge(im.mode, rounded + list(channels[len(colours):])) if len(channels) > 1 else rounded[0]


def _tile_insides(mosaic):
    """A _sample() without the edges of its tiles. Where two tiles meet, colours bleed
    into each other, which never happens on the page itself."""
    size = _TILE - 2 * _TILE_EDGE
    columns, rows = mosaic.width // _TILE, mosaic.height // _TILE
    insides = _pil().new(mosaic.mode, (columns * size, rows * size))
    for x, y in itertools.product(range(columns), range(rows)):
        left, top = x * _TILE + _TILE_EDGE, y * _TILE + _TILE_EDGE
        insides.paste(mosaic.crop((left, top, left + size, top + size)), (x * size, y * size))
    return insides


def _far_bigger(im, smallest) -> bool:
    """A quick guess from a sample: would a lossless WebP be clearly larger than
    `smallest` bytes? True for nearly every page that comes from a JPEG."""
    sample = _sample(im)
    if sample is im:
        return False
    encoded = _save(sample, "WEBP", lossless=True, method=0, quality=20)
    return len(encoded) * im.width * im.height / (sample.width * sample.height) > smallest * 1.5


class _Trial:
    """One format tried on the sample; remembers each quality it has tried."""

    def __init__(self, sample, fmt, extra, is_mosaic):
        self.sample, self.fmt, self.extra, self._made = sample, fmt, extra, {}
        self._shown = _tile_insides if is_mosaic else lambda im: im
        self._original = self._shown(sample)

    def encoded(self, quality):
        if quality not in self._made:
            self._made[quality] = _encode_lossy(self.sample, self.fmt, quality, self.extra, "fast")
        return self._made[quality]

    def size(self, quality):
        return len(self.encoded(quality))

    def score(self, quality):
        return similarity(self._original, self._shown(_decoded(self.encoded(quality))))

    def lowest_that_scores(self, wanted, low):
        high, best = MAX_QUALITY, None
        while low <= high:
            middle = (low + high) // 2
            if self.score(middle) >= wanted:
                best, high = middle, middle - 1
            else:
                low = middle + 1
        return best

    def highest_that_fits(self, budget):
        if self.size(MIN_QUALITY) > budget:
            return None
        low, high, best = MIN_QUALITY, MAX_QUALITY, None
        while low <= high:
            middle = (low + high) // 2
            if self.size(middle) <= budget:
                best, low = middle, middle + 1
            else:
                high = middle - 1
        return best


def _trials(im, formats, extra):
    sample = _sample(im)
    return [t for f in formats if (f != "webp" or max(im.size) <= WEBP_MAX_SIDE)
            and (t := _Trial(sample, f, extra, sample is not im)).encoded(MAX_QUALITY)]


def _match_look(im, targets, wanted, extra, effort):
    """The smallest (bytes, format) that scores at least `wanted`, or None.
    targets maps each format to try to the lowest quality allowed for it.

    The sample picks the format and a starting quality; the whole page decides."""
    found = []
    for trial in _trials(im, targets, extra):
        quality = trial.lowest_that_scores(wanted, targets[trial.fmt])
        if quality is not None:
            found.append((trial.size(quality), trial.fmt, quality))
    for _size, fmt, quality in sorted(found):
        best, tried = None, set()
        while quality not in tried and len(tried) < 5:
            tried.add(quality)
            encoded = _encode_lossy(im, fmt, quality, extra, effort)
            spare = similarity(im, _decoded(encoded)) - wanted if encoded else -1.0
            if spare >= 0:
                best = encoded if best is None else min(best, encoded, key=len)
                if spare < 0.4:
                    break
                quality = max(targets[fmt], quality - (2 if spare < 1.5 else 5))
            elif best is not None:
                break
            else:
                quality = min(MAX_QUALITY, quality + (3 if spare > -1.0 else 8))
        if best is not None:
            return best, fmt
    return None


def _fit_size(im, trial, budget, extra, effort):
    """The page at the best quality that fits the budget, or None."""
    sample = trial.sample.size
    scale = im.width * im.height / (sample[0] * sample[1])      # page bytes per sample byte
    best, best_quality, tried = None, 0, set()
    for _ in range(6):
        quality = trial.highest_that_fits(budget / scale) or MIN_QUALITY
        if quality in tried:
            break
        tried.add(quality)
        encoded = _encode_lossy(im, trial.fmt, quality, extra, effort)
        if encoded is None:
            return None
        scale = len(encoded) / trial.size(quality)
        if len(encoded) <= budget:
            if best is None or quality > best_quality:
                best, best_quality = encoded, quality
            if len(encoded) > budget * 0.96:
                break
    if best is None and MIN_QUALITY not in tried:
        encoded = _encode_lossy(im, trial.fmt, MIN_QUALITY, extra, effort)
        best = encoded if len(encoded) <= budget else None
    return best


# ------------------------------------------------------------------ edits

def _trim(im):
    """Cuts plain borders in the colour of the top left corner, a hair of tolerance."""
    from PIL import ImageChops
    rgb = im.convert("RGB")
    edge = _pil().new("RGB", rgb.size, rgb.getpixel((0, 0)))
    box = ImageChops.difference(rgb, edge).convert("L").point(lambda v: 255 if v > 12 else 0).getbbox()
    return im.crop(box) if box else im


# A page shrunk and enlarged again has to stay at least this similar().
SMART_RESIZE_SCORE = {"gentle": 99.0, "balanced": 98.0, "strong": 95.0}


def _smart_scale(im, strength="balanced") -> float:
    """How far the picture can shrink before detail is lost. Scans that were enlarged
    once, and soft ones, hold less detail than their size suggests."""
    Image = _pil()
    if "A" in im.mode or im.mode not in ("L", "RGB"):
        im = im.convert("RGB")

    def keeps_detail(scale):
        small = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.LANCZOS)
        return similarity(im, small.resize(im.size, Image.Resampling.BICUBIC)) >= SMART_RESIZE_SCORE[strength]

    low, high = max(25, math.ceil(100 * min(1.0, 320 / min(im.size)))), 100
    while high - low > 3:
        middle = (low + high) // 2
        low, high = (low, middle) if keeps_detail(middle / 100) else (middle, high)
    return 1.0 if high >= 95 else high / 100


def _crop_shares(crop, width, height):
    """A crop as parts of the picture, 0 to 1. Numbers above 1 are pixels."""
    if not crop or max(crop) <= 1:
        return crop or (0, 0, 1, 1)
    left, top, right, bottom = crop
    if left >= width or top >= height:
        raise CompressorError("The part to keep lies outside this picture.")
    return left / width, top / height, min(1, right / width), min(1, bottom / height)


def _edit(im, opts):
    """(picture, note). The note is empty when nothing had to change."""
    Image = _pil()
    notes = []
    if opts.crop:
        left, top, right, bottom = _crop_shares(opts.crop, *im.size)
        box = (round(left * im.width), round(top * im.height), round(right * im.width), round(bottom * im.height))
        if box != (0, 0, *im.size) and box[2] > box[0] and box[3] > box[1]:
            im = im.crop(box)
            notes.append("cropped")
    if opts.rotate % 360:
        turn = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                270: Image.Transpose.ROTATE_90}[opts.rotate % 360]
        im = im.transpose(turn)
        notes.append("turned")
    if opts.trim:
        cut = _trim(im)
        if cut.size != im.size:
            im = cut
            notes.append("trimmed")
    if opts.mirror:
        im = im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if opts.flip:
        im = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    if opts.mirror or opts.flip:
        notes.append("mirrored")
    if opts.shape:
        wide, high = opts.shape
        width = max(1, round((im.width * im.height * wide / high) ** 0.5))
        size = (width, max(1, round(width * high / wide)))
        if abs(im.width * high / (im.height * wide) - 1) > 0.005:
            im = im.resize(size, Image.Resampling.LANCZOS)
            notes.append(f"stretched to {wide:g}:{high:g}")
    smart = _smart_scale(im, opts.smart_resize) if opts.smart_resize else 1.0
    scale = min(smart, opts.max_width / im.width if opts.max_width else 1.0,
                opts.max_height / im.height if opts.max_height else 1.0)
    if scale < 1.0:
        im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.LANCZOS)
        notes.append("resized")
    if opts.bw_shades and is_black_and_white(im) and "A" not in im.mode:
        steps = opts.bw_shades - 1
        im = im.convert("L").point([round(round(v * steps / 255) * 255 / steps) for v in range(256)])
        notes.append(f"{opts.bw_shades} shades")
    return im, ", ".join(notes)


# ------------------------------------------------------------------ one image

def _source_format(im) -> str:
    return {"JPEG": "jpeg", "MPO": "jpeg", "PNG": "png", "WEBP": "webp", "AVIF": "avif", "JXL": "jxl"}.get(im.format, "")


def _name_of(fmt) -> str:
    return {"jpeg": "JPEG", "png": "PNG", "webp": "WebP", "avif": "AVIF", "jxl": "JPEG XL"}[fmt]


def process_image(data: bytes, name: str, opts: Options, lossless=None) -> ImageResult:
    """Compresses or converts one image. Returns the original bytes when nothing
    smaller came out. Raises CompressorError when the image can't be read.

    `lossless` is what the lossless mode made of this image, if that is known already:
    (bytes, format, description). It saves doing that part again."""
    Image = _pil()
    from PIL import ImageOps
    ext = os.path.splitext(name)[1].lower()
    try:
        with _open(data, ext) as opened:
            still = opts.mode == "convert" and opts.fmt not in ("best", "keep", "webp", "avif", "gif", "png")
            several = getattr(opened, "n_frames", 1) > 1 and opened.format in ("GIF", "PNG", "WEBP", "TIFF", "AVIF")
            if several and opened.format in ("GIF", "PNG", "WEBP") and not still:
                return _process_animation(opened, data, ext, opts)
            if several and opts.mode != "convert":
                return ImageResult(data, ext, "Left alone: it holds several pictures", False)
            opened.load()
            source = _source_format(opened)
            deep = _is_deep(opened, data)
            icc = opened.info.get("icc_profile")
            exif = opened.info.get("exif") if opts.keep_metadata else None
            if exif and opts.metadata == "no-location":
                exif = _blank_places(exif)
            orientation = opened.getexif().get(274, 1)
            turned = orientation != 1
            original_mode, original_format = opened.mode, opened.format
            im = _plain(ImageOps.exif_transpose(opened) if turned else opened)
    except Image.DecompressionBombError as e:
        raise CompressorError("The image is too large to open safely.") from e
    except CompressorError:
        raise
    except Exception as e:
        raise CompressorError("This image can't be read. It may be damaged.") from e

    unchanged = ImageResult(data, ext, "Already as small as it gets", False)
    if opts.metadata == "no-location":
        data = _without_location(data)
    if original_mode in ("CMYK", "YCCK", "LAB") and _has_other_profile(icc):
        icc = None                      # a print profile makes no sense on RGB pixels
    extra = {}
    if _has_other_profile(icc):
        extra["icc_profile"] = icc
    if exif:
        if turned:
            tags = Image.Exif()
            tags.load(exif)
            tags.pop(274, None)
            exif = tags.tobytes()
        extra["exif"] = exif
    im, note = _edit(im, opts)
    edited = bool(note)
    if several:
        note = f"{note}, first picture only" if note else "first picture only"

    lossy_source = source in ("jpeg", "avif") or original_format in ("HEIF", "JPEG2000") or (source == "webp" and _lossy_webp(data))
    formats = output_formats()
    if opts.fmt in OTHER_FORMATS or (opts.fmt == "jxl" and "jxl" not in formats):
        return _convert(im, opts, extra, note, lossy_source, deep)
    if opts.mode == "convert":
        # Every pixel is kept when nothing was lost before and the format can. A photo that
        # was lossy already would only get many times larger that way.
        exact = opts.fmt in ("best", "keep", "png") or opts.fmt == source or (opts.fmt in ("webp", "jxl") and not lossy_source)
        opts = replace(opts, mode="lossless" if exact else "quality", allow_bigger=True)
    if opts.fmt == "keep":
        wanted = [source if source in formats else "png"]
    elif opts.fmt == "best":
        wanted = [f for f in ("png", "webp", "avif", "jpeg") if f in formats]
    elif opts.fmt in formats:
        wanted = [opts.fmt]
    else:
        raise CompressorError(f"This computer can't write {opts.fmt.upper()} files.")

    if deep and opts.mode == "lossless":
        # 16-bit or odd gamma: only oxipng keeps every bit of it.
        if source == "png" and not edited and "png" in wanted:
            smaller = _repack_png(data, opts.effort, opts.keep_metadata)
            if smaller and len(smaller) < len(data):
                return ImageResult(smaller, ext, "Lossless PNG", True)
        return ImageResult(data, ext, "Left alone: more than 8 bits per colour", False)

    choices = []                        # (bytes, format, description)
    # What a JPEG can't do by moving its blocks around.
    turned_only_by_pixels = bool(opts.exact_crop or opts.trim or opts.shape or opts.smart_resize or opts.bw_shades
                                 or opts.max_width or opts.max_height)

    def add(encoded, fmt, how):
        if encoded:
            choices.append((encoded, fmt, how))

    def add_png():
        # oxipng is slow and WebP usually wins, so it only runs when PNG is close.
        unedited = source == "png" and not edited
        if unedited and not choices and _oxipng() is not None:      # it does all that _encode_png does
            repacked = _repack_png(data, opts.effort, opts.keep_metadata)
            if repacked and _same_pixels(im, repacked):
                return add(repacked, "png", "Lossless PNG")
        # WebP is always smaller unless a page has very few colours.
        if choices and opts.effort != "max" and im.convert("RGB").getcolors(16) is None:
            return
        encoded = _encode_png(im, extra)
        if choices and len(encoded) > min(len(c[0]) for c in choices) * (1.3 if opts.effort == "max" else 1.15):
            return
        for candidate in (encoded, _repack_png(data if unedited else encoded, opts.effort, opts.keep_metadata)):
            if candidate and _same_pixels(im, candidate):
                add(candidate, "png", "Lossless PNG")

    def add_lossless(for_formats):
        # A JPEG's own format first: it tells how small the others have to be.
        for fmt in sorted(for_formats, key=lambda f: (f == "png", f != "jpeg")):
            if fmt == "png":
                add_png()
            elif fmt == "jpeg":
                if source == "jpeg" and edited and not turned_only_by_pixels:
                    add(*_move_jpeg(data, im, orientation, opts, "icc_profile" in extra))
                elif source == "jpeg" and not edited:
                    repacked = _repack_jpeg(data, opts.keep_metadata or turned, "icc_profile" in extra)
                    if repacked and (_same_pixels(im, repacked) if im.mode in ("L", "RGB") and not turned
                                     else _same_file_pixels(data, repacked)):
                        add(repacked, fmt, "Lossless JPEG")
            elif fmt == "webp" and source == "webp" and lossy_source and not edited:
                continue                # its lossless copy is always bigger
            elif (fmt == "webp" and lossy_source and choices and opts.effort != "max" and not edited
                  and _far_bigger(im, min(len(c[0]) for c in choices))):
                continue
            elif fmt == "jxl" and source == "jpeg" and not edited and not turned:
                add(_jxl_from_jpeg(data, im, opts.effort), fmt, "Lossless JPEG XL")
            else:
                encoded = _encode_lossless(im, fmt, extra, opts.effort)
                if encoded and _same_pixels(im, encoded):
                    add(encoded, fmt, f"Lossless {_name_of(fmt)}")

    if opts.mode == "lossless":
        add_lossless(wanted)
        if opts.near_lossless and not lossy_source and im.mode in ("L", "RGB", "RGBA", "LA"):
            nearly = _nearly(im, opts.near_lossless)
            for fmt in (f for f in wanted if f in ("webp", "png", "jxl")):
                encoded = _encode_png(nearly, extra) if fmt == "png" else _encode_lossless(nearly, fmt, extra, opts.effort)
                if fmt == "png":
                    encoded = min(filter(None, (encoded, _repack_png(encoded, opts.effort, opts.keep_metadata))), key=len)
                if encoded and _same_pixels(nearly, encoded):
                    add(encoded, fmt, f"Almost lossless {_name_of(fmt)}")
        if not choices and (edited or wanted != [source]):
            raise CompressorError(f"{_name_of(wanted[0])} can't store this image without losing quality. "
                                  "Pick another format or a lossy mode.")
    else:
        bw = is_black_and_white(im)
        if im.mode == "RGB" and not opts.keep_rgb and "icc_profile" not in extra and _channels_equal(im):
            im = im.getchannel("R")
        elif opts.sharp_colour and "webp" in wanted:
            _sharpen_colour(im)
        lossless_formats = [f for f in wanted if f == "png" or f == source or bw]
        if opts.mode == "target":
            budget = opts.target_bytes
            if len(data) <= budget and not edited and opts.fmt in ("best", "keep", source):
                return replace_how(unchanged, "Already below the target")
            add_lossless(wanted)
            fitting = [c for c in choices if len(c[0]) <= budget]
            if fitting:
                choices = fitting
            else:
                choices = [_shrink_to(im, [f for f in wanted if f != "png"] or ["webp"], budget, extra, opts.effort)]
                edited = True           # smaller than asked for beats "no saving"
        else:
            if lossless is None:
                add_lossless(lossless_formats)
            else:
                add(*lossless)
            lossy = [f for f in wanted if f != "png" and (opts.fmt != "best" or f != "jpeg")]
            if opts.mode == "quality" and len(lossy) == 1:
                add(_encode_lossy(im, lossy[0], opts.quality, extra, opts.effort), lossy[0],
                    f"{_name_of(lossy[0])} quality {opts.quality}")
            elif lossy:
                look, shift = LOOKS[opts.look]
                if opts.mode == "quality":      # Best: as good as a JPEG of this quality
                    look = similarity(im, _decoded(_encode_lossy(im, "jpeg", opts.quality, {}, "fast")))
                found = _match_look(im, {f: VISUAL_FLOOR[f] + shift if opts.mode == "visual" else MIN_QUALITY
                                         for f in lossy}, look, extra, opts.effort)
                if found:
                    add(*found, f"{_name_of(found[1])}, looks the same" if opts.mode == "visual"
                        else f"{_name_of(found[1])}, like quality {opts.quality}")
                elif not choices:       # no lossy setting is good enough for this page
                    add_lossless(wanted)

    if not choices:
        return unchanged
    # Lossy has to save something real: within 5% the lossless one wins.
    encoded, fmt, how = min(choices, key=lambda c: len(c[0]) * (0.95 if c[2].startswith("Lossless") else 1))
    converting = opts.fmt not in ("best", "keep") and opts.fmt != source
    if not edited and not (opts.allow_bigger and converting):
        if len(encoded) >= len(data) or len(encoded) > len(data) * (100 - opts.min_saving) / 100:
            return unchanged
    keep_ext = ext if fmt == "jpeg" and ext in (".jpg", ".jpeg") else EXT_FOR[fmt]
    tried = tuple(sorted(((c[2], len(c[0])) for c in choices), key=lambda t: t[1]))
    return ImageResult(encoded, keep_ext, f"{how} ({note})" if note else how, True, tried)


def _tiff_entries(exif, at, order):
    """(position, tag, bytes the value takes, where the value is) of one EXIF list."""
    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
    if at + 2 > len(exif):
        return
    for i in range(int.from_bytes(exif[at:at + 2], order)):
        spot = at + 2 + 12 * i
        if spot + 12 > len(exif):
            return
        tag, kind = (int.from_bytes(exif[spot + n:spot + n + 2], order) for n in (0, 2))
        size = sizes.get(kind, 1) * int.from_bytes(exif[spot + 4:spot + 8], order)
        yield spot, tag, size, spot + 8 if size <= 4 else int.from_bytes(exif[spot + 8:spot + 12], order)


def _blank_places(exif, upright=False) -> bytes:
    """EXIF data of the same length without its GPS part, and with `upright` also saying
    that the picture needs no turning."""
    head = 6 if exif[:6] == b"Exif\0\0" else 0
    out = bytearray(exif[head:])
    order = {b"II": "little", b"MM": "big"}.get(bytes(out[:2]))
    if order is None:
        return b"" if not upright else exif
    first = int.from_bytes(out[4:8], order)
    for spot, tag, _size, value in list(_tiff_entries(out, first, order)):
        if tag == 0x8825 and not upright:
            places = int.from_bytes(out[value:value + 4], order)
            for inner, _tag, size, where in list(_tiff_entries(out, places, order)):
                if where + size <= len(out):
                    out[where:where + size] = bytes(size)
                out[inner:inner + 12] = bytes(12)
            out[places:places + 2] = b"\0\0"
        elif tag == 274 and upright:
            out[spot + 8:spot + 10] = (1).to_bytes(2, order)
    return bytes(exif[:head]) + bytes(out)


def _without_location(data) -> bytes:
    """A JPEG or PNG with the place it was taken blanked out."""
    def no_gps(xmp):
        return re.sub(rb'((?:exif:GPS|photoshop:(?:City|State|Country)|Iptc4xmpCore:Location)\w*(?:="|>))([^"<]*)',
                      lambda m: m[1] + b" " * len(m[2]), xmp)

    out, at = [], 0
    if data[:2] == b"\xff\xd8":
        out, at = [data[:2]], 2
        while data[at:at + 1] == b"\xff" and data[at + 1] != 0xDA:
            size = int.from_bytes(data[at + 2:at + 4], "big")
            if size < 2:
                return data
            head, body = data[at:at + 4], data[at + 4:at + 2 + size]
            if head[1] == 0xE1:
                body = _blank_places(body).ljust(len(body), b"\0") if body[:6] == b"Exif\0\0" else no_gps(body)
            if head[1] != 0xED:                         # this one holds press data, with the city
                out += [head, body]
            at += 2 + size
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        out, at = [data[:8]], 8
        while at + 12 <= len(data):
            size = int.from_bytes(data[at:at + 4], "big")
            kind, body = data[at + 4:at + 8], data[at + 8:at + 8 + size]
            changed = _blank_places(body).ljust(size, b"\0") if kind == b"eXIf" else no_gps(body) if kind == b"iTXt" else body
            if not (kind in (b"zTXt", b"tEXt") and body[:16] == b"Raw profile type"):
                out.append(data[at:at + 12 + size] if changed == body else
                           data[at:at + 8] + changed + zlib.crc32(kind + changed).to_bytes(4, "big"))
            at += 12 + size
    return b"".join(out) + data[at:]


def _move_jpeg(data, wanted, orientation, opts, has_profile):
    """The JPEG cropped and turned without decoding it: (bytes, format, description).
    The bytes are None when it can't be done."""
    steps = [*compressor_jpeg.TURN[opts.rotate % 360], *(["mirror"] if opts.mirror else []), *(["flip"] if opts.flip else [])]
    with _pil().open(io.BytesIO(data)) as im:
        size = im.size if orientation < 5 else im.size[::-1]
    job = json.dumps({"orientation": orientation, "crop": _crop_shares(opts.crop, *size), "steps": steps,
                      "metadata": opts.keep_metadata, "profile": has_profile}).encode()
    job = len(job).to_bytes(4, "big") + job + data
    try:
        try:
            made = _helpers.run(job, "jpeg", False)
        except (OSError, struct.error):
            made = _moved_jpeg(job)
        if not made:
            return None, "jpeg", ""
        lost, made = made[:2], made[2:]
        made = _repack_jpeg(made, True, True) or made
        found = _decoded(made).convert("RGB")
    except Exception:
        logger.info("a JPEG could not be changed without loss", exc_info=True)
        return None, "jpeg", ""
    # Up to a block more or less at each side, but the same picture.
    if any(abs(a - b) > 32 for a, b in zip(found.size, wanted.size)):
        return None, "jpeg", ""
    cut = ", ".join(f"{n} px of its {side} cut off" for n, side in zip(lost, ("width", "height")) if n)
    return made, "jpeg", "Lossless JPEG" + (f", {cut}" if cut else "")


def _moved_jpeg(job) -> bytes:
    """The work of _move_jpeg(), done in a helper process. Two bytes with the pixels that
    were cut off, then the JPEG. Raises when this JPEG can't be changed that way."""
    size = int.from_bytes(job[:4], "big")
    want, data = json.loads(job[4:4 + size]), job[4 + size:]

    def keep(marker, body):
        if marker == 0xE2 and body[:11] == b"ICC_PROFILE":
            return want["profile"] or want["metadata"]
        return want["metadata"] or marker == 0xEE       # Adobe's, which says how colour is stored

    if want["metadata"]:
        data = _upright_exif(data)
    made, across, down = compressor_jpeg.transform(data, want["orientation"], want["crop"], want["steps"], keep)
    if want["orientation"] > 4:
        across, down = down, across
    if want["steps"][:1] == ["transpose"]:
        across, down = down, across
    return bytes((across, down)) + made


def _upright_exif(data):
    at = 2
    while data[at:at + 1] == b"\xff" and data[at + 1] != 0xDA:
        size = int.from_bytes(data[at + 2:at + 4], "big")
        if data[at + 1] == 0xE1 and data[at + 4:at + 10] == b"Exif\0\0":
            return data[:at + 4] + _blank_places(data[at + 4:at + 2 + size], upright=True) + data[at + 2 + size:]
        if size < 2:
            break
        at += 2 + size
    return data


def _convert(im, opts, extra, note, lossy_source, deep) -> ImageResult:
    """The picture in one of the OTHER_FORMATS, or a JPEG XL made by ffmpeg. The new file is
    always written, as nobody picks these to save space."""
    Image = _pil()
    jxl = opts.fmt == "jxl"
    if jxl and not compressor_video.can_write_jxl():
        raise CompressorError("This computer can't write JXL files.")
    pil_name, ext, name = ("JXL", ".jxl", "JPEG XL") if jxl else OTHER_FORMATS[opts.fmt]
    if not jxl and pil_name not in Image.SAVE:
        raise CompressorError(f"This computer can't write {name} files.")
    if deep and opts.mode == "lossless":
        raise CompressorError(f"{name} would lose this image's 16-bit colours. Pick another mode.")
    notes = [note] if note else []
    half_clear = "A" in im.mode and sum(im.getchannel("A").histogram()[8:248]) > im.width * im.height * 0.05
    if "A" in im.mode and (opts.fmt in ("bmp", "ppm", "pcx", "eps", "pdf") or (opts.fmt == "gif" and half_clear)):
        if im.getchannel("A").getextrema()[0] < 255:
            notes.append("transparent parts made white")
        rgba = im.convert("RGBA")
        im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), rgba).convert("RGB")
    elif im.mode == "LA" or (im.mode == "L" and opts.fmt in ("qoi", "heic")):
        im = im.convert("RGBA" if im.mode == "LA" else "RGB")
    if opts.fmt in ("ico", "icns"):
        most = 256 if opts.fmt == "ico" else 1024
        if max(im.size) > most:
            im = im.copy()
            im.thumbnail((most, most), Image.Resampling.LANCZOS)
            notes.append(f"{im.width} x {im.height}")
        if im.width != im.height:                       # icons are square
            square = Image.new("RGBA", (max(im.size),) * 2, (0, 0, 0, 0))
            square.paste(im.convert("RGBA"), ((square.width - im.width) // 2, (square.height - im.height) // 2))
            im = square
    lossy = opts.fmt in ("jp2", "heic", "jxl") and (opts.mode in ("quality", "visual", "target")
                                                    or (opts.mode == "convert" and lossy_source))
    quality = 90 if opts.mode == "visual" else opts.quality

    def encode(picture, quality):
        kwargs = {k: v for k, v in extra.items() if opts.fmt in ("tiff", "heic") or (k == "icc_profile" and opts.fmt == "jp2")}
        if jxl:
            png = _save(picture, "PNG", compress_level=1, **extra)
            return compressor_video.write_jxl(png, round(max(0.1, (100 - quality) / 10), 2) if lossy else 0, _JXL_EFFORT[opts.effort])
        if opts.fmt == "jp2":
            kwargs |= {"irreversible": True, "quality_mode": "dB", "quality_layers": [25 + quality * 0.25]} if lossy else {"irreversible": False}
        elif opts.fmt == "heic":
            kwargs |= {"quality": quality} if lossy else {"quality": -1, "chroma": 444, "matrix_coefficients": 0}
        elif opts.fmt == "tiff":
            kwargs["compression"] = "tiff_lzw" if opts.effort == "fast" else "tiff_adobe_deflate"
        elif opts.fmt == "tga":
            kwargs["compression"] = "tga_rle"
        elif opts.fmt == "ico":
            kwargs["sizes"] = [(n, n) for n in (16, 24, 32, 48, 64, 128, 256) if n < picture.width] + [picture.size]
        elif opts.fmt == "pdf":
            kwargs |= {"resolution": 150, "quality": opts.quality if opts.mode != "lossless" else 95}
        return _save(picture, pil_name, **kwargs)

    budget = opts.target_bytes if opts.mode == "target" else 0
    picture = im
    for _ in range(14):
        try:
            encoded = encode(picture, quality)
        except compressor_video.VideoError as e:
            raise CompressorError(str(e)) from e
        except Exception as e:
            raise CompressorError(f"This image can't be saved as {name}: {str(e)[:90]}") from e
        if not budget or len(encoded) <= budget:
            break
        if lossy and quality > 45:
            quality -= 12
        else:
            factor = max(0.3, min(0.9, (budget / len(encoded)) ** 0.5))
            picture = picture.resize((max(1, int(picture.width * factor)), max(1, int(picture.height * factor))), Image.Resampling.LANCZOS)
    else:
        raise CompressorError("The target size is too small for this image.")
    if picture is not im:
        notes.append(f"{picture.width} x {picture.height}")
    if opts.fmt in ("pdf", "eps"):
        how = name
    else:
        try:
            with _open(encoded, ext) as again:
                again.load()
                same = again.size == picture.size and _plain(again).convert("RGBA").tobytes() == picture.convert("RGBA").tobytes()
                if again.size != picture.size and opts.fmt != "icns":
                    raise CompressorError(f"The {name} file came out wrong, so it was thrown away.")
        except CompressorError:
            raise
        except Exception as e:
            raise CompressorError(f"The {name} file came out wrong, so it was thrown away.") from e
        how = f"{name}, same pixels" if same else f"{name}, 256 colours" if opts.fmt == "gif" else \
            f"{name} quality {quality}" if lossy else name
    return ImageResult(encoded, ext, ", ".join([how, *notes]), True)


def replace_how(result, how):
    return ImageResult(result.data, result.ext, how, result.changed)


def _jxl_from_jpeg(data, im, effort):
    """JPEG XL can hold a JPEG as it is, about a fifth smaller."""
    try:
        from pillow_jxl import Encoder
        encoder = Encoder(mode=im.mode, lossless=True, quality=100, decoding_speed=0, effort=_JXL_EFFORT[effort],
                          use_container=True, use_original_profile=True, num_threads=1)
        encoded = bytes(encoder(data, im.width, im.height, jpeg_encode=True))
        return encoded if _same_pixels(im, encoded) else None
    except Exception:
        logger.debug("JPEG to JPEG XL failed", exc_info=True)
        return None


def _shrink_to(im, formats, budget, extra, effort):
    """Makes the picture fit the budget: lower quality first, then fewer pixels."""
    Image = _pil()
    picture = im
    for _ in range(16):
        ranked, smallest = [], None
        for trial in _trials(picture, formats, extra):
            area = picture.width * picture.height / (trial.sample.width * trial.sample.height)
            least = trial.size(MIN_QUALITY) * area
            smallest = least if smallest is None else min(smallest, least)
            quality = trial.highest_that_fits(budget / area)
            if quality is not None or least <= budget * 1.3:
                ranked.append((trial.score(quality or MIN_QUALITY), trial.fmt, trial))
        for _score, fmt, trial in sorted(ranked, key=lambda r: -r[0]):
            if encoded := _fit_size(picture, trial, budget, extra, effort):
                size = "" if picture.size == im.size else f", {picture.width}x{picture.height}"
                return encoded, fmt, f"{_name_of(fmt)} to fit{size}"
        if min(picture.size) < 16:
            break
        # Far too big: go straight to about the right number of pixels.
        factor = min(0.85, max(0.2, (budget / smallest) ** 0.5)) if smallest else 0.8
        picture = im.resize((max(1, int(picture.width * factor)), max(1, int(picture.height * factor))),
                            Image.Resampling.LANCZOS)
    raise CompressorError("The target size is too small for this image.")


def _convert_animation(im, opts, alone):
    if im.format == opts.fmt.upper() and not opts.edits:
        return alone
    if im.width * im.height * im.n_frames > 400_000_000:
        return alone
    frames, times, note = [], [], ""
    each = replace(opts, trim=False, smart_resize="", bw_shades=0)
    for i in range(im.n_frames):
        im.seek(i)
        im.load()
        frame, note = _edit(im.convert("RGBA"), each)
        frames.append(frame)
        times.append(int(im.info.get("duration", 0) or 0))
    loop = im.info.get("loop", 0)
    kwargs = {"disposal": 2} if opts.fmt == "gif" else {"disposal": 1, "blend": 0}
    encoded = _save(frames[0], opts.fmt.upper(), save_all=True, append_images=frames[1:], duration=times, loop=loop, **kwargs)
    how = "Animated GIF, 256 colours" if opts.fmt == "gif" else "Animated PNG, same pixels"
    return ImageResult(encoded, "." + opts.fmt, f"{how} ({note})" if note else how, True)


def _process_animation(im, data, ext, opts) -> ImageResult:
    """Animated GIF, PNG and WebP become animated WebP, or AVIF, GIF or PNG when that is
    asked for. Every frame and its timing is kept, or the file is left alone."""
    Image = _pil()
    alone = ImageResult(data, ext, "Animation left as it is", False)
    if opts.mode == "convert":
        lossy = opts.fmt == "avif" or (im.format == "WEBP" and b"VP8 " in data and opts.fmt == "webp")
        opts = replace(opts, mode="quality" if lossy else "lossless", allow_bigger=True)
    if opts.fmt in ("gif", "png"):
        return _convert_animation(im, opts, alone)
    if opts.fmt not in ("best", "webp", "avif") and not (opts.fmt == "keep" and im.format == "WEBP"):
        return alone
    avif = opts.fmt == "avif"
    if avif and ("avif" not in output_formats() or opts.mode == "lossless"):
        return replace_how(alone, "Left alone: animated AVIF needs a lossy mode")
    if im.width * im.height * im.n_frames > 400_000_000 or max(im.size) > WEBP_MAX_SIDE:
        return alone

    def read(source):
        frames, times = [], []
        for i in range(source.n_frames):
            source.seek(i)
            source.load()
            frames.append(source.convert("RGBA"))
            times.append(int(source.info.get("duration", 0) or 0))
        return frames, times

    frames, times = read(im)
    # What depends on the picture itself could come out different for every frame.
    each = replace(opts, trim=False, smart_resize="", bw_shades=0)
    edited = [_edit(frame, each) for frame in frames]
    frames, note = [frame for frame, _note in edited], edited[0][1]
    loop = im.info.get("loop", 0 if im.format != "GIF" else 1)

    def encode(**kwargs):
        speed = {"speed": _AVIF_SPEED[opts.effort]} if avif else {"method": _WEBP_METHOD[opts.effort], "loop": loop}
        encoded = _save(frames[0], "AVIF" if avif else "WEBP", save_all=True, append_images=frames[1:], duration=times,
                        **speed, **kwargs)
        with Image.open(io.BytesIO(encoded)) as made:
            made_frames, made_times = read(made)
        # Pillow joins equal neighbours, so compare what is on screen when.
        return encoded, _timeline(made_frames, made_times), sum(made_times)

    def _timeline(all_frames, all_times):
        shown = []
        for frame, ms in zip(all_frames, all_times):
            pixels = frame.tobytes()
            if shown and shown[-1][0] == pixels:
                shown[-1][1] += ms
            else:
                shown.append([pixels, ms])
        return shown

    budget = opts.target_bytes if opts.mode == "target" else 0
    if budget and len(data) <= budget and not note:
        return replace_how(alone, "Already below the target")
    encoded, exact = b"", False
    if not avif:
        encoded, shown, _total = encode(lossless=True, quality=80, exact=True)
        exact = shown == _timeline(frames, times)
    how = "Lossless animated WebP"
    if opts.mode == "lossless" and not exact:
        return alone
    if (budget and len(encoded) > budget) or (opts.mode in ("quality", "visual")):
        tries = (90, 75, 60, 45, 30) if budget else (opts.quality if opts.mode == "quality" else 92,)
        for quality in tries:
            lossy, _shown, total = encode(quality=quality)
            if total != sum(times):
                return alone
            if not exact or len(lossy) < len(encoded):
                encoded, how, exact = lossy, f"Animated {'AVIF' if avif else 'WebP'} quality {quality}", True
            if budget and len(encoded) <= budget:
                break
        if budget and len(encoded) > budget:
            raise CompressorError("The target size is too small for this animation.")
    if note:
        how = f"{how} ({note})"
    elif len(encoded) >= len(data) and not (opts.allow_bigger and opts.fmt in ("webp", "avif") and im.format != opts.fmt.upper()):
        return alone
    return ImageResult(encoded, ".avif" if avif else ".webp", how, True)


# ------------------------------------------------------------------ archives

class _RawNameZipInfo(zipfile.ZipInfo):
    """Writes an old-style (not UTF-8) file name back byte for byte. Rewriting it as
    UTF-8 would garble Japanese names on the server and could reorder the pages."""

    def _encodeFilenameFlags(self):
        return self.filename.encode("cp437"), self.flag_bits & ~0x800


def _entry_like(info, name):
    raw = not info.flag_bits & 0x800 and not name.isascii()
    entry = (_RawNameZipInfo if raw else zipfile.ZipInfo)(name, info.date_time)
    entry.external_attr = info.external_attr
    return entry


def _is_image(name) -> bool:
    return os.path.splitext(name)[1].lower() in IMAGE_EXTS


def _page_name(name, ext, stems):
    """name with its new extension, or None if that could clash with another page."""
    stem = os.path.splitext(name)[0]
    return stem + ext if stems[stem.lower()] == 1 else None


def _halves(data, opts):
    """The options for both halves of a double page, in reading order. None for a single page."""
    with _pil().open(io.BytesIO(data)) as im:
        if getattr(im, "n_frames", 1) > 1:
            return None
        width, height = im.size if im.getexif().get(274, 1) < 5 else im.size[::-1]
    left, top, right, bottom = _crop_shares(opts.crop, width, height)
    if (right - left) * width < 1.2 * (bottom - top) * height:
        return None
    # On a line where a JPEG can be cut without loss, so neither half gets a strip of the other.
    middle = max(1, round((left + right) / 2 * width / 16)) * 16 / width
    halves = [replace(opts, crop=(left, top, middle, bottom)), replace(opts, crop=(middle, top, right, bottom))]
    return halves[::-1] if opts.split == "rtl" else halves


def _count_stems(names):
    stems = {}
    for name in names:
        stem = os.path.splitext(name)[0].lower()
        stems[stem] = stems.get(stem, 0) + 1
    return stems


def _rewrite_zip(source: Path, target: Path, page_fn, progress=None, stop=None, pairs=(), join_fn=None):
    """Copies a zip, passing every image through page_fn(data, name) ->
    (data, ext, changed), or a list of (data, ext) when it was cut into parts.
    Both images of each of the `pairs` become one: join_fn((data, name), (data, name))
    -> (data, ext), in the place of the first. Everything else is copied as it is.
    Returns (pages, pages changed)."""
    with zipfile.ZipFile(source) as zin:
        infos = zin.infolist()
        if any(i.flag_bits & 0x1 for i in infos):
            raise CompressorError("The archive has a password.")
        if len({i.filename for i in infos}) != len(infos):
            raise CompressorError("The archive has two files with the same name.")
        stems = _count_stems(i.filename for i in infos if not i.is_dir())
        partner = {first: second for first, second in pairs}
        seconds = set(partner.values())
        if len(seconds) != len(pairs) or seconds & set(partner) or not (seconds | set(partner)) <= {i.filename for i in infos}:
            raise CompressorError("The pages to stitch are not the ones in this chapter any more.")
        total = sum(1 for i in infos if _is_image(i.filename))
        done = changed = 0

        def load():
            for info in infos:
                if info.filename in partner:
                    yield info, (zin.read(info), zin.read(partner[info.filename]))
                elif info.filename not in seconds:
                    yield info, b"" if info.is_dir() else zin.read(info)

        def work(item):
            info, data = item
            if info.filename in partner:
                data, ext = join_fn((data[0], info.filename), (data[1], partner[info.filename]))
                name = _page_name(info.filename, ext, stems) or f"{os.path.splitext(info.filename)[0]}_stitched{ext}"
                return info, [(name, data)], True
            as_it_is = info, [(info.filename, data)], False
            if info.is_dir() or not _is_image(info.filename):
                return as_it_is
            made = page_fn(data, info.filename)
            if isinstance(made, list):
                stem = os.path.splitext(info.filename)[0]
                names = [f"{stem}_{n}{ext}" for n, (_data, ext) in enumerate(made, 1)]
                if any(os.path.splitext(name)[0].lower() in stems for name in names):
                    return as_it_is
                return info, [(name, part) for name, (part, _ext) in zip(names, made)], True
            new_data, ext, was_changed = made
            name = _page_name(info.filename, ext, stems) if was_changed else info.filename
            return (info, [(name, new_data)], was_changed) if name is not None else as_it_is

        with zipfile.ZipFile(target, "w") as zout:
            for info, parts, was_changed in _map_in_order(work, load(), stop):
                for name, data in parts:
                    # Images don't deflate; doing it anyway only costs time.
                    method = zipfile.ZIP_STORED if _is_image(name) and not name.lower().endswith(".bmp") \
                        else zipfile.ZIP_DEFLATED
                    zout.writestr(_entry_like(info, name), data, compress_type=method)
                if _is_image(info.filename):
                    done += 2 if info.filename in partner else 1
                    changed += was_changed
                    if progress is not None:
                        progress(done, total)
    return total, changed


# ------------------------------------------------------------------ MangaDot's compression

def _in_srgb(im, icc):
    """(picture, profile it still needs). Metadata is stripped, so the colours have to be
    right without the profile."""
    if not _has_other_profile(icc):
        return im, None
    try:
        from PIL import ImageCms
        if "A" in im.mode:
            raise ValueError("a profile with transparency")
        made = ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(icc)), ImageCms.createProfile("sRGB"), outputMode="RGB")
        return made.convert("L") if im.mode == "L" else made, None
    except Exception:
        return im, icc


def mangadot_page(data: bytes, name: str):
    """One page through MangaDot's own settings. Returns (data, ext, changed); the
    original comes back when WebP is not smaller or can't hold the page.

    MangaDot's server skips WebP and AVIF pages. Here they are only compressed
    losslessly, so a page never loses quality a second time."""
    ext = os.path.splitext(name)[1].lower()
    keep = (data, ext, False)
    try:
        Image = _pil()
        from PIL import ImageOps
        with Image.open(io.BytesIO(data)) as opened:
            if getattr(opened, "n_frames", 1) > 1 or max(opened.size) > WEBP_MAX_SIDE:
                return keep
            if opened.format in ("WEBP", "AVIF"):
                result = process_image(data, name, Options(fmt="webp"))
                return (result.data, result.ext, True) if result.changed else keep
            opened.load()
            if opened.mode in ("CMYK", "LAB") or opened.mode[:1] in ("I", "F"):
                return keep
            icc = opened.info.get("icc_profile")
            im = _plain(ImageOps.exif_transpose(opened))
        bw = is_black_and_white(im)
        im, icc = _in_srgb(im, icc)
        extra = {"icc_profile": icc} if icc else {}
        encoded = _save(im, "WEBP", lossless=bw, quality=MANGADOT_QUALITY, method=MANGADOT_EFFORT, **extra)
        if len(encoded) >= len(data):
            return keep
        with Image.open(io.BytesIO(encoded)) as made:
            if made.size != im.size:
                return keep
        return encoded, ".webp", True
    except Exception:
        logger.debug("MangaDot compression left %r as it is", name, exc_info=True)
        return keep


def _stitched(first, second, right_to_left, compress):
    """Two pages, each (data, name), as one WebP. With MangaDot's settings if `compress` is on
    and no page is WebP or AVIF already, without any loss otherwise."""
    from PIL import ImageOps
    pictures, lossless = [], not compress
    for data, name in (first, second):
        with _open(data, os.path.splitext(name)[1]) as opened:
            if getattr(opened, "n_frames", 1) > 1:
                raise CompressorError(f"{name} is animated.")
            lossless = lossless or opened.format in ("WEBP", "AVIF")
            opened.load()
            pictures.append(_in_srgb(_plain(ImageOps.exif_transpose(opened)), opened.info.get("icc_profile"))[0])
    im = compressor_stitch.join(*pictures, right_to_left)
    if max(im.size) > WEBP_MAX_SIDE:
        return _save(im, "PNG", optimize=True), ".png"
    if lossless:
        return _encode_lossless(im, "webp", {}, "fast"), ".webp"
    return _save(im, "WEBP", lossless=is_black_and_white(im), quality=MANGADOT_QUALITY, method=MANGADOT_EFFORT), ".webp"


_COPY_AGE_LIMIT = 7 * 24 * 3600
_LOCATION_TAG = re.compile(r"#sent=([0-9a-f]{32})\.(\d+)$")
_SOURCE_TAG = re.compile(r"#src=(\d+)-(\d+)")


def _archive_kind(path) -> str:
    """"zip", "packed" (rar or 7z, which need 7-Zip) or "" - by content, not by name."""
    with open(path, "rb") as f:
        head = f.read(6)
    if head[:4] == b"PK\x03\x04":
        return "zip"
    return "packed" if head == b"7z\xbc\xaf\x27\x1c" or head == b"Rar!\x1a\x07" else ""


def _copy_name(source) -> str:
    """Copies are always zips, so a cbr or cb7 is sent under a cbz name."""
    source = Path(source)
    return source.name if source.suffix.lower() in (".cbz", ".zip") else source.stem + ".cbz"


def make_upload_copy(source, folder, progress=None, stop=None, stitch=None, compress=True) -> Path | None:
    """A cbz copy of the comic with MangaDot's compression, in its own folder under
    `folder`. None means: upload the original (no saving, a rar or 7z without
    7-Zip, or any problem). Raises Stopped when stop() turns true.

    stitch: {"pairs": [[first page, second page]], "rtl": right to left} makes one page of
    each pair. There is always a copy then, or a CompressorError."""
    source, folder = Path(source), Path(folder)
    pairs = (stitch or {}).get("pairs") or ()
    if not available():
        if pairs:
            raise CompressorError("Pillow is not installed.")
        return None
    home = folder / uuid.uuid4().hex
    try:
        kind = _archive_kind(source)
        if not kind or (kind == "packed" and _find_7z() is None):
            if pairs:
                raise CompressorError("7-Zip is needed for this archive." if kind else "This is not a comic archive.")
            return None
        home.mkdir(parents=True)
        copy, zipped, work = home / _copy_name(source), source, home / "unpacked"
        if kind == "packed":
            work.mkdir()
            zipped = _to_zip(source, work, stop)
        _pages, changed = _rewrite_zip(
            zipped, copy, mangadot_page if compress else lambda data, name: (data, os.path.splitext(name)[1], False), progress, stop,
            pairs, lambda first, second: _stitched(first, second, stitch.get("rtl", True), compress))
        _remove_folder(work)
        if pairs or changed and copy.stat().st_size < source.stat().st_size:
            return copy
    except Stopped:
        _remove_folder(home)
        raise
    except Exception as e:
        if pairs:
            _remove_folder(home)
            raise e if isinstance(e, CompressorError) else CompressorError(str(e) or type(e).__name__) from e
        logger.info("uploading %s without compression: %s", source.name, e)
    _remove_folder(home)
    return None


def stitch_choice(choice, path):
    """What a batch's stitching choice means for one file: (MangaDot looks for the double pages
    itself, the picked pages for make_upload_copy or None).

    choice is False, True (MangaDot looks for them) or, when the pages were picked, a dictionary
    from the file's norm_filepath to its picks, or to True. A file that isn't in it stays as it is."""
    if isinstance(choice, dict):
        choice = choice.get(path, False)
    return (False, choice) if isinstance(choice, dict) else (bool(choice), None)


def _remove_folder(path):
    shutil.rmtree(path, ignore_errors=True)


def discard_upload_copy(copy):
    if copy is not None:
        _remove_folder(Path(copy).parent)


def remove_old_copies(folder):
    """Copies of uploads that were never finished. A paused upload keeps its copy
    for a week; after that the file starts again from 0%."""
    with contextlib.suppress(OSError):
        for home in Path(folder).iterdir():
            if re.fullmatch(r"[0-9a-f]{32}", home.name) and time.time() - home.stat().st_mtime > _COPY_AGE_LIMIT:
                _remove_folder(home)


def source_stamp(path):
    """(size, time of the last change) of a file, or None. Another stamp means other content."""
    try:
        found = os.stat(path)
    except OSError:
        return None
    return found.st_size, found.st_mtime_ns


def tag_location(location, copy, stamp=None):
    """Marks an upload address with the compressed copy it belongs to and with the stamp of
    the original, so a resume continues with the same bytes. The mark is a URL fragment:
    every place that saves the address keeps it, and it is never sent to the server."""
    if not location:
        return location
    location = location.split("#")[0]
    if stamp:
        location += f"#src={stamp[0]}-{stamp[1]}"
    if copy is not None:
        copy = Path(copy)
        location += f"#sent={copy.parent.name}.{copy.stat().st_size}"
    return location


def copy_for_location(location, source, folder):
    """(usable, copy) for a saved upload address. (True, None) means the original
    file was being sent. (False, None) means the copy is gone or damaged, or the
    original was changed, so the upload has to start over."""
    tag = _LOCATION_TAG.search(location or "")
    copy = Path(folder) / tag.group(1) / _copy_name(source) if tag else None
    stamp = _SOURCE_TAG.search(location or "")
    if stamp and source_stamp(source) not in (None, (int(stamp.group(1)), int(stamp.group(2)))):
        discard_upload_copy(copy)
        return False, None
    if copy is None:
        return True, None
    try:
        if copy.stat().st_size == int(tag.group(2)):
            return True, copy
    except OSError:
        pass
    return False, None


_PICTURE_STARTS = (b"\xff\xd8", b"\x89PNG", b"GIF8", b"BM", b"II*\0", b"MM\0*", b"\xff\x0a", b"\0\0\0\x0c")


def broken_pages(path) -> tuple[list[str], int]:
    """(the pages of a zip that are no pictures at all, number of pages). MangaDot leaves such
    pages out without a word, and a chapter with nothing else never shows up."""
    broken, pages = [], 0
    try:
        with zipfile.ZipFile(path) as comic:
            for info in comic.infolist():
                if info.is_dir() or not _is_image(info.filename):
                    continue
                pages += 1
                with comic.open(info) as page:
                    head = page.read(16)
                if head.startswith(_PICTURE_STARTS) or head[:4] == b"RIFF" or head[4:8] == b"ftyp":
                    continue
                try:                            # something rarer that Pillow knows
                    with _pil().open(io.BytesIO(comic.read(info))):
                        pass
                except Exception:
                    broken.append(info.filename)
    except Exception as e:                      # not a zip, or one with a password
        logger.debug("the pages of %s could not be looked at: %s", path, e)
        return [], 0
    return broken, pages


def upload_with_copy(file_info, folder, send, *, enabled, resume_hint=None, on_offset=None,
                     progress=None, stop=None, cancelled=None, stitch=None) -> dict:
    """Uploads one file through MangaDot's compression. Used by the GUI and the CLI.

    send(file_info, resume_hint, on_offset) does the upload and returns its result.
    When there is a compressed copy, the file_info it gets has "send_path" (the
    file to read) and the copy's "size". The copy is deleted as soon as no resume
    can need it. An upload that already started always goes on with the bytes it
    started with, whatever `enabled` says. With `stitch` (see make_upload_copy) there is
    a copy even if `enabled` is off."""
    copy, started = None, False
    stamp = source_stamp(file_info["filepath"])
    location = (resume_hint or {}).get("upload_location")
    if location:
        usable, copy = copy_for_location(location, file_info["filepath"], folder)
        if copy is None and stamp and stamp[0] != file_info["size"]:
            usable = False                      # saved before addresses were stamped, and changed since
        if usable:
            started = True
            resume_hint = {**resume_hint, "upload_location": location.split("#")[0]}
        else:
            logger.info("%s: it was changed or its compressed copy is gone, starting the upload over", file_info["filename"])
            resume_hint = None
    if not resume_hint:
        broken, pages = broken_pages(file_info["filepath"])
        if broken:
            names = ", ".join(os.path.basename(name) for name in broken[:3]) + (", ..." if len(broken) > 3 else "")
            return {"key": file_info["filename"], "success": False,
                    "error": "None of its pages is a picture" if len(broken) == pages
                    else f"{len(broken)} of {pages} pages can't be read: {names}"}
    if (enabled or stitch) and not resume_hint:
        try:
            copy = make_upload_copy(file_info["filepath"], folder, progress, stop, stitch, enabled)
        except Stopped:                         # send() reports the pause or cancel itself
            pass
        except CompressorError as e:            # never upload it without the pages that were picked
            return {"key": file_info["filename"], "success": False, "error": f"The pages could not be stitched: {e}"}
    info = file_info
    if copy is not None:
        info = {**file_info, "send_path": str(copy), "size": copy.stat().st_size}
    elif stamp:                                 # as it is now, which can be different from when it was listed
        info = {**file_info, "size": stamp[0], "stamp": stamp}

    def offset_changed(_info, new_location, offset):
        nonlocal started
        started = started or bool(new_location)
        if on_offset is not None:
            on_offset(file_info, tag_location(new_location, copy, stamp), offset)

    finished = False
    try:
        result = send(info, resume_hint, offset_changed)
        finished = bool(result.get("success") or result.get("fully_uploaded"))
        if result.get("upload_location"):
            result["upload_location"] = tag_location(result["upload_location"], copy, stamp)
        result["sent_size"] = info.get("size")
        return result
    finally:
        if finished or not started or (cancelled is not None and cancelled()):
            discard_upload_copy(copy)


# ------------------------------------------------------------------ files and folders

seven_zip_path = ""                 # a file or folder set by the user


def _find_7z():
    if seven_zip_path:
        for place in (Path(seven_zip_path), Path(seven_zip_path) / "7z.exe"):
            if place.is_file():
                return str(place)
    for exe in ("7z", "7za", "7zz"):
        if found := shutil.which(exe):
            return found
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base and (path := Path(base) / "7-Zip" / "7z.exe").is_file():
            return str(path)
    return None


def has_7zip() -> bool:
    return _find_7z() is not None


def _to_zip(source: Path, work: Path, stop=None) -> Path:
    """A 7z or RAR comic repacked as a plain zip in the work folder."""
    exe = _find_7z()
    if exe is None:
        raise CompressorError("7-Zip is needed for this archive. Install it from 7-zip.org.")
    out = work / "unpacked"
    out.mkdir()
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    unpacking = subprocess.Popen([exe, "x", "-y", "-p", f"-o{out}", "--", str(source)], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
    try:
        while True:
            try:
                code = unpacking.wait(0.2)
                break
            except subprocess.TimeoutExpired:
                if stop is not None and stop():
                    raise Stopped from None
    finally:
        if unpacking.poll() is None:
            unpacking.kill()
            unpacking.wait()
    if code != 0:
        raise CompressorError("7-Zip could not open this archive.")
    return _pack(out, sorted(out.rglob("*")), work / "repacked.zip", stop)


def _pack(folder: Path, files, target: Path, stop=None) -> Path:
    with zipfile.ZipFile(target, "w", strict_timestamps=False) as z:
        for path in files:
            if stop is not None and stop():
                raise Stopped
            if path.is_file() and not path.is_symlink():
                z.write(path, path.relative_to(folder).as_posix())
    return target


def _name_order(name):
    """Sorts names with 2 before 10."""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", name.lower())]


def _folder_pages(folder) -> list[Path]:
    """The images directly in a folder, with 2 before 10."""
    return sorted((p for p in Path(folder).iterdir() if p.is_file() and _is_image(p.name)), key=lambda p: _name_order(p.name))


def _free_name(folder: Path, stem: str, ext: str) -> Path:
    path = folder / f"{stem}{ext}"
    n = 2
    while path.exists():
        path = folder / f"{stem} ({n}){ext}"
        n += 1
    return path


def _next_quality(low, high, sizes, budget):
    """Where to look next, between low and high. `sizes` holds what was tried so far;
    between two qualities the size grows about evenly on a logarithmic scale."""
    small = max((q for q, size in sizes.items() if size <= budget), default=None)
    big = min((q for q, size in sizes.items() if size > budget), default=None)
    if small is None or big is None:
        return max(low, min(high, 80 if not sizes else 45 if small is None else 93))
    share = math.log(budget * 0.99 / sizes[small]) / math.log(sizes[big] / sizes[small])
    return max(low, min(high, small + int((big - small) * share)))


def _fit_comic(zipped, made: Path, opts, page_with, progress, stop):
    """Finds the best quality at which the whole comic fits its target, the same for every
    page, and leaves that comic in `made`. Returns (pages, changed, quality) or None."""
    fmt = opts.fmt
    if fmt == "best":
        fmt = "avif" if "avif" in output_formats() else "webp"
    trial, found, sizes = made.with_name("trial.zip"), None, {}
    low, high = MIN_QUALITY, MAX_QUALITY
    while low <= high:
        quality = _next_quality(low, high, sizes, opts.target_bytes)
        page_opts = replace(opts, mode="quality", fmt=fmt, quality=quality, target_bytes=0)
        pages, changed = _rewrite_zip(zipped, trial, page_with(lambda _n, page_opts=page_opts: page_opts), progress, stop)
        size = sizes[quality] = trial.stat().st_size
        if size > opts.target_bytes:
            high = quality - 1
            continue
        os.replace(trial, made)
        found = pages, changed, quality
        if size > opts.target_bytes * 0.97:
            break
        low = quality + 1
    trial.unlink(missing_ok=True)
    return found


def _process_archive(source: Path, made: Path, opts, progress, stop, work):
    """Writes the compressed comic to `made`. Returns (pages, changed, note, failed)."""
    if opts.fmt in OTHER_FORMATS and OTHER_FORMATS[opts.fmt][1] not in IMAGE_EXTS:
        raise CompressorError(f"Comic readers can't show {OTHER_FORMATS[opts.fmt][2]} pages. Pick another format.")
    if source.is_dir():
        notes = [p for p in source.iterdir() if p.name.lower() == "comicinfo.xml"]
        zipped = _pack(source, _folder_pages(source) + notes, work / "folder.zip", stop)
    else:
        with open(source, "rb") as f:
            is_zip = f.read(2) == b"PK"
        zipped = source if is_zip else _to_zip(source, work, stop)
    failed = []
    known, kept = {}, work / "lossless"         # what the lossless mode made of each page

    def lossless_page(data, name):
        try:
            result = process_image(data, name, lossless)
        except CompressorError as e:
            failed.append(f"{name}: {e}")
            return data, os.path.splitext(name)[1].lower(), False
        if result.changed and not opts.edits and result.ext in (".jpeg", *EXT_FOR.values()):
            spot = kept / uuid.uuid4().hex
            spot.write_bytes(result.data)
            known[name] = spot, next(f for f, ext in EXT_FOR.items() if ext == {".jpeg": ".jpg"}.get(result.ext, result.ext)), result.how
        return result.data, result.ext, result.changed

    def with_options(page_opts):
        def page(data, name):
            try:
                page_options = page_opts(len(data))
                halves = _halves(data, page_options) if opts.split else None
                if halves:
                    made = [process_image(data, name, replace(half, target_bytes=half.target_bytes // 2)) for half in halves]
                    return [(half.data, half.ext) for half in made]
                spot, *what = known.get(name, (None,))
                result = process_image(data, name, page_options, (spot.read_bytes(), *what) if spot else None)
                return result.data, result.ext, result.changed
            except CompressorError as e:
                failed.append(f"{name}: {e}")
                return data, os.path.splitext(name)[1].lower(), False
        return page

    if opts.mode == "target":
        lossless = replace(opts, mode="lossless", target_bytes=0)
        kept.mkdir()
        pages, changed = _rewrite_zip(
            zipped, made, with_options(lambda _n: lossless) if opts.split else lossless_page, progress, stop)
        if made.stat().st_size <= opts.target_bytes:
            return pages, changed, "Lossless, fits the target", failed
        failed.clear()
        fitted = _fit_comic(zipped, made, opts, with_options, progress, stop)
        if fitted:
            pages, changed, quality = fitted
            return pages, changed, f"Quality {quality} to fit", list(dict.fromkeys(failed))
        # Lower quality alone is not enough: every page gets its share and may shrink.
        with zipfile.ZipFile(zipped) as z:
            images = [i.file_size for i in z.infolist() if _is_image(i.filename)]
            other = sum(i.compress_size for i in z.infolist() if not _is_image(i.filename))
            names = sum(2 * len(i.filename.encode()) + 120 for i in z.infolist()) + 22
        room = opts.target_bytes - other - names
        if room <= 0 or not images:
            raise CompressorError("The target size is too small for this comic.")
        share = room / sum(images)
        failed.clear()
        pages, changed = _rewrite_zip(
            zipped, made, with_options(lambda n: replace(opts, target_bytes=max(1, int(n * share)))), progress, stop)
        if made.stat().st_size > opts.target_bytes:
            raise CompressorError("The target size is too small for this comic.")
        return pages, changed, "Fits the target", failed
    pages, changed = _rewrite_zip(zipped, made, with_options(lambda _n: opts), progress, stop)
    return pages, changed, "", failed


def recycle(path: Path):
    """Moves a file to the Recycle Bin (Windows) or the Trash. Raises OSError when it can't."""
    path = Path(os.path.abspath(path))
    if os.name != "nt":
        command = (["osascript", "-e", "on run a", "-e", 'tell application "Finder" to delete (POSIX file (item 1 of a))',
                    "-e", "end run", str(path)] if sys.platform == "darwin" else ["gio", "trash", "--", str(path)])
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False)
        if done.returncode or path.exists():
            raise OSError("The original could not be moved to the Trash.")
        return
    from ctypes import wintypes

    class Operation(ctypes.Structure):
        _fields_ = [("window", wintypes.HWND), ("action", wintypes.UINT), ("source", wintypes.LPCWSTR),
                    ("target", wintypes.LPCWSTR), ("flags", ctypes.c_ushort), ("aborted", wintypes.BOOL),
                    ("names", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]

    # Delete, with "allow undo", and without windows. Windows still asks when the file
    # would be gone for good (0x4000), as on a network drive or with the bin turned off.
    names = ctypes.create_unicode_buffer(str(path) + "\0")       # the list ends with two zeros
    operation = Operation(None, 3, ctypes.cast(names, wintypes.LPCWSTR), None, 0x40 | 0x10 | 0x4 | 0x400 | 0x4000, False, None, None)
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if code or operation.aborted or path.exists():
        raise PermissionError(f"The original could not be moved to the Recycle Bin ({code}).")


def _put(made: Path, source: Path, out_dir, ext, replace_original) -> Path:
    """Moves a finished file to where it belongs and returns its new path. An original
    only goes to the Recycle Bin once its replacement is complete and beside it."""
    folder = source.parent if replace_original else out_dir
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / f".{uuid.uuid4().hex}.part"
    only_copy = False
    try:
        shutil.move(made, partial)
        if replace_original and source.suffix.lower() == ext:
            recycle(source)
            only_copy = True
            for wait in (0.1, 0.4, 1, 0):       # a virus scanner can hold a new file for a moment
                try:
                    os.replace(partial, source)
                    return source
                except OSError:
                    time.sleep(wait)
            raise CompressorError(f"The original is in the Recycle Bin, and its replacement is still called {partial.name}")
        target = _free_name(folder, source.name if source.is_dir() else source.stem, ext)
        os.replace(partial, target)
    finally:
        if not only_copy:
            partial.unlink(missing_ok=True)
    if replace_original:
        try:
            recycle(source)
        except OSError:
            target.unlink(missing_ok=True)      # still in use: keep the original only
            raise
    return target


def _gif_needs_ffmpeg(opts) -> bool:
    """Pillow makes a WebP or AVIF from a GIF. ffmpeg is for the rest."""
    video = opts.video
    if video.into or video.start or video.end or video.fps:
        return True
    if opts.mode == "convert":
        return False
    return opts.fmt == "keep" and bool(opts.edits or opts.mode == "target")


def _process_video(source, before, opts, folder, progress, stop, replace_original) -> FileResult:
    if opts.mode == "convert":
        into = opts.video.into or (opts.fmt if opts.fmt in ("gif", "webp", "jxl") else "")
        if not into and source.suffix.lower() != ".gif":
            return FileResult(source, None, before, before, "Left alone: a video can become an MP4, GIF, WebP or JPEG XL", pages=1)
        opts = replace(opts, mode="quality", video=replace(opts.video, into=into))
    # Beside the result and not in the system's temp folder, whose drive may be too small.
    new_folders = [p for p in (folder, *folder.parents) if not p.exists()]
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix=".mangadot_video_", dir=folder, ignore_cleanup_errors=True) as work:
            if source.suffix.lower() == ".gif" and not opts.video.into:
                opts = replace(opts, video=replace(opts.video, into="gif"))
            made, ext, how = compressor_video.process(
                source, work, opts, progress and (lambda share: progress(min(99, int(share * 100)), 100)), stop)
            if made is None:
                return FileResult(source, None, before, before, how, pages=1)
            after = made.stat().st_size
            target = _put(made, source, folder, ext, replace_original)
            return FileResult(source, target, before, after, how, pages=1, pages_changed=1, start=opts.video.start)
    finally:
        for empty in new_folders:
            with contextlib.suppress(OSError):
                empty.rmdir()                   # only when nothing was put in it


def process_file(source, opts: Options, out_dir=None, progress=None, stop=None,
                 replace_original=False) -> FileResult:
    """Compresses or converts one image, comic or video into out_dir (default: a
    "compressed" folder beside it), or a folder of images into a cbz. No output is
    written when there is nothing to gain.

    The source is never changed and nothing is overwritten, unless
    replace_original is set: then the result takes the source's place. A folder of
    images is never removed."""
    source = Path(source)
    is_folder = source.is_dir()
    replace_original = replace_original and not is_folder
    out_dir = Path(out_dir) if out_dir else source.parent / "compressed"
    before = 0
    try:
        ext = source.suffix.lower()
        before = sum(p.stat().st_size for p in _folder_pages(source)) if is_folder else source.stat().st_size
        if stop is not None and stop():
            raise Stopped
        if ext in VIDEO_EXTS or (ext == ".gif" and _gif_needs_ffmpeg(opts)):
            return _process_video(source, before, opts, source.parent if replace_original else out_dir, progress, stop,
                                  replace_original)
        with tempfile.TemporaryDirectory(prefix="mangadot_compress_") as tmp:
            made = Path(tmp) / "made"
            if is_folder or ext in ARCHIVE_EXTS:
                pages, changed, note, failed = _process_archive(source, made, opts, progress, stop, Path(tmp))
                after = made.stat().st_size
                converted = is_folder or opts.allow_bigger or opts.edits or opts.mode == "convert"
                if not pages:
                    raise CompressorError("There are no images in it.")
                if failed and len(failed) == pages:
                    raise CompressorError(failed[0])
                if not is_folder and (not changed or (after >= before and not converted)):
                    return FileResult(source, None, before, before, "Already as small as it gets", pages=pages)
                if replace_original:
                    with zipfile.ZipFile(made) as z:
                        if z.testzip() is not None:
                            raise CompressorError("The new file came out damaged, so the original was kept.")
                target = _put(made, source, out_dir, ".zip" if ext == ".zip" else ".cbz", replace_original)
                how = note or f"{changed} of {pages} pages changed"
                if failed:
                    how += f", {len(failed)} could not be processed"
                return FileResult(source, target, before, after, how, pages=pages, pages_changed=changed)
            if ext not in ALL_IMAGE_EXTS:
                raise CompressorError("Not an image, comic or video.")
            result = _pool().submit(process_image, source.read_bytes(), source.name, opts).result()
            if progress is not None:
                progress(1, 1)
            if not result.changed:
                return FileResult(source, None, before, before, result.how, pages=1)
            made.write_bytes(result.data)
            target = _put(made, source, out_dir, result.ext, replace_original)
            return FileResult(source, target, before, len(result.data), result.how, pages=1, pages_changed=1,
                              tried=result.tried)
    except (Stopped, compressor_video.Stopped):
        raise Stopped from None
    except (CompressorError, compressor_video.VideoError) as e:
        return FileResult(source, None, before, before, "", error=str(e))
    except zipfile.BadZipFile:
        return FileResult(source, None, before, before, "", error="This archive is damaged.")
    except PermissionError:
        return FileResult(source, None, before, before, "", error="The file or folder is in use or write-protected.")
    except Exception as e:
        logger.exception("compressing %s failed", source)
        return FileResult(source, None, before, before, "", error=f"{type(e).__name__}: {str(e)[:120]}")


def list_pages(path) -> list[str]:
    """The names of a comic's pages, in archive order; [""] for a single image. For a
    video, moments in it, in seconds."""
    path = Path(path)
    if path.is_dir():
        return [p.name for p in _folder_pages(path)]
    if path.suffix.lower() in VIDEO_EXTS:
        try:
            return [f"{seconds:.3f}" for seconds in compressor_video.times(path)]
        except compressor_video.VideoError as e:
            raise CompressorError(str(e)) from e
    if path.suffix.lower() not in ARCHIVE_EXTS:
        return [""]
    try:
        with zipfile.ZipFile(path) as z:
            return [i.filename for i in z.infolist() if _is_image(i.filename)]
    except (OSError, zipfile.BadZipFile) as e:
        raise CompressorError("Only cbz and zip comics can be compared.") from e


def load_page(path, page=""):
    """(picture, size in bytes) of one page, turned the right way up."""
    from PIL import ImageOps
    size = 0
    try:
        suffix = Path(path).suffix.lower()
        if (suffix in VIDEO_EXTS or (suffix == ".gif" and page)) and not Path(path).is_dir():
            data, size = compressor_video.frame(path, float(page or 0)), Path(path).stat().st_size
        elif page and Path(path).is_dir():
            data = (Path(path) / page).read_bytes()
        elif page:
            with zipfile.ZipFile(path) as z:
                data = z.read(page)
        else:
            data = Path(path).read_bytes()
        with _open(data, ".png" if size else os.path.splitext(page or str(path))[1]) as im:
            im.load()
            return _plain(ImageOps.exif_transpose(im)), size or len(data)
    except compressor_video.VideoError as e:
        raise CompressorError(str(e)) from e
    except Exception as e:
        raise CompressorError(f"This page can't be shown ({type(e).__name__}).") from e


def thumbnail(path, size):
    """A small picture of an image, or of the first page of a comic or folder. None when
    there is none, or when it would take unpacking a rar or 7z."""
    from PIL import ImageOps
    try:
        path, page = Path(path), ""
        if path.suffix.lower() in VIDEO_EXTS and not path.is_dir():
            im, _size = load_page(path, "1.0")
            im = im.convert("RGBA")
            im.thumbnail((size, size), _pil().Resampling.LANCZOS)
            return im
        if path.is_dir() or path.suffix.lower() in ARCHIVE_EXTS:
            pages = list_pages(path)
            page = min(pages) if pages and not path.is_dir() else pages[0] if pages else None
            if page is None:
                return None
        if page and not path.is_dir():
            with zipfile.ZipFile(path) as z:
                data = z.read(page)
        else:
            data = (path / page if page else path).read_bytes()
        with _open(data, os.path.splitext(page or str(path))[1]) as im:
            im.draft("RGB", (size * 2, size * 2))       # JPEG: decode it small, much faster
            im.thumbnail((size * 2, size * 2), _pil().Resampling.BOX)
            small = ImageOps.exif_transpose(im).convert("RGBA")
        small.thumbnail((size, size), _pil().Resampling.LANCZOS)
        return small
    except Exception:
        return None


def line_up(a, b):
    """(a, b) at the same size, so that they can be compared, or None when they don't show
    the same thing. One may be a resized copy of the other, or a part of it."""
    from PIL import ImageChops, ImageStat
    Image = _pil()
    if a.size == b.size:
        return a, b
    if abs(a.width * b.height / (a.height * b.width) - 1) < 0.01:
        return a, b.resize(a.size, Image.Resampling.LANCZOS)
    small, large = (a, b) if a.width <= b.width and a.height <= b.height else (b, a)
    if small.width > large.width or small.height > large.height:
        return None

    def difference(part, whole, x, y):
        return ImageStat.Stat(ImageChops.difference(part, whole.crop((x, y, x + part.width, y + part.height)))).mean[0]

    # First on tiny pictures, everywhere; then around the best spots on larger ones.
    scale, spots = 1, None
    while max(large.size) / scale > 90:
        scale *= 2
    while True:
        part, whole = (im.convert("L").resize((max(1, im.width // scale), max(1, im.height // scale)), Image.Resampling.BOX)
                       for im in (small, large))
        room_x, room_y = whole.width - part.width, whole.height - part.height
        if spots is None:
            tries = {(x, y) for x in range(room_x + 1) for y in range(room_y + 1)}
        else:
            tries = {(min(room_x, max(0, 2 * x + dx)), min(room_y, max(0, 2 * y + dy)))
                     for x, y in spots for dx in range(-2, 3) for dy in range(-2, 3)}
        ranked = sorted((difference(part, whole, x, y), x, y) for x, y in tries)
        spots = [(x, y) for _off, x, y in ranked[:4]]
        if scale == 1:
            break
        scale //= 2
    off, x, y = ranked[0]
    if off > 12:
        return None
    part = large.crop((x, y, x + small.width, y + small.height))
    return (small, part) if small is a else (part, small)


def change_map(a, b, colours=False):
    """Where two same-size pictures differ: the first one dimmed, changes in red. Small
    differences are made stronger, or nobody would see them. With `colours` only changes
    of colour count, not of brightness."""
    from PIL import ImageChops
    Image = _pil()
    a, b = a.convert("RGB"), b.convert("RGB")
    if colours:
        (blue, red), (blue2, red2) = (im.convert("YCbCr").split()[1:] for im in (a, b))
        difference = [ImageChops.difference(red, red2), ImageChops.difference(blue, blue2)]
        difference.append(difference[0])
    else:
        difference = ImageChops.difference(a, b).split()
    red, green, blue = difference
    most = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    dimmed = a.convert("L").point(lambda v: 40 + v * 90 // 255).convert("RGB")
    strength = most.point(lambda v: 0 if v == 0 else min(255, 15 + v * 12))
    return Image.composite(Image.new("RGB", a.size, (255, 60, 60)), dimmed, strength)


def small_pages(path, height, stop=None):
    """(name, (width, height), small picture) of every page of a zip comic, in reading order.
    Size and picture are None for a page that can't be read, or that is animated."""
    from PIL import ImageOps
    with zipfile.ZipFile(path) as z:
        for name in sorted((i.filename for i in z.infolist() if _is_image(i.filename)), key=_name_order):
            if stop is not None and stop():
                raise Stopped
            size = small = None
            try:
                with _open(z.read(name), os.path.splitext(name)[1]) as im:
                    if getattr(im, "n_frames", 1) == 1:
                        turned = im.getexif().get(274, 1) >= 5
                        size = im.size[::-1] if turned else im.size
                        im.draft("RGB", (height * 4, height * 2) if turned else (height * 2, height * 2))
                        im = _plain(im)
                        im.thumbnail((height * 8, height) if not turned else (height, height * 8), _pil().Resampling.BOX)
                        small = ImageOps.exif_transpose(im).convert("RGB")
            except Exception as e:
                logger.debug("page %r can't be shown: %s", name, e)
                size = small = None
            yield name, size, small


def comic_as_zip(path, work) -> Path:
    """The comic itself, or a zip copy in the folder `work` when it is a rar or 7z."""
    return _to_zip(Path(path), Path(work)) if _archive_kind(path) == "packed" else Path(path)


def find_files(paths) -> list[Path]:
    """The images, comics and videos in `paths`. Folders are searched all the way down,
    except for the "compressed" folders this tool makes."""
    return list(find_files_in(paths))


def find_files_in(paths) -> dict[Path, Path]:
    """find_files(), with the subfolder each file was in below the folder it was found by.
    Videos inside folders only count when there is an ffmpeg for them."""
    found, seen = {}, set()
    in_folders = ALL_IMAGE_EXTS + ARCHIVE_EXTS + (VIDEO_EXTS if compressor_video.available() else ())
    for path in map(Path, paths):
        if path.is_dir():
            inside = sorted(p for p in path.rglob("*") if "compressed" not in
                            (part.lower() for part in p.relative_to(path).parts[:-1]))
        else:
            inside = [path]
        for p in inside:
            key = os.path.normcase(os.path.abspath(p))
            allowed = in_folders if p is not path else ALL_IMAGE_EXTS + ARCHIVE_EXTS + VIDEO_EXTS
            if p.is_file() and p.suffix.lower() in allowed and key not in seen:
                seen.add(key)
                found[p] = p.parent.relative_to(path) if p is not path else Path()
    return found


def find_image_folders(paths) -> list[Path]:
    """The folders in `paths`, searched all the way down, that have images in them."""
    found = []
    for path in map(Path, paths):
        if path.is_dir():
            for folder in (path, *sorted(p for p in path.rglob("*") if p.is_dir())):
                if "compressed" not in (part.lower() for part in folder.relative_to(path).parts) \
                        and folder not in found and _folder_pages(folder):
                    found.append(folder)
    return found


# ------------------------------------------------------------------ command line

def parse_size(text) -> int:
    """'800KB', '1.5 MB' or '2g' in bytes; a bare number is MB."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kmg]?)i?b?\s*", str(text), re.IGNORECASE)
    if not m or float(m.group(1)) <= 0:
        raise argparse.ArgumentTypeError(f"not a size: {text!r} (try 800KB or 1.5MB)")
    return int(float(m.group(1)) * {"k": 1024, "m": 1024 ** 2, "g": 1024 ** 3}[m.group(2).lower() or "m"])


def _show_size(n) -> str:
    return f"{n / 1024 ** 2:.2f} MB" if n >= 1024 ** 2 else f"{n / 1024:.1f} KB"


def _percent(text) -> int:
    value = int(text)
    if not 0 <= value <= 100:
        raise argparse.ArgumentTypeError("must be from 0 to 100")
    return value


def _crop(text) -> tuple:
    """"5,10,5,10" cuts 5% off the left and right and 10% off the top and bottom, and
    "800x600+10+20" keeps that many pixels from that spot on."""
    if m := re.fullmatch(r"(\d+)x(\d+)\+(\d+)\+(\d+)", text.strip()):
        width, height, x, y = map(int, m.groups())
        if width > 1 and height > 1:
            return x, y, x + width, y + height
    try:
        left, top, right, bottom = (float(part) / 100 for part in text.split(","))
        if min(left, top, right, bottom) >= 0 and left + right < 1 and top + bottom < 1:
            return left, top, 1 - right, 1 - bottom
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("use four percentages, such as 5,0,5,0 (left, top, right, bottom), or WxH+X+Y")


def parse_shape(text) -> tuple:
    """"2:3" as (2, 3); () for an empty text. Raises ValueError for anything else."""
    if not text.strip():
        return ()
    wide, high = (float(part) for part in text.split(":"))
    if not (0 < wide < 1e5 and 0 < high < 1e5 and 0.02 <= wide / high <= 50):
        raise ValueError("The shape must be like 2:3.")
    return wide, high


def _pixels(text) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return value


def _time_span(text) -> tuple:
    try:
        start, end = text.split("-")
        start, end = (compressor_video.parse_time(part) if part.strip() else 0.0 for part in (start, end))
        if start >= 0 and (not end or end > start):
            return start, end
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("use START-END in seconds or m:ss, such as 5-21.5 or 0:05-1:02")


def save_frame(source, seconds, out_dir=None) -> Path:
    """Saves one frame of a video as a PNG beside it, or in out_dir."""
    source = Path(source)
    folder = Path(out_dir) if out_dir else source.parent
    folder.mkdir(parents=True, exist_ok=True)
    target = _free_name(folder, f"{source.stem} {seconds:.2f}s", ".png")
    target.write_bytes(compressor_video.frame(source, seconds))
    return target


def main(argv=None, prog=None) -> int:
    parser = argparse.ArgumentParser(
        prog=prog, description="Compress or convert images, comics and videos. Originals are kept unless you use --replace.")
    parser.add_argument("paths", nargs="+", help="images, comics (cbz, zip, cb7, cbr, 7z, rar), videos or folders")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--lossless", action="store_true", help="identical pixels, as small as possible (default)")
    how.add_argument("--visual", action="store_true", help="the smallest file that still looks the same")
    parser.add_argument("--look", choices=tuple(LOOKS), default="normal", help="how close --visual has to be")
    parser.add_argument("--near-lossless", type=int, choices=(0, 1, 2, 4), default=0, metavar="1|2|4",
                        help="with --lossless: let pixels be off by this much of 255 where that saves space")
    how.add_argument("--quality", type=_percent, metavar="1-100", help="lossy at this quality")
    how.add_argument("--target", type=parse_size, metavar="SIZE", help="fit each file in this size, such as 800KB or 20MB")
    parser.add_argument("--convert", choices=(*EXT_FOR, *OTHER_FORMATS), metavar="FORMAT",
                     help="always write this format, larger or not. Pixels stay the same where they can, unless --quality is given: "
                          f"{', '.join((*EXT_FOR, *OTHER_FORMATS))}")
    parser.add_argument("--format", choices=("best", "keep", *EXT_FOR, *OTHER_FORMATS), default="best", metavar="FORMAT",
                        help="best (default), keep, or one of those for --convert")
    parser.add_argument("--effort", choices=("fast", "normal", "max"), default="normal")
    parser.add_argument("--max-width", type=_pixels, default=0, metavar="PX")
    parser.add_argument("--max-height", type=_pixels, default=0, metavar="PX")
    parser.add_argument("--smart-resize", nargs="?", const="balanced", default="", choices=tuple(SMART_RESIZE_SCORE),
                        help="shrink images to the size their own detail needs")
    parser.add_argument("--crop", type=_crop, default=(), metavar="L,T,R,B", help="percent to cut off each side, or WxH+X+Y in pixels")
    parser.add_argument("--exact-crop", action="store_true", help="crop a JPEG to the very pixel, which encodes it again")
    parser.add_argument("--stretch", type=parse_shape, default=(), metavar="W:H", help="stretch to a shape such as 2:3")
    parser.add_argument("--mirror", action="store_true", help="swap left and right")
    parser.add_argument("--flip", action="store_true", help="swap top and bottom")
    parser.add_argument("--split", choices=("rtl", "ltr"), default="", help="cut double pages of comics in two, "
                        "in right-to-left or left-to-right reading order")
    parser.add_argument("--rotate", type=int, choices=(0, 90, 180, 270), default=0)
    parser.add_argument("--trim", action="store_true", help="cut plain borders off, and the black bars of videos")
    parser.add_argument("--shades", type=int, choices=(0, 4, 8, 16), default=0, help="grey levels on B&W pages")
    parser.add_argument("--metadata", choices=("none", "no-location", "keep"), default="none",
                        help="what stays of camera, author and place; a colour profile always stays")
    parser.add_argument("--keep-metadata", action="store_const", const="keep", dest="metadata", help="the same as --metadata keep")
    parser.add_argument("--no-sharp-colour", action="store_true", help="don't sharpen coloured edges in lossy WebP")
    parser.add_argument("--no-grey", action="store_true", help="keep grey pictures in three colour channels")
    video = parser.add_argument_group("videos and GIFs (need ffmpeg)")
    video.add_argument("--codec", choices=tuple(compressor_video.CODECS), default="h264")
    video.add_argument("--gpu", action="store_true", help="encode on the graphics card when it can")
    video.add_argument("--screen", action="store_true", help="for recordings of a screen")
    video.add_argument("--audio", choices=("keep", "mono", "mute"), default="keep")
    video.add_argument("--audio-kbps", type=_pixels, default=0, metavar="KBPS")
    video.add_argument("--all-tracks", action="store_true", help="keep every audio track, not only the first")
    video.add_argument("--opus", action="store_true", help="sound as Opus instead of AAC")
    video.add_argument("--cut", type=_time_span, default=(0.0, 0.0), metavar="START-END", help="the part to keep, such as 0:05-1:02")
    video.add_argument("--into", choices=("mp4", "gif", "webp", "jxl"), default="", help="make an animation of a video, or a video of a GIF")
    video.add_argument("--fps", type=float, default=0.0)
    video.add_argument("--width", type=_pixels, default=0, metavar="PX", help="width of videos and animations")
    video.add_argument("--frame", type=compressor_video.parse_time, metavar="TIME", help="only save the frame at this time as a picture")
    parser.add_argument("--min-saving", type=_percent, default=0, metavar="PERCENT")
    parser.add_argument("--allow-bigger", action="store_true", help="convert even when the new file is larger")
    parser.add_argument("--out", metavar="DIR", help='default: a "compressed" folder beside each file. Subfolders are kept')
    parser.add_argument("--jobs", type=_pixels, default=0, metavar="N", help="images at once (default: by the processor)")
    parser.add_argument("--ffmpeg", default="", metavar="PATH", help="ffmpeg or its folder, when it isn't found by itself")
    parser.add_argument("--7zip", default="", dest="seven_zip", metavar="PATH", help="7z or its folder, when it isn't found by itself")
    parser.add_argument("--quiet", action="store_true", help="show only failures and the totals")
    parser.add_argument("--pack", action="store_true", help="turn each folder of images into one cbz")
    parser.add_argument("--replace", action="store_true", help="put the results in place of the originals, which go to the Recycle Bin (asks first)")
    parser.add_argument("--yes", action="store_true", help="don't ask before --replace")
    args = parser.parse_args(argv)
    if args.replace and args.out:
        parser.error("--replace and --out can't be used together")
    if args.replace and args.pack:
        parser.error("--replace and --pack can't be used together: folders are never removed")
    if args.convert and (args.lossless or args.visual or args.target):
        parser.error("--convert only goes with --quality. For the others use --format")
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors="replace")

    mode = "visual" if args.visual else "quality" if args.quality is not None else "target" if args.target else "lossless"
    if args.convert and args.quality is None:
        mode = "convert"
    opts = Options(mode=mode, fmt=args.convert or args.format, quality=max(1, args.quality or (92 if args.convert else 82)), target_bytes=args.target or 0,
                   effort=args.effort, max_width=args.max_width, max_height=args.max_height, rotate=args.rotate,
                   smart_resize=args.smart_resize, split=args.split, crop=args.crop, shape=args.stretch, mirror=args.mirror, flip=args.flip,
                   trim=args.trim, bw_shades=args.shades, metadata=args.metadata,
                   min_saving=args.min_saving, allow_bigger=args.allow_bigger or bool(args.convert), look=args.look, near_lossless=args.near_lossless,
                   exact_crop=args.exact_crop, sharp_colour=not args.no_sharp_colour, keep_rgb=args.no_grey,
                   video=VideoOptions(codec=args.codec, gpu=args.gpu, screen=args.screen, audio=args.audio,
                                      audio_kbps=args.audio_kbps, all_tracks=args.all_tracks, opus=args.opus,
                                      start=args.cut[0], end=args.cut[1], into=args.into, fps=args.fps, width=args.width))
    global seven_zip_path
    seven_zip_path, compressor_video.ffmpeg_path = args.seven_zip or seven_zip_path, args.ffmpeg or compressor_video.ffmpeg_path
    set_images_at_once(args.jobs)
    if not available():
        print("Pillow is not installed. Run: pip install Pillow")
        return 1
    files = dict.fromkeys(find_image_folders(args.paths), Path()) if args.pack else find_files_in(args.paths)
    if not files:
        print("No folders with images found." if args.pack else "No images, comics or videos found.")
        return 1
    if args.frame is not None:
        failed = 0
        for path in (p for p in files if p.suffix.lower() in (*VIDEO_EXTS, ".gif")):
            try:
                print(f"saved   {save_frame(path, args.frame, args.out)}")
            except (compressor_video.VideoError, OSError) as e:
                failed += 1
                print(f"FAILED  {path.name}: {e}")
        return 1 if failed else 0
    if args.replace and not args.yes:
        try:
            answer = input(f"This replaces {len(files)} original file(s). The originals go to the Recycle Bin. Continue? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing was changed.")
            return 1
    before = after = errors = 0
    for path, subfolder in files.items():
        result = process_file(path, opts, Path(args.out) / subfolder if args.out else None, replace_original=args.replace)
        before += result.before
        after += result.after
        errors += bool(result.error)
        if result.error:
            print(f"FAILED  {path.name}: {result.error}")
        elif args.quiet:
            continue
        elif result.output is None:
            print(f"kept    {path.name}: {result.how}")
        else:
            print(f"done    {path.name}: {_show_size(result.before)} -> {_show_size(result.after)}  {result.how}")
    saved = f"{100 * (before - after) / before:.1f}%" if before else "0%"
    print(f"\n{len(files)} file(s): {_show_size(before)} -> {_show_size(after)} (saved {saved})")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(png_helper() if sys.argv[1:] == [HELPER_FLAG] else main())
