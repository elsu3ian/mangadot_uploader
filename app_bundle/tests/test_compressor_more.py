"""Converting between formats, JPEGs changed without loss, metadata, and videos."""
import contextlib
import io
import math
import os
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageStat

from mangadot_app import compressor as c
from mangadot_app import compressor_jpeg as j
from mangadot_app import compressor_video as v
from mangadot_app import config as config_mod

T = Image.Transpose


def picture(size=(160, 240), mode="RGB"):
    grey = Image.radial_gradient("L").resize(size)
    im = Image.merge("RGB", (grey, grey.transpose(T.FLIP_LEFT_RIGHT).rotate(20), ImageOps.invert(grey)))
    draw = ImageDraw.Draw(im)
    for i in range(30):
        draw.ellipse((i * 37 % size[0], i * 53 % size[1], i * 37 % size[0] + 25, i * 53 % size[1] + 15), fill=(i * 8, 255 - i * 7, i * 40 % 256))
    if mode == "RGBA":
        im.putalpha(grey)
    return im.convert(mode)


def save(im, fmt, **kwargs):
    out = io.BytesIO()
    im.save(out, fmt, **kwargs)
    return out.getvalue()


def load(data):
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


def off_by(a, b):
    """The average difference of two pictures of the same size."""
    if a.size != b.size:
        raise AssertionError(f"{a.size} is not {b.size}")
    return max(ImageStat.Stat(ImageChops.difference(a.convert("RGB"), b.convert("RGB"))).mean)


class ConvertTest(unittest.TestCase):
    def test_every_format_can_become_every_other(self):
        sources = {"a.png": save(picture(mode="RGBA"), "PNG"), "a.jpg": save(picture(), "JPEG", quality=95), "a.gif": save(picture(), "GIF"),
                   "a.bmp": save(picture(), "BMP"), "a.tif": save(picture(mode="L"), "TIFF"), "a.tga": save(picture(mode="RGBA"), "TGA"),
                   "a.jp2": save(picture(), "JPEG2000"), "a.webp": save(picture(), "WEBP", lossless=True), "a.ico": save(picture((64, 64)), "ICO")}
        exact = ("png", "tiff", "tga", "dds", "qoi")
        for name, data in sources.items():
            before = c._plain(load(data))
            for fmt in [f for f in (*c.output_formats(), *c.other_formats()) if f != "jxl"]:
                with self.subTest(name=name, fmt=fmt):
                    result = c.process_image(data, name, c.Options(mode="convert", fmt=fmt, quality=95))
                    if not result.changed:      # it was that format already
                        self.assertIn(fmt, ("jpeg", "png", "webp", "avif", "gif"))
                        continue
                    if fmt in ("pdf", "eps"):
                        self.assertIn(result.data[:4], (b"%PDF", b"%!PS"))
                        continue
                    after = c._plain(load(result.data))
                    if fmt in exact:
                        self.assertEqual(after.convert("RGBA").tobytes(), before.convert("RGBA").tobytes())
                        self.assertIn("same pixels" if fmt != "png" else "Lossless", result.how)
                    elif fmt not in ("ico", "icns"):
                        self.assertEqual(after.size, before.size)
                        flat = Image.alpha_composite(Image.new("RGBA", before.size, "white"), before.convert("RGBA"))
                        shown = Image.alpha_composite(Image.new("RGBA", after.size, "white"), after.convert("RGBA"))
                        self.assertLess(off_by(flat, shown), 14 if fmt == "gif" else 5)

    def test_convert_writes_the_format_even_when_it_is_larger(self):
        data = save(picture(), "JPEG", quality=40)
        self.assertFalse(c.process_image(data, "a.jpg", c.Options(fmt="png")).changed)
        out = c.process_image(data, "a.jpg", c.Options(mode="convert", fmt="png"))
        self.assertGreater(len(out.data), len(data))
        self.assertEqual(load(out.data).convert("RGB").tobytes(), load(data).tobytes())

    def test_animations(self):
        frames = [Image.new("RGB", (40, 30), colour) for colour in ("red", "green", "blue")]
        moving = save(frames[0], "GIF", save_all=True, append_images=frames[1:], duration=[100, 200, 300], loop=0)
        for fmt in ("webp", "png"):
            made = load(c.process_image(moving, "a.gif", c.Options(mode="convert", fmt=fmt)).data)
            self.assertEqual(made.n_frames, 3, fmt)
            back = c.process_image(save_again := c.process_image(moving, "a.gif", c.Options(mode="convert", fmt=fmt)).data,
                                   f"a.{fmt}", c.Options(mode="convert", fmt="gif"))
            self.assertTrue(save_again)
            self.assertEqual(load(back.data).n_frames, 3, fmt)
        self.assertEqual(load(c.process_image(moving, "a.gif", c.Options(mode="convert", fmt="jpeg")).data).size, (40, 30))
        cropped = load(c.process_image(moving, "a.gif", c.Options(fmt="webp", crop=(0, 0, 0.5, 1))).data)
        self.assertEqual((cropped.size, cropped.n_frames), ((20, 30), 3))

    def test_a_target_size_is_kept(self):
        noisy = Image.effect_noise((400, 400), 90).convert("RGB")
        for fmt in ("jp2", "gif", "tiff"):
            out = c.process_image(save(noisy, "PNG"), "a.png", c.Options(mode="target", target_bytes=40_000, fmt=fmt))
            self.assertLessEqual(len(out.data), 40_000, fmt)

    def test_comics(self):
        with tempfile.TemporaryDirectory() as tmp:
            comic = Path(tmp) / "a.cbz"
            with zipfile.ZipFile(comic, "w") as z:
                z.writestr("1.jpg", save(picture(), "JPEG", quality=30))
            result = c.process_file(comic, c.Options(mode="convert", fmt="png"))
            self.assertGreater(result.after, result.before)     # larger, but asked for
            with zipfile.ZipFile(result.output) as z:
                self.assertEqual(z.namelist(), ["1.png"])
            self.assertIn("Comic readers", c.process_file(comic, c.Options(mode="convert", fmt="tga")).error)

    def test_a_tiff_with_several_pages_is_not_cut_short(self):
        data = save(picture(), "TIFF", save_all=True, append_images=[picture(), picture()])
        self.assertFalse(c.process_image(data, "a.tif", c.Options()).changed)
        self.assertIn("first picture only", c.process_image(data, "a.tif", c.Options(mode="convert", fmt="png")).how)

    def test_upload_copies_ignore_the_extra_formats(self):
        self.assertFalse(any(c._is_image(f"a{ext}") for ext in c.MORE_IMAGE_EXTS))


