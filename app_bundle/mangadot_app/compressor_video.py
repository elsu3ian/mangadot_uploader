"""Videos for the compressor, made with ffmpeg. compressor.py decides what to do with a
file and calls process() here; this file only knows ffmpeg.

ffmpeg is not part of the app. Without it videos are refused with a message that says
how to install it, and everything else works as before.
"""
import contextlib
import itertools
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from functools import lru_cache
from math import exp, log, log2
from pathlib import Path

logger = logging.getLogger(__name__)

VIDEO_EXTS = (".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".flv", ".mpg", ".mpeg", ".m2ts", ".3gp")
CODECS = {"h264": "H.264", "h265": "H.265", "av1": "AV1"}
NO_FFMPEG = "Videos need ffmpeg. " + (
    "Install it with: winget install Gyan.FFmpeg" if os.name == "nt" else "Install it with your package manager.")


class VideoError(Exception):
    """Something a person can act on."""


class Stopped(Exception):
    pass


@dataclass(frozen=True)
class VideoOptions:
    codec: str = "h264"             # h264 | h265 | av1
    gpu: bool = False               # encode on the graphics card when it can
    screen: bool = False            # a recording of a screen: text and flat colour
    audio: str = "keep"             # keep | mono | mute
    audio_kbps: int = 0             # 0 = chosen here
    all_tracks: bool = False        # every audio track, not only the first
    opus: bool = False              # Opus instead of AAC
    start: float = 0.0              # seconds; the part to keep
    end: float = 0.0                # 0 = to the end
    into: str = ""                  # "" keeps it a video; gif | webp | jxl make it an animation; mp4 makes a GIF a video
    fps: float = 0.0                # 0 = as it is
    width: int = 0


# ------------------------------------------------------------------ running ffmpeg

ffmpeg_path = ""                    # a file or folder set by the user


def _tool(name):
    exe = name + (".exe" if os.name == "nt" else "")
    if ffmpeg_path:
        place = Path(ffmpeg_path)
        for candidate in (place / exe, place / "bin" / exe, place.with_name(exe)):
            if candidate.is_file():
                return str(candidate)
    if found := shutil.which(name):
        return found
    # winget adds it to PATH, but a program that is already running doesn't see that.
    packages = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    for candidate in sorted(packages.glob(f"*FFmpeg*/**/bin/{exe}"), reverse=True) if os.name == "nt" else ():
        return str(candidate)
    return None


def available() -> bool:
    return _tool("ffmpeg") is not None and _tool("ffprobe") is not None


def _command(name, *args):
    exe = _tool(name)
    if exe is None:
        raise VideoError(NO_FFMPEG)
    return [exe, "-hide_banner", *map(str, args)]


_HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def _suspend(process, on):
    """Really pauses ffmpeg, so that Pause gives the computer back at once."""
    try:
        if os.name == "nt":
            import ctypes
            ntdll = ctypes.WinDLL("ntdll")
            (ntdll.NtSuspendProcess if on else ntdll.NtResumeProcess)(ctypes.c_void_p(int(process._handle)))
        else:
            import signal
            process.send_signal(signal.SIGSTOP if on else signal.SIGCONT)
    except (AttributeError, OSError, ValueError):
        logger.debug("ffmpeg can't be paused", exc_info=True)


def _should_stop(stop, process):
    """stop() doesn't return while the user has paused. ffmpeg sleeps for that time."""
    if stop is None:
        return False
    asleep, over = threading.Event(), threading.Event()

    def doze():
        if not over.wait(0.3):
            _suspend(process, True)
            asleep.set()

    watcher = threading.Thread(target=doze, daemon=True)
    watcher.start()
    try:
        return stop()
    finally:
        over.set()
        watcher.join()
        if asleep.is_set():
            _suspend(process, False)


class _NoMemory(VideoError):
    pass


def _run(args, work, seconds=0, progress=None, stop=None):
    """Runs ffmpeg in the folder `work` and returns what it said."""
    try:
        return _run_once(args, work, seconds, progress, stop)
    except _NoMemory:
        # Every thread holds several frames of its own.
        logger.info("not enough memory, trying with fewer threads")
        return _run_once(["-threads", "1", *args[:-1], "-threads", "3", args[-1]], work, seconds, progress, stop)


def _run_once(args, work, seconds, progress, stop):
    log = Path(work) / "ffmpeg.log"
    command = _command("ffmpeg", "-nostdin", "-y", "-nostats", "-progress", "pipe:1", *args)
    with open(log, "wb") as said:
        process = subprocess.Popen(command, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=said, **_HIDDEN)
        lines, last = [], threading.Event()

        def read():
            for line in process.stdout:
                lines.append(line)
            last.set()

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            while True:
                done = last.wait(0.25)
                if _should_stop(stop, process):
                    raise Stopped
                fresh, lines[:] = lines[:], []
                for line in reversed(fresh):
                    if line.startswith(b"out_time_us=") and line[12:].strip().isdigit():
                        if progress is not None and seconds:
                            progress(min(1.0, int(line[12:]) / 1e6 / seconds))
                        break
                if done:
                    break
            code = process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        finally:
            reader.join(5)
            process.stdout.close()
    text = log.read_text("utf-8", "replace")
    if code:
        logger.info("ffmpeg failed: %s\n%s", command, text[-2000:])
        if re.search(r"cannot allocate memory|bad_alloc|out of memory|malloc of size", text, re.I):
            raise _NoMemory("There is not enough free memory for this video. Close some programs and try again.")
        reasons = [line for line in text.splitlines() if re.search(r"error|invalid|unsupported|cannot|no space", line, re.I)]
        if not reasons or re.search(r"generic error in an external library", text, re.I):
            # Encoders often say nothing when the memory runs out, they just crash.
            raise _NoMemory("ffmpeg stopped unexpectedly. Most often there is not enough free memory: "
                            "close some programs and try again.")
        raise VideoError("ffmpeg can't do this: " + reasons[-1].strip()[-160:])
    return text


@lru_cache(maxsize=None)
def _knows(exe, kind):
    said = subprocess.run([exe, "-hide_banner", f"-{kind}"], stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                          check=False, **_HIDDEN).stdout.decode("utf-8", "replace")
    return {line.split()[1] for line in said.splitlines() if len(line.split()) > 1}


def _has(kind, name):
    exe = _tool("ffmpeg")
    return exe is not None and name in _knows(exe, kind)


# ------------------------------------------------------------------ looking at a video

@dataclass
class Info:
    seconds: float
    width: int                      # as it is shown, turned upright
    height: int
    fps: float
    bits: int
    hdr: bool
    interlaced: bool
    video_bps: float
    audio: list                     # codec names
    sound: list                     # (bits a second or 0, channels) of each
    subtitles: bool
    size: int
    picture: int                    # the video stream's index


def look(path) -> Info:
    done = subprocess.run(
        _command("ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", Path(path).resolve()),
        stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False, **_HIDDEN)
    try:
        said = json.loads(done.stdout.decode("utf-8", "replace") or "{}")
        streams = said["streams"]
        video = next(s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic"))
        width, height = int(video["width"]), int(video["height"])
        seconds = float(said["format"].get("duration") or video.get("duration") or 0)
    except (KeyError, StopIteration, ValueError) as e:
        raise VideoError("This video can't be read. It may be damaged.") from e
    turn = next((abs(int(float(d["rotation"]))) for d in video.get("side_data_list", ()) if "rotation" in d), 0)
    if turn % 180 == 90:
        width, height = height, width

    def rate(text):
        top, _, bottom = str(text or "0").partition("/")
        return float(top) / float(bottom or 1) if float(bottom or 1) else 0.0

    fps = rate(video.get("avg_frame_rate")) or rate(video.get("r_frame_rate")) or 25.0
    size = Path(path).stat().st_size
    audio = [s for s in streams if s["codec_type"] == "audio"]
    known = sum(float(s.get("bit_rate") or 128_000) for s in audio)
    bps = float(video.get("bit_rate") or 0) or (max(0.0, size * 8 / seconds - known) if seconds else 0)
    return Info(seconds, width, height, min(fps, 240.0), 10 if "10" in video.get("pix_fmt", "") or "12" in video.get("pix_fmt", "") else 8,
                video.get("color_transfer") in ("smpte2084", "arib-std-b67"), video.get("field_order") in ("tt", "bb", "tb", "bt"),
                bps, [s.get("codec_name", "") for s in audio],
                [(float(s.get("bit_rate") or 0), int(s.get("channels") or 2)) for s in audio], any(s["codec_type"] == "subtitle" for s in streams), size,
                int(video["index"]))


def frame(path, seconds, width=0) -> bytes:
    """One frame as PNG."""
    scale = ["-vf", f"scale='min({width},iw)':-2"] if width else []
    for at in (seconds, max(0.0, seconds - 0.5), 0.0):
        done = subprocess.run(
            _command("ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, at):.3f}", "-i", Path(path).resolve(), *scale,
                     "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-compression_level", "1", "-"),
            stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False, **_HIDDEN)
        if done.stdout:
            return done.stdout
    raise VideoError("This video can't be shown.")


def read_picture(data, ext) -> bytes:
    """A picture Pillow can't open, such as HEIC or JPEG XL, as PNG. b"" when ffmpeg can't either."""
    if not available():
        return b""
    with tempfile.TemporaryDirectory(prefix="mangadot_picture_", ignore_cleanup_errors=True) as work:
        source = Path(work) / f"source{ext}"
        source.write_bytes(data)
        done = subprocess.run(_command("ffmpeg", "-nostdin", "-v", "error", "-i", source, "-frames:v", "1", "-f", "image2pipe",
                                       "-c:v", "png", "-"),
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=False, **_HIDDEN)
        return done.stdout


def can_write_jxl() -> bool:
    return available() and _has("encoders", "libjxl")


def write_jxl(png, distance, effort) -> bytes:
    """A PNG as JPEG XL; distance 0 keeps every pixel."""
    done = subprocess.run(_command("ffmpeg", "-nostdin", "-v", "error", "-f", "png_pipe", "-i", "-", "-c:v", "libjxl", "-distance",
                                   distance, "-effort", effort, "-modular", 0 if distance else 1, "-f", "image2pipe", "-"),
                          input=png, capture_output=True, timeout=300, check=False, **_HIDDEN)
    if not done.stdout:
        raise VideoError("ffmpeg can't make this JPEG XL.")
    return done.stdout


def _black_bars(path, info, work, stop):
    """(width, height, x, y) of the picture inside black bars, or None."""
    boxes = []
    for share in (0.15, 0.35, 0.5, 0.65, 0.85):
        said = _run(["-ss", f"{info.seconds * share:.2f}", "-t", "1.5", "-i", path, "-map", "0:v:0", "-vf", "cropdetect=24:2:0",
                     "-f", "null", "-"], work, stop=stop)
        found = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", said)
        if found:
            boxes.append(tuple(map(int, found[-1])))
    if not boxes:
        return None
    # A dark scene looks like bars, so everything that was ever lit stays in.
    left, top = min(b[2] for b in boxes), min(b[3] for b in boxes)
    right, bottom = max(b[2] + b[0] for b in boxes), max(b[3] + b[1] for b in boxes)
    if (right - left, bottom - top) == (info.width, info.height) or right - left < 16 or bottom - top < 16:
        return None
    return right - left, bottom - top, left, top


# ------------------------------------------------------------------ the picture

def _even(n):
    return max(2, int(n) // 2 * 2)


def _filters(path, info, opts, work, stop):
    """([filters], (width, height), note)."""
    chain, notes, (width, height) = [], [], (info.width, info.height)
    video = opts.video
    if info.interlaced:
        chain.append("bwdif")
    if opts.trim and (box := _black_bars(path, info, work, stop)):
        chain.append("crop=%d:%d:%d:%d" % box)
        width, height = box[:2]
        notes.append("black bars cut off")
    if opts.crop:
        left, top, right, bottom = opts.crop
        x, y = int(left * width) // 2 * 2, int(top * height) // 2 * 2
        wide, high = min(width - x, _even(round((right - left) * width))), min(height - y, _even(round((bottom - top) * height)))
        if (wide, high) != (width, height):
            chain.append(f"crop={wide}:{high}:{x}:{y}")
            width, height = wide, high
            notes.append("cropped")
    if opts.rotate % 360:
        chain += {90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}[opts.rotate % 360]
        if opts.rotate % 180:
            width, height = height, width
        notes.append("turned")
    if opts.mirror:
        chain.append("hflip")
    if opts.flip:
        chain.append("vflip")
    if opts.mirror or opts.flip:
        notes.append("mirrored")
    wide, high = width, height
    if opts.shape:
        wide = (width * height * opts.shape[0] / opts.shape[1]) ** 0.5
        high = wide * opts.shape[1] / opts.shape[0]
        notes.append("stretched")
    limits = [1.0]
    for limit, side in ((opts.max_width, wide), (opts.max_height, high), (video.width, wide)):
        if limit:
            limits.append(limit / side)
    if min(limits) < 1:
        wide, high = wide * min(limits), high * min(limits)
        notes.append("resized")
    size = _even(round(wide)), _even(round(high))
    if size != (width, height):
        chain.append(f"scale={size[0]}:{size[1]}:flags=lanczos,setsar=1")
    if video.fps and video.fps < info.fps - 0.01:
        chain.append(f"fps={video.fps:g}")
        notes.append(f"{video.fps:g} frames a second")
    return chain, size, notes


# ------------------------------------------------------------------ encoders

_CPU = {"h264": "libx264", "h265": "libx265", "av1": "libsvtav1"}
_PRESETS = {"libx264": ("fast", "slower", "veryslow"), "libx265": ("fast", "slow", "slower"), "libsvtav1": ("10", "6", "4")}
# For a given size the size of the picture matters far more than the preset.
_FIT_PRESETS = {"libx264": ("medium", "medium", "slower"), "libx265": ("veryfast", "fast", "slow"), "libsvtav1": ("9", "8", "5")}
# Picture sizes are tried with a faster preset. It needs that many more bits to choose the same.
_TRY_PRESETS = {"libx264": ("veryfast", 1.35), "libx265": ("superfast", 1.3)}
_GPU = {"h264": ("h264_nvenc", "h264_qsv", "h264_amf"), "h265": ("hevc_nvenc", "hevc_qsv", "hevc_amf"),
        "av1": ("av1_nvenc", "av1_qsv", "av1_amf")}
# The lowest and highest CRF worth trying for "looks the same", and what quality 100 and 0 stand for.
_CRF = {"h264": (12, 46, 15, 48), "h265": (14, 46, 17, 51), "av1": (14, 63, 20, 63)}
_FIRST_CRF = {"h264": 26, "h265": 28, "av1": 36}
_VMAF = {"closest": 97.0, "normal": 95.0, "smaller": 91.0}


@lru_cache(maxsize=None)
def _gpu_encoder(codec, exe):
    """The first encoder of a graphics card that really works here."""
    for name in _GPU[codec]:
        if name in _knows(exe, "encoders"):
            try:
                done = subprocess.run([exe, "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=0.4",
                                       "-pix_fmt", "nv12", "-c:v", name, "-f", "null", "-"],
                                      stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False, **_HIDDEN)
            except subprocess.TimeoutExpired:
                continue
            if done.returncode == 0:
                return name
    return None


class _Encoder:
    def __init__(self, opts, info):
        video = opts.video
        self.codec, self.screen, self.note = video.codec, video.screen, ""
        if info.hdr and self.codec == "h264":           # it has no room for HDR
            self.codec, self.note = "h265", "H.265 to keep its HDR"
        self.effort = ("fast", "normal", "max").index(opts.effort)
        self.name = _gpu_encoder(self.codec, _tool("ffmpeg")) if video.gpu else None
        if video.gpu and self.name is None:
            self.note = "the graphics card can't make this, so the processor did"
        self.name = self.name or _CPU[self.codec]
        if not _has("encoders", self.name):
            raise VideoError(f"This ffmpeg can't write {CODECS[self.codec]}. Install the full build of ffmpeg.")

    @property
    def two_passes(self):
        return self.name in ("libx264", "libx265")

    def args(self, crf=None, bps=None, step=0, preset=None):
        """For one quality (crf) or one bit rate (bps). step 1 and 2 are the two passes.
        `preset` is for tries that have to be quick."""
        name, out = self.name, ["-c:v", self.name]
        if name in _PRESETS:
            out += ["-preset", preset or (_PRESETS if bps is None else _FIT_PRESETS)[name][self.effort]]
        ten_bits = self.codec != "h264"
        if name == "libx264":
            out += ["-pix_fmt", "yuv420p"] + (["-tune", "animation"] if self.screen else [])
        elif name == "libx265":
            extra = ["log-level=error"] + (["tskip=1"] if self.screen else [])
            if step:
                extra += [f"pass={step}", "stats=passes", "slow-firstpass=0"]
            out += ["-pix_fmt", "yuv420p10le", "-x265-params", ":".join(extra)] + (["-tune", "animation"] if self.screen else [])
        elif name == "libsvtav1":
            out += ["-pix_fmt", "yuv420p10le", "-svtav1-params", "tune=0:enable-variance-boost=1" + (":scm=1" if self.screen else "")]
        else:
            out += ["-pix_fmt", "p010le" if ten_bits else "nv12"]
        if name.endswith("nvenc"):
            out += ["-preset", ("p3", "p5", "p7")[self.effort], "-tune", "hq", "-rc", "vbr"]
            out += ["-cq", crf, "-b:v", "0"] if bps is None else ["-multipass", "qres"]
        elif name.endswith("qsv"):
            out += ["-preset", ("fast", "slow", "veryslow")[self.effort]]
            out += ["-global_quality", crf] if bps is None else []
        elif name.endswith("amf"):
            out += ["-quality", ("speed", "balanced", "quality")[self.effort]]
            out += ["-rc", "cqp", "-qp_i", crf, "-qp_p", crf] if bps is None else ["-rc", "vbr_peak"]
        elif bps is None:
            out += ["-crf", crf]
        if bps is not None:
            out += ["-b:v", int(bps)]
            if name != "libsvtav1":
                # A NVIDIA card misses the size by up to 20% if it may go higher for a while.
                most = 1 if name.endswith("nvenc") else 2
                out += ["-maxrate", int(bps * most), "-bufsize", int(bps * most * 2)]
        if step and name == "libx264":
            out += ["-pass", step, "-passlogfile", "passes"]
            if step == 1 and self.name == "libx264":    # a full first pass looks better and hits the size better
                out += ["-fastfirstpass", 0]
        if self.codec == "h265":
            out += ["-tag:v", "hvc1"]
        return out


def _video_filter(chain):
    return ["-vf", ",".join(chain)] if chain else []


# Frames are matched by number: mkv rounds the times, and then a frame would meet its neighbour.
_IN_STEP = "settb=1/25,setpts=N,format=yuv420p"


def _measure(made, reference, work, stop, every=1):
    """How close two videos look, 0 to 100, judged by every so many-th frame."""
    graph = f"[0:v]{_IN_STEP}[a];[1:v]{_IN_STEP}[b];[a][b]"
    if _has("filters", "libvmaf"):
        threads = max(1, (os.cpu_count() or 2) - 1)
        said = _run(["-i", made, "-i", reference, "-lavfi", f"{graph}libvmaf=n_threads={threads}:n_subsample={every}", "-f", "null", "-"],
                    work, stop=stop)
        if found := re.search(r"VMAF score: ([\d.]+)", said):
            return float(found[1])
    said = _run(["-i", made, "-i", reference, "-lavfi", f"{graph}ssim", "-f", "null", "-"], work, stop=stop)
    found = re.search(r"SSIM .*?All:([\d.]+)", said)
    if not found:
        raise VideoError("This ffmpeg can't compare videos. Install the full build of ffmpeg.")
    # A rough match: SSIM 0.98 looks about like VMAF 95.
    return max(0.0, 100 - (1 - float(found[1])) * 250)


@lru_cache(maxsize=None)
def _can_judge(exe):
    """Whether _judge works: it needs ffmpeg 7 or newer, with VMAF."""
    said = subprocess.run([exe, "-version"], stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False,
                          **_HIDDEN).stdout.decode("utf-8", "replace")
    found = re.search(r"libavcodec\s+(\d+)", said)
    return bool(found) and int(found[1]) >= 61 and _has("filters", "libvmaf")


def _judge(inputs, picture, tries, size, work, every, seconds=0, progress=None, stop=None):
    """Encodes a video in several ways and scores each, all in one run of ffmpeg. That takes
    about half the time of doing it one by one. `picture` is a filter graph that ends in [v],
    `tries` are (filters, output arguments, name)."""
    n = len(tries)
    graph = f"{picture};[v]split={2 * n}" + "".join(f"[c{i}][r{i}]" for i in range(n))
    outputs, decoders, scores, sinks = [], [], [], []
    for i, (looks, how, name) in enumerate(tries):
        graph += f";[c{i}]{','.join(looks) or 'null'}[t{i}]"
        # Several encoders at once: with few threads each they need much less memory.
        outputs += ["-map", f"[t{i}]", *how, *(["-threads", 4] if n > 1 else []), name]
        decoders += ["-dec", f"{i}:0"]
        # One with fewer pixels is enlarged first, as a player does.
        scores.append(f"[dec:{i}]scale={size[0]}:{size[1]}:flags=bicubic,{_IN_STEP}[d{i}];[r{i}]{_IN_STEP}[e{i}];"
                      f"[d{i}][e{i}]libvmaf=n_threads={max(1, (os.cpu_count() or 2) // n)}:n_subsample={every}[o{i}]")
        sinks += ["-map", f"[o{i}]", "-f", "null", "-"]
    said = _run_once([*inputs, "-filter_complex", graph, *outputs, *decoders, "-filter_complex", ";".join(scores), *sinks],
                     work, seconds, progress, stop)
    # In the order of the graph, whichever was ready first.
    found = sorted((int(place), float(score)) for place, score in re.findall(r"Parsed_libvmaf_(\d+) @ [^\n]*VMAF score: ([\d.]+)", said))
    if len(found) != n:
        raise VideoError("ffmpeg gave no score.")
    return [score for _place, score in found]


# Videos up to about 12 seconds of 720p, or 5 of 1080p, are tried as a whole.
_pixels_of_a_try = 1280 * 720 * 30 * 12


def _pieces(count, each, path, start, seconds, chain):
    """A few moments of a video, `count` times `each` seconds, as inputs and a filter graph
    that ends in [v]."""
    inputs = []
    for i in range(count):
        at = start + max(0.0, seconds - each) * (i + 0.5) / count if count > 1 else start
        inputs += ["-ss", f"{at:.3f}", "-t", f"{each:.3f}", "-i", path]
    chain = ",".join([*chain, "setpts=PTS-STARTPTS"])
    parts = "".join(f"[{i}:v:0]{chain}[v{i}];" for i in range(count))
    return inputs, parts + "".join(f"[v{i}]" for i in range(count)) + f"concat=n={count}:v=1:a=0[v]"


class _Search:
    """Finds the highest CRF that still scores `wanted`. What a video misses to a perfect
    score grows by about the same share with every step of CRF, so a few tries are enough."""

    def __init__(self, encoder, wanted):
        self.wanted, self.tried, self.growth = wanted, {}, 0.14
        self.low, self.high = _CRF[encoder.codec][:2]
        self.step = 0.5 if encoder.name in ("libx264", "libx265") else 1
        self.guess = _FIRST_CRF[encoder.codec]

    @staticmethod
    def _missing(score):
        return log(101 - min(score, 100))

    def _next(self):
        """The CRF that should score `wanted`, from the tries on both sides of it."""
        good = sorted(crf for crf, score in self.tried.items() if score >= self.wanted)[-2:]
        bad = sorted(crf for crf, score in self.tried.items() if score < self.wanted)[:2]
        near = [good[-1], bad[0]] if good and bad else good or bad
        if len(near) == 2:
            a, b = near
            self.growth = min(0.8, max(0.04, (self._missing(self.tried[b]) - self._missing(self.tried[a])) / (b - a)))
        nearest = min(near, key=lambda crf: abs(self.tried[crf] - self.wanted))
        return nearest + (self._missing(self.wanted) - self._missing(self.tried[nearest])) / self.growth

    def first_look(self):
        """What to try on a sample, for learn()."""
        return [self.guess + step for step in (-6, 0, 6, 12)]

    def learn(self, tried):
        """Where to start, from the scores of a sample."""
        self.tried = tried
        self.guess = self._next()
        self.tried = {}

    def run(self, attempt, most, close=0.4):
        """attempt(crf) encodes and gives the score. The best CRF, or None when none is good
        enough. self.guess is where to start."""
        low, high = self.low, self.high
        while low <= high and len(self.tried) < most:
            crf = max(low, min(high, int(self.guess / self.step) * self.step))
            score = self.tried[crf] = attempt(crf)
            if score >= self.wanted:
                low = crf + self.step
                # Good, and one step more would most likely be too much.
                after = 101 - exp(self._missing(score) + self.growth * self.step)
                if score < self.wanted + close or (len(self.tried) > 1 and after < self.wanted):
                    break
            else:
                high = crf - self.step
            self.guess = self._next()
        return max((crf for crf, score in self.tried.items() if score >= self.wanted), default=None)


# ------------------------------------------------------------------ sound

_FITS_MP4 = ("aac", "mp3", "ac3", "eac3", "opus", "alac")


def _sound(info, video, container, budget_bps=0):
    """(arguments, roughly how many bits a second)."""
    tracks = info.audio if video.all_tracks else info.audio[:1]
    if video.audio == "mute" or not tracks:
        return ["-an"], 0
    maps = list(itertools.chain.from_iterable(("-map", f"0:a:{i}") for i in range(len(tracks))))
    mono = video.audio == "mono"
    kbps = video.audio_kbps or ((48 if mono else 96) if video.opus else (64 if mono else 128))
    if budget_bps:                                      # leave most of the room for the picture
        most = budget_bps * 0.14 / len(tracks) / 1000
        steps = [k for k in (128, 96, 64, 48, 32, 24) if k <= kbps]
        kbps = next((k for k in steps if k <= most), 24) if not video.audio_kbps else kbps
        if kbps < 48:
            mono = True
        rates = info.sound[:len(tracks)]
        if not (mono or video.opus or video.audio_kbps) and all(t in _FITS_MP4 for t in tracks) and \
                all(0 < bps <= kbps * 1100 for bps, _channels in rates):    # small enough as it is
            return [*maps, "-c:a", "copy"], sum(bps for bps, _channels in rates)
    elif not (mono or video.opus or video.audio_kbps):
        if container == ".mkv" or all(t in _FITS_MP4 for t in tracks):
            return [*maps, "-c:a", "copy"], 0
        kbps = 160
    mono = mono or all(channels == 1 for _bps, channels in info.sound[:len(tracks)])
    codec = "libopus" if video.opus and _has("encoders", "libopus") else "aac"
    return [*maps, "-c:a", codec, "-b:a", f"{kbps}k", "-ac", "1" if mono else "2"], kbps * 1000 * len(tracks)


# ------------------------------------------------------------------ the whole job

def _metadata(kind):
    if kind == "keep":
        return ["-map_metadata", "0", "-movflags", "+faststart+use_metadata_tags"]
    if kind == "no-location":
        blank = [f"{name}=" for name in ("location", "location-eng", "com.apple.quicktime.location.ISO6709")]
        return ["-map_metadata", "0", *itertools.chain.from_iterable(("-metadata", b) for b in blank), "-movflags", "+faststart"]
    return ["-map_metadata", "-1", "-movflags", "+faststart"]


_one_at_a_time = threading.Lock()                       # ffmpeg uses every core by itself


def process(source, work, opts, progress=None, stop=None):
    """(new file, extension, what was done), or (None, "", why not). opts is the
    compressor's Options; `work` an empty folder on a drive with enough room."""
    if not available():
        raise VideoError(NO_FFMPEG)
    while not _one_at_a_time.acquire(timeout=0.2):
        if stop is not None and stop():
            raise Stopped
    try:
        return _process(Path(source).resolve(), Path(work), opts, progress or (lambda share: None), stop)
    finally:
        _one_at_a_time.release()


def _process(path, work, opts, progress, stop):
    video, info = opts.video, look(path)
    start = min(max(0.0, video.start), info.seconds)
    end = min(video.end or info.seconds, info.seconds)
    seconds = end - start
    if seconds <= 0:
        raise VideoError("The part to keep is empty: check its start and end.")
    is_cut = seconds < info.seconds - 0.05
    span = ["-ss", f"{start:.3f}", "-t", f"{seconds:.3f}"] if is_cut else []
    container = ".mkv" if path.suffix.lower() in (".mkv", ".webm") else ".mp4"
    meta = _metadata(opts.metadata)
    chain, size, notes = _filters(path, info, opts, work, stop)
    if is_cut:
        notes.insert(0, f"{_clock(start)} to {_clock(end)}")
    edited = bool(notes)

    if video.into in ("gif", "webp", "jxl"):
        made = _animation(path, span, chain, info, size, opts, seconds, work, progress, stop)
        return made, "." + video.into, ", ".join([f"Animated {video.into.upper()}", *notes])

    if opts.mode == "lossless" and not video.into:
        if len(notes) > int(is_cut) or not is_cut:
            return None, "", ("Videos can't be cropped, turned or resized without loss. Pick another mode." if edited else
                              "Left alone: videos are compressed already. Pick another mode to make them smaller.")
        # Nothing is encoded again, so it can only start on a complete picture.
        sound = ["-an"] if video.audio == "mute" else ["-map", "0:a?"]
        made = work / f"made{container if container == '.mkv' else path.suffix.lower()}"
        _run([*span, "-i", path, "-map", f"0:{info.picture}", *sound, *(["-map", "0:s?"] if container == ".mkv" else []),
              "-c", "copy", "-avoid_negative_ts", "make_zero", *meta, made.name], work, seconds, progress, stop)
        return made, made.suffix, f"Cut without loss at the nearest key frame, {notes[0]}"

    encoder = _Encoder(opts, info)
    budget = opts.target_bytes if opts.mode == "target" else 0
    if budget and info.size <= budget and not edited and not video.into:
        return None, "", "Already below the target"
    sound, sound_bps = _sound(info, video, container, budget * 8 / seconds if budget else 0)
    subtitles = ["-map", "0:s?", "-c:s", "copy"] if container == ".mkv" and not is_cut else ["-sn"]
    made = work / f"made{container}"
    head = [*span, "-i", path, "-map", f"0:{info.picture}"]
    tail = [*sound, *subtitles, "-map_chapters", "-1" if is_cut else "0", *meta]

    judge = _can_judge(_tool("ffmpeg"))
    if budget:
        sample = None
        if judge:
            count, each = (3, 1.5) if seconds > 20 else (2, 1.5) if seconds > 5 else (1, min(3.0, seconds))
            sample = *_pieces(count, each, path, start, seconds, chain), count * each
        how = _fit(encoder, head, chain, tail, sound_bps, info, size, seconds, budget, sample, made, work, progress, stop)
    else:
        if opts.mode == "quality" or opts.mode == "lossless":           # lossless: a GIF that becomes a video
            best, worst = _CRF[encoder.codec][2:]
            quality = opts.quality if opts.mode == "quality" else 95
            crf = round(worst - (worst - best) * quality / 100)
            how = f"{CODECS[encoder.codec]} quality {quality}"
        else:
            wanted, tries = _VMAF[opts.look], {}
            whole = seconds <= _pixels_of_a_try / (size[0] * size[1] * info.fps)
            search = _Search(encoder, wanted)
            if judge and encoder.name in _PRESETS and seconds > 4:      # a quick look at where to start
                names = {crf: f"try{crf}.mkv" for crf in search.first_look()}
                quick = "medium" if encoder.name == "libx264" else None
                with contextlib.suppress(VideoError):
                    scores = _judge(*_pieces(3, 0.7, path, start, seconds, chain),
                                    [([], encoder.args(crf=crf, preset=quick), name) for crf, name in names.items()], size, work, 2, stop=stop)
                    search.learn(dict(zip(names, scores)))
                for name in names.values():
                    (work / name).unlink(missing_ok=True)
            progress(0.05)

            def lossless():
                """What the tries are compared with, when that isn't the video itself."""
                if not (work / "sample.mkv").exists():
                    inputs, picture = _pieces(*((1, seconds) if whole else (6, 1.5)), path, start, seconds, chain)
                    _run([*inputs, "-filter_complex", picture, "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0",
                          "sample.mkv"], work, stop=stop)
                return "sample.mkv"

            def attempt(crf):
                """A short video is made as a whole each time, so the best try is the result."""
                nonlocal judge
                n, score = len(tries), None
                name = f"try{n}{container}"
                how = [*encoder.args(crf=crf), *tail] if whole else [*encoder.args(crf=crf), "-an"]

                def share(done):
                    progress(min(0.95, 0.05 + (n + done) / 3.3))

                if judge:
                    source = [*span, "-i", path] if whole else ["-i", lossless()]
                    picture = f"[0:{info.picture}]{','.join(chain) or 'null'}[v]" if whole else "[0:v]null[v]"
                    try:
                        score, = _judge(source, picture, [([], how, name)], size, work, 3, seconds if whole else 9, share, stop)
                    except VideoError as e:                 # most likely the memory: one thing after the other then
                        logger.info("couldn't encode and score at once: %s", e)
                        judge = False
                if score is None:
                    source = [*head, *_video_filter(chain)] if whole else ["-i", lossless()]
                    _run([*source, *how, name], work, seconds if whole else 9, share, stop)
                    score = _measure(name, lossless() if chain or is_cut or not whole else path, work, stop, 3)
                tries[crf] = work / name, score
                if score < wanted or not whole:         # only the best one stays on the drive
                    (work / name).unlink()
                else:
                    for other, (file, other_score) in tries.items():
                        if other_score >= wanted and other < crf:
                            file.unlink(missing_ok=True)
                return score

            crf = search.run(attempt, 5)
            (work / "sample.mkv").unlink(missing_ok=True)
            if crf is None:
                return None, "", "Already as small as it gets at this look"
            how = f"{CODECS[encoder.codec]}, looks the same (score {tries[crf][1]:.0f})"
            if whole:
                os.replace(tries[crf][0], made)
        if not made.exists():
            _run([*head, *_video_filter(chain), *encoder.args(crf=crf), *tail, made.name], work, seconds, progress, stop)
    _check(made, seconds, size if not budget else None)
    if not edited and not video.into and not opts.allow_bigger and \
            made.stat().st_size > info.size * (100 - opts.min_saving) / 100 - 1:
        return None, "", "Already as small as it gets at this quality"
    return made, container, ", ".join([how, *notes] + ([encoder.note] if encoder.note else []))


def _clock(seconds):
    minutes, rest = divmod(round(seconds, 1), 60)
    return f"{int(minutes)}:{rest:04.1f}" if rest % 1 else f"{int(minutes)}:{int(rest):02d}"


def _check(made, seconds, size=None):
    """The original may be replaced by this, so it has to be all there."""
    info = look(made)
    if abs(info.seconds - seconds) > max(1.0, seconds * 0.02) or (size and (info.width, info.height) != size):
        raise VideoError("The new video came out incomplete, so it was thrown away.")


def _best_size(encoder, sample, size, bps, work, stop):
    """How much smaller the picture should be to look best at this bit rate. That differs a
    lot from video to video, so it is tried on a few seconds. None when that isn't possible."""
    shares = [share for share in (1.0, 2 / 3, 0.5) if min(size) * share >= 96]
    names = [f"try{i}.mkv" for i in range(len(shares))]
    inputs, picture, length = sample
    # The sample's first picture weighs more than in the whole video.
    preset, more = _TRY_PRESETS.get(encoder.name, (None, 1.1))
    bps *= more
    try:
        scores = _judge(inputs, picture, [([f"scale={_even(size[0] * share)}:{_even(size[1] * share)}:flags=lanczos"] if share < 1 else [],
                                           encoder.args(bps=bps, preset=preset), name) for share, name in zip(shares, names)], size, work, 4, stop=stop)
        used = [(Path(work) / name).stat().st_size * 8 / length for name in names]
    except VideoError as e:                             # it only helps to choose, the video can do without
        logger.info("couldn't try picture sizes: %s", e)
        return None
    finally:
        for name in names:
            (Path(work) / name).unlink(missing_ok=True)
    # They never use exactly the same bits: what is missing to a perfect score grows by
    # about 0.8 (as a logarithm) when the bits are halved.
    missing = [log(101 - min(100, score)) + 0.8 * log2(max(got, 1) / bps) for score, got in zip(scores, used)]
    return shares[missing.index(min(missing))]


def _fit(encoder, head, chain, tail, sound_bps, info, size, seconds, budget, sample, made, work, progress, stop):
    room = budget * 8 * 0.98 - 60_000                   # the file's own bookkeeping
    bps = room / seconds - sound_bps
    if bps < 8_000:
        raise VideoError("The target size is too small for this video.")
    fps = min(info.fps, 60)
    # Bits for each pixel that no kind of video falls apart with. Some look better with fewer
    # bits and more pixels, but only a try can tell which. Measured on several kinds of video.
    enough = {"h264": 0.048, "h265": 0.031, "av1": 0.011}[encoder.codec]
    if encoder.name not in _PRESETS:                    # graphics cards need a bit more
        enough *= 1.25
    shrink = (bps / (size[0] * size[1] * fps * enough)) ** 0.5
    how = f"{CODECS[encoder.codec]} to fit"
    if sample and encoder.effort and 0.45 < shrink < 1.05:        # too close to call without a try
        shrink = _best_size(encoder, sample, size, bps, work, stop) or shrink
    if shrink < 0.95:
        shrink = max(shrink, min(1.0, 96 / min(size)))
        small = _even(size[0] * shrink), _even(size[1] * shrink)
        chain = [*chain, f"scale={small[0]}:{small[1]}:flags=lanczos,setsar=1"]
        how += f", {small[0]}x{small[1]}"
    bps = min(bps, max(info.video_bps * 1.5, 50_000)) if info.video_bps else bps
    looks, best = _video_filter(chain), made.with_name(f"best{made.suffix}")
    if encoder.name == "libsvtav1":                     # spends about this much too much, mostly at the start
        bps /= 1 + 1.8 / seconds
    for attempt in range(5):
        share = progress if attempt == 0 else lambda _share: None
        if encoder.two_passes:
            if attempt == 0:
                _run([*head, *looks, *encoder.args(bps=bps, step=1), "-an", "-sn", "-f", "null", "-"], work, seconds,
                     lambda s: share(s * 0.4), stop)
            _run([*head, *looks, *encoder.args(bps=bps, step=2), *tail, made.name], work, seconds, lambda s: share(0.4 + s * 0.6), stop)
        else:
            _run([*head, *looks, *encoder.args(bps=bps), *tail, made.name], work, seconds, share, stop)
        got = made.stat().st_size
        if got <= budget:
            os.replace(made, best)
            if encoder.two_passes or got > budget * 0.9 or attempt or bps > info.video_bps > 0:
                break
            bps *= budget / got * 0.97                  # there is room left: once more, a bit larger
        elif best.exists():
            break
        else:
            bps *= min(0.95, budget / got * 0.96)
    if best.exists():
        os.replace(best, made)
        return how
    raise VideoError("The target size is too small for this video.")


def _animation(path, span, chain, info, size, opts, seconds, work, progress, stop):
    """A GIF, WebP or JPEG XL that moves."""
    kind = opts.video.into
    if kind == "jxl" and not _has("encoders", "libjxl_anim"):
        raise VideoError("This ffmpeg can't make animated JPEG XL.")
    if info.fps > 50.5 and not opts.video.fps:          # GIFs can't be faster, and few programs show it
        chain = [*chain, "fps=50"]
    made = work / f"made.{kind}"
    budget = opts.target_bytes if opts.mode == "target" else 0
    quality = {"quality": opts.quality, "visual": 88, "lossless": 95}.get(opts.mode, 80)
    scale = 1.0
    for _attempt in range(9):
        looks = list(chain)
        if scale < 1:
            looks.append(f"scale={_even(size[0] * scale)}:{_even(size[1] * scale)}:flags=lanczos")
        if kind == "gif":
            colours = "[p]palettegen=stats_mode=diff[q];[v][q]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle"
            encode = ["-filter_complex", f"[0:{info.picture}]{','.join([*looks, 'split'])}[p][v];{colours}", "-loop", "0"]
        elif kind == "webp":
            encode = ["-map", f"0:{info.picture}", *_video_filter(looks), "-c:v", "libwebp_anim", "-quality", quality,
                      "-compression_level", {"fast": 2, "normal": 4, "max": 6}[opts.effort], "-loop", "0"]
        else:
            encode = ["-map", f"0:{info.picture}", *_video_filter(looks), "-c:v", "libjxl_anim", "-distance",
                      f"{max(0.3, (100 - quality) / 10):.2f}", "-f", "image2pipe"]
        _run([*span, "-i", path, *encode, "-an", "-sn", "-map_metadata", "-1", made.name], work, seconds, progress, stop)
        got = made.stat().st_size
        if not budget or got <= budget:
            return made
        if kind != "gif" and quality > 45:
            quality -= 15
        else:
            scale *= max(0.4, min(0.9, (budget / got) ** 0.5))
        if min(size) * scale < 24:
            break
    raise VideoError("The target size is too small for this animation.")


def parse_time(text) -> float:
    """"75", "1:15" or "0:01:15.5" in seconds. Raises ValueError for anything else."""
    parts = str(text).strip().split(":")
    if not 1 <= len(parts) <= 3 or any(not re.fullmatch(r"\d+(\.\d+)?", p) for p in parts):
        raise ValueError(f"not a time: {text!r} (try 75 or 1:15)")
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + float(part)
    return seconds


def times(path, count=24) -> list[float]:
    """Evenly spread moments of a video."""
    seconds = look(path).seconds
    return [round(seconds * (i + 0.5) / count, 3) for i in range(count)] if seconds > 0 else [0.0]