class JpegTest(unittest.TestCase):
    TURNED = {0: lambda im: im, 90: lambda im: im.transpose(T.ROTATE_270), 180: lambda im: im.transpose(T.ROTATE_180),
              270: lambda im: im.transpose(T.ROTATE_90)}

    def test_turning_and_mirroring_move_the_same_numbers(self):
        for mode, options in (("RGB", {}), ("RGB", {"progressive": True, "subsampling": 0}), ("L", {"progressive": True}),
                              ("RGB", {"subsampling": 1, "restart_marker_blocks": 3})):
            data = save(picture(mode=mode), "JPEG", quality=88, **options)
            before = load(data)
            self.assertEqual(off_by(load(j.transform(data)[0]), before), 0)
            for degrees, steps in j.TURN.items():
                with self.subTest(mode=mode, degrees=degrees, **options):
                    made, right, bottom = j.transform(data, steps=(*steps, j.MIRROR))
                    self.assertEqual((right, bottom), (0, 0))
                    self.assertLess(off_by(load(made), self.TURNED[degrees](before).transpose(T.FLIP_LEFT_RIGHT)), 2.5)
                    back = j.transform(made, steps=(j.MIRROR, *j.TURN[-degrees % 360]))[0]
                    self.assertEqual(off_by(load(back), before), 0)

    def test_every_exif_orientation(self):
        for orientation in range(1, 9):
            exif = Image.Exif()
            exif[274] = orientation
            data = save(picture(), "JPEG", quality=90, exif=exif.tobytes())
            upright = ImageOps.exif_transpose(load(data))
            self.assertLess(off_by(load(j.transform(data, orientation)[0]), upright), 2.5, orientation)
            made = c.process_image(data, "a.jpg", c.Options(fmt="keep", rotate=90, metadata="keep"))
            self.assertIn("Lossless JPEG", made.how)
            self.assertEqual(load(made.data).getexif().get(274, 1), 1)
            self.assertLess(off_by(load(made.data), self.TURNED[90](upright)), 2.5, orientation)

    def test_crops_start_on_the_block_grid(self):
        data = save(picture(), "JPEG", quality=90, subsampling=0)
        made = c.process_image(data, "a.jpg", c.Options(fmt="keep", crop=(21, 34, 120, 200)))
        self.assertEqual(load(made.data).size, (120 - 16, 200 - 32))
        self.assertLess(off_by(load(made.data), load(data).crop((16, 32, 120, 200))), 1)
        exact = c.process_image(data, "a.jpg", c.Options(fmt="keep", mode="quality", quality=95, crop=(21, 34, 120, 200), exact_crop=True))
        self.assertEqual(load(exact.data).size, (99, 166))
        odd = c.process_image(save(picture((163, 240)), "JPEG", subsampling=0), "a.jpg", c.Options(fmt="keep", mirror=True))
        self.assertEqual(load(odd.data).size, (160, 240))
        self.assertIn("3 px of its width cut off", odd.how)

    def test_damaged_files_are_refused(self):
        data = save(picture(), "JPEG", progressive=True)
        for i in range(60):
            broken = bytearray(data[:len(data) - i * 40] if i % 2 else data)
            broken[(i * 7919) % (len(broken) - 2) + 2] ^= 1 << i % 8
            with contextlib.suppress(j.Unsupported, KeyError, IndexError, ValueError, OverflowError):
                j.transform(bytes(broken))


class LookTest(unittest.TestCase):
    def test_almost_lossless_stays_within_its_limit(self):
        page = Image.effect_noise((300, 300), 12)
        plain = c.process_image(save(page, "PNG"), "a.png", c.Options(fmt="webp"))
        for off in (1, 2, 4):
            out = c.process_image(save(page, "PNG"), "a.png", c.Options(fmt="webp", near_lossless=off))
            self.assertIn("Almost lossless", out.how)
            self.assertLess(len(out.data), len(plain.data))
            most = max(high for _low, high in ImageChops.difference(page.convert("RGB"), load(out.data).convert("RGB")).getextrema())
            self.assertTrue(0 < most <= off, (off, most))

    def test_the_levels_of_looking_the_same(self):
        page = picture((900, 1300))
        sizes = [len(c.process_image(save(page, "PNG"), "a.png", c.Options(mode="visual", fmt="webp", look=look, effort="fast")).data)
                 for look in ("closest", "normal", "smaller")]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertLess(sizes[2], sizes[0])

    def test_coloured_letters_stay_sharper(self):
        page = Image.new("RGB", (800, 800), (40, 60, 200))
        draw = ImageDraw.Draw(page)
        for y in range(0, 800, 11):
            draw.line((0, y, 800, y + 300), fill=((200, 40, 40), (30, 130, 40), (150, 60, 150))[y // 11 % 3])
        page = ImageChops.add(page, Image.effect_noise(page.size, 40).point(lambda v: v // 8).convert("RGB"))     # or lossless wins
        made = [c.process_image(save(page, "PNG"), "a.png", c.Options(mode="quality", fmt="webp", sharp_colour=on)).data for on in (True, False)]
        scores = [c.similarity(page, load(data).convert("RGB")) for data in made]
        self.assertGreater(scores[0], scores[1] + 0.3)
        self.assertLess(len(made[0]), len(made[1]) * 1.1)

    def test_line_up(self):
        page = picture((640, 900))
        a, b = c.line_up(page, page.resize((320, 450)))
        self.assertEqual(a.size, b.size)
        part = page.crop((101, 203, 501, 703))
        for first, second in ((page, part), (part, page)):
            a, b = c.line_up(first, second)
            self.assertEqual(off_by(a, b), 0)
        self.assertIsNone(c.line_up(page, Image.new("RGB", (100, 700), "white")))


class MetadataTest(unittest.TestCase):
    def test_only_the_place_is_removed(self):
        exif = Image.Exif()
        exif[271] = "Maker"
        exif.get_ifd(0x8825).update({1: "N", 2: (12.0, 34.0, 56.0), 3: "E", 4: (1.0, 2.0, 3.0)})
        for fmt, name in (("JPEG", "a.jpg"), ("PNG", "a.png"), ("WEBP", "a.webp")):
            data = save(picture(), fmt, exif=exif.tobytes(), **({"lossless": True} if fmt == "WEBP" else {}))
            for out_fmt in ("keep", "webp"):
                for kind, maker, place in (("keep", "Maker", True), ("no-location", "Maker", False), ("none", None, False)):
                    with self.subTest(fmt=fmt, out=out_fmt, kind=kind):
                        out = c.process_image(data, name, c.Options(fmt=out_fmt, metadata=kind, mode="convert"))
                        if not out.changed:
                            continue
                        found = load(out.data).getexif()
                        self.assertEqual(found.get(271), maker)
                        self.assertEqual(2 in found.get_ifd(0x8825), place)

    def test_places_in_xmp(self):
        xmp = b'http://ns.adobe.com/xap/1.0/\0<x exif:GPSLatitude="12,34N" photoshop:City="Dhaka" dc:title="Kept"/>'
        data = save(picture(), "JPEG")
        data = data[:2] + b"\xff\xe1" + (len(xmp) + 2).to_bytes(2, "big") + xmp + data[2:]
        clean = c._without_location(data)
        self.assertEqual(len(clean), len(data))
        self.assertNotIn(b"12,34N", clean)
        self.assertNotIn(b"Dhaka", clean)
        self.assertIn(b"Kept", clean)
        self.assertEqual(off_by(load(clean), load(data)), 0)


class FilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_subfolders_are_kept(self):
        for name in ("one/a.png", "one/two/a.png"):
            (self.tmp / "in" / name).parent.mkdir(parents=True, exist_ok=True)
            (self.tmp / "in" / name).write_bytes(save(picture(), "BMP"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(c.main([str(self.tmp / "in"), "--convert", "tiff", "--out", str(self.tmp / "out"), "--jobs", "2"]), 0)
        self.addCleanup(c.set_images_at_once, 0)
        made = sorted(p.relative_to(self.tmp / "out").as_posix() for p in (self.tmp / "out").rglob("*.tiff"))
        self.assertEqual(made, ["one/a.tiff", "one/two/a.tiff"])

    def test_convert_with_a_quality(self):
        page = self.tmp / "a.png"
        page.write_bytes(save(picture((600, 800)), "PNG"))
        sizes = []
        for more in ([], ["--quality", "40"]):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(c.main([str(page), "--convert", "jp2", "--out", str(self.tmp / f"out{len(more)}"), *more]), 0)
            sizes.append((self.tmp / f"out{len(more)}" / "a.jp2").stat().st_size)
        self.assertLess(sizes[1], sizes[0] / 2)

    def test_a_video_without_ffmpeg_says_what_to_do(self):
        film = self.tmp / "a.mp4"
        film.write_bytes(b"x" * 100)
        with patch.object(v, "_tool", lambda name: None):
            self.assertIn("ffmpeg", c.process_file(film, c.Options(mode="visual"), self.tmp / "out").error)
            self.assertEqual(c.find_files([self.tmp]), [])
            self.assertEqual(c.find_files([film]), [film])
        self.assertFalse((self.tmp / "out").exists())

    def test_times(self):
        self.assertEqual([v.parse_time(t) for t in ("75", "1:15", "0:01:15.5")], [75, 75, 75.5])
        for wrong in ("", "x", "1:2:3:4", "-5"):
            self.assertRaises(ValueError, v.parse_time, wrong)
        self.assertEqual(c._time_span("5-21.5"), (5, 21.5))


class VideoSearchTest(unittest.TestCase):
    """The search for the right quality, on scores that were measured on real encodes."""
    CURVES = {"easy": ((26, 99.9), (46, 97)), "steep": ((26, 99.9), (33.5, 98.61), (37.5, 87.17), (38, 85.1)),
              "noisy": ((19, 94.7), (26, 85.7), (36, 59.7)), "flat": ((26, 95.6), (36, 82.5)), "hopeless": ((12, 90), (30, 60))}

    @staticmethod
    def score(points, crf):
        a, b = next(((a, b) for a, b in zip(points, points[1:]) if crf <= b[0]), points[-2:])
        low, high = (math.log(101 - s) for _crf, s in (a, b))
        return max(0.0, min(100.0, 101 - math.exp(low + (high - low) * (crf - a[0]) / (b[0] - a[0]))))

    def test_it_finds_the_best_setting_in_a_few_tries(self):
        for encoder in (SimpleNamespace(name="libx264", codec="h264"), SimpleNamespace(name="libsvtav1", codec="av1")):
            for name, points in self.CURVES.items():
                for wanted in v._VMAF.values():
                    with self.subTest(encoder=encoder.name, name=name, wanted=wanted):
                        search = v._Search(encoder, wanted)
                        search.learn({crf: self.score(points, crf) - 0.6        # the sample is a bit off
                                      for crf in search.first_look()})
                        found = search.run(lambda crf: self.score(points, crf), 5)
                        every = [low + i * search.step for low in (search.low,) for i in range(int((search.high - low) / search.step) + 1)]
                        self.assertEqual(found, max((crf for crf in every if self.score(points, crf) >= wanted), default=None))
                        self.assertLessEqual(len(search.tried), 3)

    def test_the_size_that_looks_best(self):
        encoder = SimpleNamespace(name="h264_nvenc", args=lambda bps, preset: ["-b:v", bps])
        for scores, sizes, wanted in (((82, 85, 84), (1000, 1000, 1000), 2 / 3), ((95, 85, 84), (1000, 1000, 1000), 1.0),
                                      ((86, 85, 80), (2000, 1000, 1000), 2 / 3)):       # the first one used twice the bits
            with self.subTest(scores=scores), tempfile.TemporaryDirectory() as work:
                def judge(_inputs, _picture, tries, *_rest, work=work, sizes=sizes, scores=scores, **_kw):
                    for (_looks, _how, name), size in zip(tries, sizes):
                        (Path(work) / name).write_bytes(bytes(size))
                    return list(scores)
                with patch.object(v, "_judge", judge):
                    self.assertEqual(v._best_size(encoder, ([], "", 4.0), (1280, 720), 2000, work, None), wanted)
                self.assertEqual(list(Path(work).iterdir()), [])

    def test_a_video_without_a_size_trial_still_gets_made(self):
        def judge(*_args, **_kw):
            raise v._NoMemory("full")
        encoder = SimpleNamespace(name="libx264", args=lambda bps, preset: [])
        with tempfile.TemporaryDirectory() as work, patch.object(v, "_judge", judge):
            self.assertIsNone(v._best_size(encoder, ([], "", 4.0), (1280, 720), 2000, work, None))

    def test_it_tries_again_with_less_memory(self):
        calls = []

        def once(args, *_rest):
            calls.append(args)
            if len(calls) == 1:
                raise v._NoMemory("full")
            return "fine"
        with patch.object(v, "_run_once", once):
            self.assertEqual(v._run(["-i", "a", "b.mp4"], "."), "fine")
        self.assertEqual(calls[1], ["-threads", "1", "-i", "a", "-threads", "3", "b.mp4"])


@unittest.skipUnless(v.available(), "needs ffmpeg")
class VideoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls.folder.name)
        cls.film = cls.tmp / "film.mp4"
        subprocess.run([v._tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=20,noise=alls=12:allf=t",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "3", "-c:v", "libx264", "-crf", "8", "-g", "20", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-metadata", "title=Kept", "-metadata", "location=+12.3+45.6/", str(cls.film)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def make(self, source=None, **options):
        result = c.process_file(source or self.film, c.Options(effort="fast", **options), self.tmp / "out")
        self.assertEqual(result.error, "")
        self.assertEqual([p.name for p in (self.tmp / "out").glob(".*")], [])
        return result

    def test_quality_and_look(self):
        for options in ({"mode": "quality", "quality": 70}, {"mode": "visual"}):
            result = self.make(**options)
            info = v.look(result.output)
            self.assertLess(result.after, result.before)
            self.assertEqual((info.width, info.height, info.audio), (320, 240, ["aac"]))
            self.assertAlmostEqual(info.seconds, 3, delta=0.2)

    def test_a_target_size_is_kept(self):
        for codec in ("h264", "h265", "av1"):
            if v._has("encoders", v._CPU[codec]):
                result = self.make(mode="target", target_bytes=120_000, video=c.VideoOptions(codec=codec))
                self.assertLessEqual(result.output.stat().st_size, 120_000)
        self.assertIn("too small", c.process_file(self.film, c.Options(mode="target", target_bytes=2000), self.tmp / "out").error)

    def test_a_target_size_with_a_trial(self):
        """A picture size is tried, and without a trial the picture shrinks to be safe."""
        for judge in (v._can_judge(v._tool("ffmpeg")), False):
            with self.subTest(judge=judge), patch.object(v, "_can_judge", lambda _exe, judge=judge: judge), \
                    patch.object(v, "_judge", wraps=v._judge) as tried:
                result = c.process_file(self.film, c.Options(mode="target", target_bytes=32_000), self.tmp / "out")
                self.assertEqual(result.error, "")
                self.assertLessEqual(result.output.stat().st_size, 32_000)
                self.assertAlmostEqual(v.look(result.output).seconds, 3, delta=0.2)
                self.assertEqual(tried.call_count, int(judge))
                if not judge:
                    self.assertLess(v.look(result.output).width, 320)

    @unittest.skipUnless(v.available() and v._can_judge(v._tool("ffmpeg")), "needs ffmpeg 7 with VMAF")
    def test_scores_from_one_run_are_the_same(self):
        with tempfile.TemporaryDirectory() as work:
            how = ["-c:v", "libx264", "-preset", "veryfast", "-crf"]
            scores = v._judge(["-i", self.film], "[0:v]null[v]", [([], [*how, crf, "-an"], f"{crf}.mkv") for crf in (18, 34, 26)],
                              (320, 240), work, 1)
            self.assertGreater(scores[0], scores[2])
            self.assertGreater(scores[2], scores[1])
            for crf, score in zip((18, 34, 26), scores):
                self.assertAlmostEqual(v._measure(f"{crf}.mkv", self.film, work, None), score, delta=0.05)

    def test_look_without_judging_in_one_run(self):
        with patch.object(v, "_can_judge", lambda _exe: False):
            for options in ({}, {"video": c.VideoOptions(start=0.5, end=2.5)}):
                result = self.make(mode="visual", **options)
                self.assertIn("looks the same", result.how)

    def test_edits_and_sound(self):
        result = self.make(mode="quality", crop=(0, 0, 0.5, 1), rotate=90, video=c.VideoOptions(start=1, end=2, audio="mute"))
        info = v.look(result.output)
        self.assertEqual((info.width, info.height, info.audio), (240, 160, []))
        self.assertAlmostEqual(info.seconds, 1, delta=0.15)

    def test_a_lossless_cut_and_lossless_alone(self):
        self.assertIsNone(self.make().output)
        cut = self.make(video=c.VideoOptions(start=1, end=2))
        self.assertIn("without loss", cut.how)
        self.assertLess(v.look(cut.output).seconds, 2.2)

    def test_animations_and_back(self):
        gif = self.make(mode="quality", video=c.VideoOptions(into="gif", end=1, fps=5, width=100)).output
        self.assertEqual((load(gif.read_bytes()).n_frames, load(gif.read_bytes()).size), (5, (100, 74)))
        film = self.make(gif, mode="quality", video=c.VideoOptions(into="mp4")).output
        self.assertEqual(film.suffix, ".mp4")

    def test_metadata(self):
        def tags(kind):
            made = self.make(mode="quality", metadata=kind).output
            return subprocess.run([v._tool("ffprobe"), "-v", "error", "-show_format", str(made)], capture_output=True, text=True).stdout
        self.assertNotIn("Kept", tags("none"))
        self.assertIn("Kept", tags("no-location"))
        self.assertNotIn("+12.3", tags("no-location"))

    def test_pictures_of_a_video(self):
        moments = c.list_pages(self.film)
        self.assertGreater(len(moments), 5)
        self.assertEqual(c.load_page(self.film, moments[2])[0].size, (320, 240))
        self.assertEqual(c.thumbnail(self.film, 40).size, (40, 30))
        self.assertEqual(load(c.save_frame(self.film, 1.5, self.tmp / "frames").read_bytes()).size, (320, 240))

    def test_stopping(self):
        with self.assertRaises(c.Stopped):
            calls = iter([False, False, False])
            c.process_file(self.film, c.Options(mode="visual", effort="max"), self.tmp / "stopped", stop=lambda: next(calls, True))
        self.assertFalse((self.tmp / "stopped").exists())

    def test_converting(self):
        self.assertEqual(self.make(mode="convert", fmt="gif", video=c.VideoOptions(end=1, fps=5)).output.suffix, ".gif")
        self.assertIn("Left alone", self.make(mode="convert", fmt="png").how)

    def test_replacing(self):
        copy = self.tmp / "copy.mp4"
        copy.write_bytes(self.film.read_bytes())
        with patch.object(c, "recycle", lambda path: os.unlink(path)):
            result = c.process_file(copy, c.Options(mode="quality", quality=50, effort="fast"), replace_original=True)
        self.assertEqual((result.output, result.error), (copy, ""))
        self.assertLess(copy.stat().st_size, self.film.stat().st_size)


class WindowTest(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name, value in (("CACHE_DIR", self.tmp / "cache"), ("CONFIG_PATH", self.tmp / "cache" / "config.json")):
            p = patch.object(config_mod, name, value)
            p.start()
            self.addCleanup(p.stop)

    def _file(self, name, data):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _run(self, window):
        window._start()
        deadline = time.monotonic() + 40
        while window.is_running() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertFalse(window.is_running())

    def test_converting_offers_every_format_and_keeps_subfolders(self):
        from mangadot_app.gui.compressor_window import CompressorWindow
        self._file("in/one/a.png", save(picture(), "PNG"))
        self._file("in/b.jpg", save(picture(), "JPEG"))
        window = CompressorWindow([self.tmp / "in"])
        self.assertEqual(window.format_combo.findData("tga"), -1)
        window.set_mode("convert")
        self.assertEqual(window.start_button.text(), "Convert")
        self.assertEqual(window.format_combo.findData("best"), -1)
        window.format_combo.setCurrentIndex(window.format_combo.findData("tga"))
        window._set_out_dir(str(self.tmp / "out"))
        self._run(window)
        made = sorted(p.relative_to(self.tmp / "out").as_posix() for p in (self.tmp / "out").rglob("*.*"))
        self.assertEqual(made, ["b.tga", "one/a.tga"])
        window.close()
        again = CompressorWindow()
        self.assertEqual((again.mode(), again.options().fmt), ("convert", "tga"))
        again.close()

    def test_opens_in_the_middle_of_the_screen(self):
        from mangadot_app.gui.compressor_window import CompressorWindow
        window = CompressorWindow()
        room, place = window.screen().availableGeometry(), window.geometry()
        self.assertTrue(room.contains(place))
        self.assertLessEqual(abs(place.center().x() - room.center().x()), 1)
        self.assertLessEqual(abs(place.center().y() - room.center().y()), 20)       # the title bar counts too
        window.close()

    def test_every_option_is_on_a_page_that_shows_and_resets_it(self):
        from mangadot_app.gui import compressor_window as cw
        window = cw.CompressorWindow()
        self.assertEqual(sorted(key for keys in cw._PAGE_OPTIONS for key in keys), sorted(window._controls()))
        titles = lambda: [button.text() for button in window.pages._group.buttons()]
        self.assertEqual(titles(), list(cw._PAGES))
        window.width_spin.setValue(900)
        window.trim_check.setChecked(True)
        window.gpu_check.setChecked(True)
        self.assertEqual(titles(), ["Compress", "Picture •", "Video •", "More"])
        window.close()
        again = cw.CompressorWindow()               # marked from the start, so a saved option isn't missed
        titles = lambda: [button.text() for button in again.pages._group.buttons()]
        self.assertEqual(titles(), ["Compress", "Picture •", "Video •", "More"])
        again.pages._resets[1].click()
        self.assertEqual((again.width_spin.value(), again.trim_check.isChecked(), again.gpu_check.isChecked()), (0, False, True))
        self.assertEqual(titles(), ["Compress", "Picture", "Video •", "More"])
        again.set_mode("convert")                   # "Best" is not a choice there, which is no change of the user's
        self.assertEqual(titles()[0], "Compress")
        again.close()

    def test_every_option_reaches_the_engine_and_is_remembered(self):
        from mangadot_app.gui.compressor_window import CompressorWindow
        window = CompressorWindow()
        for combo, value in ((window.look_combo, "closest"), (window.nearly_combo, 2), (window.smart_combo, "strong"),
                             (window.metadata_combo, "no-location"), (window.codec_combo, "av1"), (window.audio_combo, "mono"),
                             (window.into_combo, "gif")):
            combo.setCurrentIndex(combo.findData(value))
        for check in (window.exact_check, window.rgb_check, window.gpu_check, window.screen_check, window.tracks_check, window.opus_check):
            check.setChecked(True)
        window.sharp_check.setChecked(False)
        for spin, value in ((window.jobs_spin, 2), (window.kbps_spin, 96), (window.fps_spin, 12), (window.film_width_spin, 480)):
            spin.setValue(value)
        wanted = window.options()
        self.assertEqual((wanted.look, wanted.near_lossless, wanted.smart_resize, wanted.metadata, wanted.exact_crop, wanted.keep_rgb,
                          wanted.sharp_colour), ("closest", 2, "strong", "no-location", True, True, False))
        self.assertEqual(wanted.video, c.VideoOptions(codec="av1", gpu=True, screen=True, audio="mono", audio_kbps=96, all_tracks=True,
                                                      opus=True, into="gif", fps=12, width=480))
        window.close()
        again = CompressorWindow()
        self.assertEqual((again.options(), again.jobs_spin.value()), (wanted, 2))
        again.close()

    def test_settings_of_the_version_before(self):
        from mangadot_app.gui import compressor_window as cw
        config_mod.remember_setting_force(cw._CONFIG_KEY, {"mode": "quality", "smart": True, "metadata": True})
        window = cw.CompressorWindow()
        self.assertEqual((window.options().smart_resize, window.options().metadata), ("balanced", "keep"))
        window.close()

    def test_moving_to_the_top_keeps_results_with_their_files(self):
        from mangadot_app.gui.compressor_window import CompressorWindow
        window = CompressorWindow([self._file(f"{n}.bmp", save(picture((40 + 9 * i, 50)), "BMP")) for i, n in enumerate("abc")])
        self._run(window)
        window.table.selectRow(2)
        window._move_up()
        self.assertEqual([p.stem for p in window._files], ["c", "a", "b"])
        self.assertTrue(all(window._results[row].source == path for row, path in enumerate(window._files)))
        window.close()

    def test_side_by_side(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from mangadot_app.gui.compressor_dialogs import CompareDialog
        self.addCleanup(setattr, CompareDialog, "layout_used", "line")
        before = self._file("a.png", save(Image.new("RGB", (1500, 1000), "red"), "PNG"))
        after = self._file("a.tga", save(Image.new("RGB", (1500, 1000), "blue"), "TGA"))
        dialog = CompareDialog(SimpleNamespace(source=before, output=after))
        dialog.show()
        self.assertIn("PNG", dialog.info.text())
        self.assertIn("TGA", dialog.info.text())
        view = dialog.view

        def colours():
            shot, middle = view.grab().toImage(), view.height() // 2
            return [shot.pixelColor(int(shot.width() * x), middle).name() for x in (0.3, 0.49, 0.51, 0.7)]
        self.assertEqual(colours()[0::3], ["#ff0000", "#0000ff"])
        QTest.keyClick(dialog, Qt.Key_S)
        self.assertEqual(CompareDialog.layout_used, "beside")
        half = (view.width() - 6) / 2
        self.assertEqual([room.width() for _image, room in view._places()], [half, half])
        self.assertEqual(colours()[0::3], ["#ff0000", "#0000ff"])
        dialog.close()
        turned = self._file("b.png", save(picture((200, 300)), "PNG"))
        other = CompareDialog(SimpleNamespace(source=before, output=turned))
        self.assertFalse(other.layout_toggle.isEnabled())           # no line between two that don't match
        self.assertTrue(other.view._beside)
        other.close()

    @unittest.skipUnless(v.available(), "needs ffmpeg")
    def test_trim_and_compare_a_video(self):
        from mangadot_app.gui.compressor_dialogs import CompareDialog, TrimDialog, clock
        from mangadot_app.gui.compressor_window import CompressorWindow
        self.assertEqual([clock(s) for s in (0, 75.5, 3601)], ["0:00", "1:15.5", "1:00:01"])
        film = self.tmp / "film.mp4"
        subprocess.run([v._tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=10", "-t", "4",
                        "-c:v", "libx264", "-crf", "5", "-pix_fmt", "yuv420p", str(film)], check=True)
        window = CompressorWindow([film])
        window.table.selectRow(0)
        self.assertTrue(window.cut_button.isEnabled())
        dialog = TrimDialog(film, (0.0, 0.0), window)
        self.assertEqual(dialog.span(), (0.0, 0.0))
        dialog.start_edit.setText("0:01")
        dialog.end_edit.setText("3")
        self.assertEqual(dialog.span(), (1.0, 3.0))
        dialog.slider.setValue(150)
        dialog._save_frame()
        self.assertTrue((self.tmp / "film 1.50s.png").is_file())
        window.set_span([0], dialog.span())
        dialog.end_edit.setText("0:00.5")
        self.assertIsNone(dialog.span())
        self.assertFalse(dialog.done_button.isEnabled())
        dialog.close()
        window.set_mode("quality")
        self._run(window)
        result = window._results[0]
        self.assertEqual(result.error, "")
        self.assertAlmostEqual(v.look(result.output).seconds, 2, delta=0.2)
        compare = CompareDialog(result, window)
        self.assertGreater(float(compare.info.text().split("% alike")[0].rsplit(" ", 1)[1]), 80)     # the same moment of both
        compare.close()
        window.close()


if __name__ == "__main__":
    unittest.main()
