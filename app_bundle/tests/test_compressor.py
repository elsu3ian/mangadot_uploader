"""The image compressor, and MangaDot's compression on every upload.

Uploads go to a small TUS server on localhost; nothing reaches mangadot.net.
"""
import base64
import contextlib
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import requests
from PIL import Image, ImageDraw, ImageFilter

APP_BUNDLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_BUNDLE))
sys.path.insert(1, str(APP_BUNDLE.parent))

from mangadot_app import compressor as c
from mangadot_app import config as config_mod
from mangadot_app import uploader
try:
    import mangadot as cli_mod
except ImportError:
    cli_mod = None


def setUpModule():
    """Files that get replaced go to a folder here, not to the real Recycle Bin."""
    bin_folder = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(bin_folder.cleanup)
    fake = patch.object(c, "recycle", side_effect=lambda path: os.replace(path, Path(bin_folder.name, os.urandom(8).hex())))
    fake.start()
    unittest.addModuleCleanup(fake.stop)


def save(im, fmt, **kwargs):
    out = io.BytesIO()
    im.save(out, fmt, **kwargs)
    return out.getvalue()


def load(data):
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


def pixels(data):
    im = load(data)
    return im.size, im.convert("RGBA").tobytes()


def bw_page(size=(240, 320)):
    im = Image.new("L", size, 255)
    draw = ImageDraw.Draw(im)
    rng = random.Random(1)
    for _ in range(60):
        draw.line([(rng.randrange(size[0]), rng.randrange(size[1])) for _ in range(2)], fill=0, width=2)
    return im.filter(ImageFilter.SMOOTH)


def colour_page(size=(240, 320)):
    noise = Image.effect_noise(size, 12)
    ramp = Image.linear_gradient("L").resize(size)
    return Image.merge("RGB", (ramp, noise, ramp.transpose(Image.Transpose.ROTATE_180)))


def gif(frames=3):
    ims = [Image.new("RGB", (40, 40), (60 * i, 20, 200)) for i in range(frames)]
    return save(ims[0], "GIF", save_all=True, append_images=ims[1:], duration=[100, 200, 300][:frames], loop=0)


def animated_webp():
    ims = [Image.new("RGB", (40, 40), (60 * i, 20, 200)) for i in range(3)]
    return save(ims[0], "WEBP", save_all=True, append_images=ims[1:], duration=100, lossless=True)


def make_zip(path, entries):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return Path(path)


def read_zip(source):
    with zipfile.ZipFile(source) as z:
        return {i.filename: z.read(i) for i in z.infolist()}


needs_7zip = unittest.skipUnless(c.has_7zip(), "7-Zip is not installed")


def make_7z(path, entries):
    with tempfile.TemporaryDirectory() as tmp:
        for name, data in entries.items():
            file = Path(tmp, name)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        subprocess.run([c._find_7z(), "a", "-t7z", "-mx1", str(path), "."], cwd=tmp, check=True, capture_output=True)
    return Path(path)


class MangaDotPageTest(unittest.TestCase):
    def test_black_and_white_becomes_lossless_webp(self):
        data = save(bw_page().convert("RGB"), "PNG")
        out, ext, changed = c.mangadot_page(data, "1.png")
        self.assertTrue(changed)
        self.assertEqual(ext, ".webp")
        self.assertFalse(c._lossy_webp(out))
        self.assertEqual(pixels(out), pixels(data))
        self.assertLess(len(out), len(data))

    def test_colour_matches_mangadots_exact_settings(self):
        page = colour_page()
        out, _ext, changed = c.mangadot_page(save(page, "PNG"), "1.png")
        self.assertTrue(changed)
        self.assertEqual(out, save(page, "WEBP", quality=82, method=6))
        self.assertTrue(c._lossy_webp(out))

    def test_metadata_is_stripped_and_rotation_applied(self):
        exif = Image.Exif()
        exif[274], exif[315] = 6, "someone"
        data = save(colour_page(), "JPEG", quality=98, exif=exif)
        out, _ext, changed = c.mangadot_page(data, "1.jpg")
        self.assertTrue(changed)
        self.assertEqual(load(out).size, (320, 240))
        self.assertNotIn(b"someone", out)

    def test_pages_that_would_grow_or_cannot_convert_stay_byte_identical(self):
        tiny = save(bw_page(), "JPEG", quality=10)
        self.assertGreater(len(save(load(tiny).convert("RGB"), "WEBP", lossless=True, quality=82, method=6)), len(tiny))
        strip = save(Image.new("RGB", (4, c.WEBP_MAX_SIDE + 1), "red"), "PNG")
        for name, data in {"small.jpg": tiny, "strip.png": strip, "moving.gif": gif(), "moving.webp": animated_webp(),
                           "broken.png": b"\x89PNG\r\n\x1a\nnope", "cmyk.jpg": save(Image.new("CMYK", (50, 50)), "JPEG")}.items():
            with self.subTest(name):
                self.assertEqual(c.mangadot_page(data, name), (data, os.path.splitext(name)[1], False))

    def test_webp_and_avif_pages_are_only_compressed_losslessly(self):
        page = colour_page()
        loose = save(page, "WEBP", lossless=True, quality=0, method=0)
        for name in ("a.webp", "misnamed.png"):
            out, ext, changed = c.mangadot_page(loose, name)
            self.assertEqual((ext, changed), (".webp", True))
            self.assertLess(len(out), len(loose))
            self.assertEqual(pixels(out), pixels(loose))
        lossy = {"lossy.webp": save(page, "WEBP", quality=95)}
        if "avif" in c.output_formats():
            lossy["a.avif"] = save(page, "AVIF", quality=80)
        for name, data in lossy.items():        # q82 would be smaller, but would lose quality again
            with self.subTest(name):
                self.assertGreater(len(data), len(save(page, "WEBP", quality=82, method=6)))
                self.assertEqual(c.mangadot_page(data, name), (data, os.path.splitext(name)[1], False))

    def test_jpeg_colour_noise_still_counts_as_black_and_white(self):
        page = load(save(bw_page().convert("RGB"), "JPEG", quality=60))
        self.assertTrue(c.is_black_and_white(page))
        self.assertFalse(c.is_black_and_white(colour_page()))


class UploadCopyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.copies = self.tmp / "copies"

    def test_copy_is_smaller_keeps_order_and_leaves_the_original_alone(self):
        big = save(colour_page(), "PNG")
        source = make_zip(self.tmp / "Ch 1.cbz", {"001.png": big, "002.png": save(bw_page(), "PNG"),
                                                  "ComicInfo.xml": b"<x/>", "003.gif": gif()})
        before = source.read_bytes()
        copy = c.make_upload_copy(source, self.copies)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(copy.name, "Ch 1.cbz")
        self.assertLess(copy.stat().st_size, len(before))
        self.assertEqual([os.path.splitext(n)[0] for n in read_zip(copy)], ["001", "002", "ComicInfo", "003"])
        self.assertEqual(read_zip(copy)["003.gif"], gif())
        c.discard_upload_copy(copy)
        self.assertEqual(list(self.copies.iterdir()), [])

    def test_original_is_used_when_nothing_can_be_gained(self):
        locked = make_zip(self.tmp / "locked.cbz", {"1.png": save(colour_page(), "PNG")})
        raw = bytearray(locked.read_bytes())
        raw[raw.rfind(b"PK\x01\x02") + 8] |= 1
        locked.write_bytes(raw)
        (self.tmp / "damaged.cbz").write_bytes(b"PK\x03\x04 not a zip")
        (self.tmp / "comic.cbr").write_bytes(b"Rar!\x1a\x07\x00rest")
        make_zip(self.tmp / "small.cbz", {"1.jpg": save(bw_page(), "JPEG", quality=10)})
        for name in ("locked.cbz", "damaged.cbz", "comic.cbr", "small.cbz", "missing.cbz"):
            with self.subTest(name):
                self.assertIsNone(c.make_upload_copy(self.tmp / name, self.copies))
        self.assertEqual(list(self.copies.iterdir()) if self.copies.exists() else [], [])

    def test_two_pages_with_one_name_keep_their_names(self):
        page = save(colour_page(), "PNG")
        source = make_zip(self.tmp / "a.cbz", {"1.png": page, "1.bmp": save(bw_page(), "BMP"), "2.png": page})
        self.assertEqual(list(read_zip(c.make_upload_copy(source, self.copies))), ["1.png", "1.bmp", "2.webp"])

    def test_old_style_names_are_written_back_byte_for_byte(self):
        raw = "第１話".encode("shift_jis")
        source = self.tmp / "jp.cbz"
        with zipfile.ZipFile(source, "w") as z:
            z.writestr("X" * len(raw) + ".png", save(colour_page(), "PNG"))
        source.write_bytes(source.read_bytes().replace(b"X" * len(raw), raw))
        copy = c.make_upload_copy(source, self.copies)
        self.assertEqual(copy.read_bytes().count(raw + b".webp"), 2)
        with zipfile.ZipFile(copy) as z:
            self.assertFalse(z.infolist()[0].flag_bits & 0x800)
            self.assertIsNone(z.testzip())

    def test_stopping_cleans_up(self):
        source = make_zip(self.tmp / "a.cbz", {f"{i}.png": save(colour_page(), "PNG") for i in range(4)})
        with self.assertRaises(c.Stopped):
            c.make_upload_copy(source, self.copies, stop=lambda: True)
        self.assertEqual(list(self.copies.iterdir()), [])

    @needs_7zip
    def test_a_7z_becomes_a_compressed_cbz(self):
        source = make_7z(self.tmp / "Ch 2.cb7", {"p/10.png": save(colour_page(), "PNG"), "p/2.png": save(bw_page(), "PNG"),
                                                 "ComicInfo.xml": b"<x/>"})
        before = source.read_bytes()
        copy = c.make_upload_copy(source, self.copies)
        self.assertEqual(copy.name, "Ch 2.cbz")
        self.assertEqual(sorted(read_zip(copy)), ["ComicInfo.xml", "p/10.webp", "p/2.webp"])
        self.assertEqual([p.name for p in copy.parent.iterdir()], ["Ch 2.cbz"])     # nothing unpacked is left
        self.assertEqual(source.read_bytes(), before)
        with self.assertRaises(c.Stopped):
            c.make_upload_copy(source, self.tmp / "stopped", stop=lambda: True)
        self.assertEqual(list((self.tmp / "stopped").iterdir()), [])
        with patch.object(c, "_find_7z", return_value=None):
            self.assertIsNone(c.make_upload_copy(source, self.copies))

    def test_only_old_copies_are_removed(self):
        for name in ("a" * 32, "b" * 32, "mine"):
            (self.copies / name).mkdir(parents=True)
        for name in ("a" * 32, "mine"):
            os.utime(self.copies / name, (1, 1))
        c.remove_old_copies(self.copies)
        self.assertEqual(sorted(p.name for p in self.copies.iterdir()), ["b" * 32, "mine"])


class ProcessImageTest(unittest.TestCase):
    def test_lossless_keeps_every_pixel_in_every_format(self):
        clear = colour_page().convert("RGBA")
        clear.putalpha(Image.linear_gradient("L").resize(clear.size))
        few = colour_page().quantize(9).convert("RGB")
        sources = {"bw.png": save(bw_page().convert("RGB"), "PNG"), "colour.png": save(colour_page(), "PNG"),
                   "clear.png": save(clear, "PNG"), "few.png": save(few, "PNG"), "bw.bmp": save(bw_page(), "BMP"),
                   "one.png": save(bw_page().convert("1"), "PNG"), "photo.jpg": save(colour_page(), "JPEG", quality=95),
                   "exact.webp": save(few, "WEBP", lossless=True, method=0)}
        for name, data in sources.items():
            for fmt in ("best", "keep", "png", "webp"):
                with self.subTest(name=name, fmt=fmt):
                    result = c.process_image(data, name, c.Options(fmt=fmt))
                    self.assertLessEqual(len(result.data), len(data))
                    self.assertEqual(pixels(result.data), pixels(data))
        self.assertLess(len(c.process_image(sources["bw.png"], "bw.png", c.Options()).data), len(sources["bw.png"]))

    def test_16_bit_images_are_not_reduced(self):
        deep = Image.new("I;16", (64, 64))
        deep.putdata([i * 13 for i in range(64 * 64)])
        data = save(deep, "PNG")
        out = c.process_image(data, "a.png", c.Options()).data
        self.assertEqual(load(out).tobytes(), deep.tobytes())

    def test_colour_profile_and_rotation_survive(self):
        from PIL import ImageCms
        other = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
        exif = Image.Exif()
        exif[274] = 6
        data = save(colour_page(), "JPEG", quality=95, icc_profile=other, exif=exif)
        for fmt in ("keep", "webp"):
            out = load(c.process_image(data, "a.jpg", c.Options(mode="quality", quality=60, fmt=fmt)).data)
            self.assertEqual(out.info.get("icc_profile"), other)
            self.assertEqual(out.size, (320, 240))
        kept = load(c.process_image(data, "a.jpg", c.Options(fmt="keep")).data)
        self.assertEqual((kept.getexif().get(274), kept.info.get("icc_profile")), (6, other))

    def test_target_size_is_never_exceeded(self):
        data = save(colour_page((400, 520)), "PNG")
        for target in (25_000, 4_000, 700):
            for fmt in ("best", "webp", "jpeg"):
                with self.subTest(target=target, fmt=fmt):
                    out = c.process_image(data, "a.png", c.Options(mode="target", target_bytes=target, fmt=fmt,
                                                                   effort="fast"))
                    self.assertLessEqual(len(out.data), target)
                    load(out.data)
        with self.assertRaises(c.CompressorError):
            c.process_image(data, "a.png", c.Options(mode="target", target_bytes=20, effort="fast"))

    def test_converting_to_a_bigger_format_only_when_asked(self):
        data = save(colour_page(), "JPEG", quality=60)
        self.assertFalse(c.process_image(data, "a.jpg", c.Options(fmt="png")).changed)
        out = c.process_image(data, "a.jpg", c.Options(fmt="png", allow_bigger=True))
        self.assertEqual((out.ext, load(out.data).format), (".png", "PNG"))
        self.assertEqual(pixels(out.data), pixels(data))

    def test_visual_is_smaller_and_scores_high(self):
        page = colour_page()
        out = c.process_image(save(page, "PNG"), "a.png", c.Options(mode="visual", effort="fast"))
        self.assertGreaterEqual(c.similarity(page, c._decoded(out.data)), c.VISUALLY_LOSSLESS_SCORE)
        self.assertGreater(c.similarity(page, page), 99.9)
        self.assertLess(c.similarity(page, page.filter(ImageFilter.GaussianBlur(3))), 90)

    def test_full_size_pages_use_a_sample_but_keep_the_promises(self):
        page = colour_page((1200, 1600))
        self.assertLess(c._sample(page).width, page.width)
        data = save(page, "PNG")
        out = c.process_image(data, "a.png", c.Options(mode="target", target_bytes=90_000, effort="fast",
                                                       fmt="webp"))
        self.assertLessEqual(len(out.data), 90_000)
        self.assertGreater(len(out.data), 60_000)
        out = c.process_image(data, "a.png", c.Options(mode="visual", effort="fast", fmt="webp"))
        self.assertLess(len(out.data), len(data))
        self.assertGreaterEqual(c.similarity(page, c._decoded(out.data)), c.VISUALLY_LOSSLESS_SCORE)

    def test_edits(self):
        framed = Image.new("RGB", (300, 400), "white")
        framed.paste(colour_page(), (30, 40))
        data = save(framed, "PNG")
        trimmed = load(c.process_image(data, "a.png", c.Options(trim=True)).data)
        self.assertLessEqual(abs(trimmed.width - 240), 2)
        small = load(c.process_image(data, "a.png", c.Options(max_width=150)).data)
        self.assertEqual(small.size, (150, 200))
        self.assertEqual(load(c.process_image(data, "a.png", c.Options(max_width=9000)).data).size, (300, 400))
        self.assertEqual(load(c.process_image(data, "a.png", c.Options(rotate=90)).data).size, (400, 300))
        shades = c.process_image(save(bw_page(), "PNG"), "a.png", c.Options(bw_shades=4)).data
        self.assertLessEqual(len(load(shades).convert("L").getcolors()), 4)

    def test_crop_mirror_and_stretch(self):
        page = colour_page()
        data = save(page, "PNG")

        def made(**options):
            return load(c.process_image(data, "a.png", c.Options(**options)).data).convert("RGB")

        box = (24, 32, 216, 288)
        self.assertEqual(made(crop=(0.1, 0.1, 0.9, 0.9)).tobytes(), page.crop(box).tobytes())
        self.assertEqual(made(mirror=True).tobytes(), page.transpose(Image.Transpose.FLIP_LEFT_RIGHT).tobytes())
        self.assertEqual(made(mirror=True, flip=True).tobytes(), page.transpose(Image.Transpose.ROTATE_180).tobytes())
        square = made(shape=(1, 1))
        self.assertEqual(square.width, square.height)
        self.assertAlmostEqual(square.width * square.height, 240 * 320, delta=600)
        self.assertEqual(made(shape=(3, 4)).size, (240, 320))   # that is its shape already
        self.assertEqual((c.parse_shape(" 2:3 "), c.parse_shape("")), ((2, 3), ()))
        for wrong in ("2", "2:0", "a:b", "1:900", "nan:1"):
            with self.assertRaises(ValueError):
                c.parse_shape(wrong)

    def test_smart_resize_only_shrinks_what_has_no_detail(self):
        page = colour_page((500, 700)).filter(ImageFilter.GaussianBlur(1))
        enlarged = page.resize((1000, 1400), Image.Resampling.LANCZOS)
        options = c.Options(smart_resize="balanced")
        small = load(c.process_image(save(enlarged, "PNG"), "a.png", options).data)
        self.assertLess(small.width, 850)
        self.assertGreaterEqual(c.similarity(enlarged, small.convert("RGB").resize(enlarged.size, Image.Resampling.BICUBIC)), 97)
        sharp = save(colour_page((500, 700)), "PNG")
        self.assertEqual(load(c.process_image(sharp, "a.png", options).data).size, (500, 700))

    def test_the_sample_is_scored_like_the_whole_page(self):
        page = Image.merge("RGB", [colour_page((1600, 2000)).getchannel(i).filter(ImageFilter.GaussianBlur(1)) for i in (0, 1, 2)])
        sample = c._sample(page)
        self.assertIsNot(sample, page)
        for quality in (80, 92):
            whole = c.similarity(page, c._decoded(c._encode_lossy(page, "webp", quality, {}, "fast")))
            tiles = c._Trial(sample, "webp", {}, True).score(quality)
            self.assertAlmostEqual(tiles, whole, delta=1.5)

    def test_identical_pictures_are_told_from_different_ones(self):
        for mode in ("L", "RGB", "RGBA"):
            page = colour_page().convert(mode)
            other = page.copy()
            other.putpixel((239, 319), 0 if mode == "L" else (0, 0, 0, 0)[:len(mode)])
            self.assertTrue(c._same_memory(page, page.copy()), mode)
            self.assertFalse(c._same_memory(page, other), mode)
            self.assertTrue(c._same_pixels(page, save(page, "PNG")))
            self.assertFalse(c._same_pixels(page, save(other, "PNG")))

    def test_an_edited_jpeg_is_not_silently_left_alone(self):
        with self.assertRaises(c.CompressorError):
            c.process_image(save(colour_page(), "JPEG"), "a.jpg", c.Options(fmt="keep", shape=(1, 1)))

    def test_change_map(self):
        page = colour_page()
        other = page.copy()
        other.putpixel((5, 6), (255, 255, 255))
        shown = c.change_map(page, other)
        red = [i for i, (r, g, b) in enumerate(shown.getdata()) if r != g]
        self.assertEqual(red, [6 * page.width + 5])

    def test_animations_keep_every_frame(self):
        with Image.open(io.BytesIO(c.process_image(gif(), "a.gif", c.Options()).data)) as im:
            self.assertEqual(im.n_frames, 3)
        moving = animated_webp()
        self.assertEqual(c.process_image(moving, "a.webp", c.Options(fmt="keep")).data, moving)
        if cli_mod is not None:
            self.assertEqual(cli_mod._optimize_image_bytes(None, None, "a.webp", moving, True, 85, 9, 85), (moving, False))

    def test_unreadable_images_raise_a_clear_error(self):
        with self.assertRaises(c.CompressorError):
            c.process_image(b"nope", "a.png", c.Options())


class ProcessFileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_nothing_is_overwritten_and_the_source_stays(self):
        source = self.tmp / "a.png"
        source.write_bytes(save(bw_page().convert("RGB"), "PNG"))
        before = source.read_bytes()
        first, second = (c.process_file(source, c.Options(fmt="webp")) for _ in range(2))
        self.assertEqual((first.output.name, second.output.name), ("a.webp", "a (2).webp"))
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in (self.tmp / "compressed").iterdir()), ["a (2).webp", "a.webp"])

    def test_comic_fits_its_target_and_one_bad_page_is_kept(self):
        source = make_zip(self.tmp / "b.cbz", {"1.png": save(colour_page(), "PNG"), "2.png": save(bw_page(), "PNG"),
                                               "3.png": b"broken"})
        target = source.stat().st_size // 4
        result = c.process_file(source, c.Options(mode="target", target_bytes=target, effort="fast"))
        self.assertEqual(result.error, "")
        self.assertLessEqual(result.output.stat().st_size, target)
        self.assertEqual(read_zip(result.output)["3.png"], b"broken")
        self.assertIn("1 could not be processed", result.how)

    def test_a_comic_gets_one_quality_that_fits(self):
        flat = Image.new("RGB", (240, 320), (200, 40, 90))
        pages = {"1.png": save(flat, "PNG"), **{f"{i}.png": save(colour_page((400 + i, 500)), "PNG") for i in range(2, 7)}}
        source = make_zip(self.tmp / "a.cbz", pages)
        target = source.stat().st_size // 12
        result = c.process_file(source, c.Options(mode="target", target_bytes=target, fmt="webp"), self.tmp / "out")
        self.assertRegex(result.how, r"^Quality \d+ to fit$")
        self.assertLessEqual(result.after, target)
        self.assertGreater(result.after, target * 0.8)
        made = read_zip(result.output)
        self.assertEqual([load(d).size for d in made.values()], [load(d).size for d in pages.values()])
        self.assertEqual(pixels(made["1.webp"]), pixels(pages["1.png"]))        # simple pages stay perfect
        self.assertEqual([c._next_quality(20, 98, {}, 9), c._next_quality(20, 79, {80: 10}, 9),
                          c._next_quality(81, 98, {80: 5}, 9)], [80, 45, 93])

    def test_double_pages_are_cut_in_reading_order(self):
        spread = Image.new("RGB", (480, 320))
        left, right = colour_page(), bw_page().convert("RGB")
        spread.paste(left, (0, 0))
        spread.paste(right, (240, 0))
        entries = {"1.png": save(left, "PNG"), "2.png": save(spread, "PNG"), "notes.txt": b"x"}
        source = make_zip(self.tmp / "a.cbz", entries)
        for order, halves in (("rtl", (right, left)), ("ltr", (left, right))):
            made = read_zip(c.process_file(source, c.Options(split=order, fmt="webp"), self.tmp / order).output)
            self.assertEqual(list(made), ["1.webp", "2_1.webp", "2_2.webp", "notes.txt"])
            for name, half in zip(("2_1.webp", "2_2.webp"), halves):
                self.assertEqual(load(made[name]).convert("RGB").tobytes(), half.tobytes())
        clash = make_zip(self.tmp / "b.cbz", {**entries, "2_1.png": entries["1.png"]})
        made = read_zip(c.process_file(clash, c.Options(split="rtl", fmt="webp"), self.tmp / "clash").output)
        self.assertEqual(sorted(made), ["1.webp", "2.png", "2_1.webp", "notes.txt"])

    def test_errors_are_reported_and_leave_nothing_behind(self):
        (self.tmp / "bad.cbz").write_bytes(b"PK\x03\x04broken")
        (self.tmp / "bad.png").write_bytes(b"broken")
        for name in ("bad.cbz", "bad.png", "gone.png"):
            result = c.process_file(self.tmp / name, c.Options())
            self.assertTrue(result.error, name)
            self.assertIsNone(result.output)
        self.assertFalse((self.tmp / "compressed").exists())

    def test_replacing_the_originals(self):
        page = save(bw_page().convert("RGB"), "PNG")
        same, changed, taken = (self.tmp / n for n in ("same.png", "changed.png", "taken.png"))
        for path in (same, changed, taken):
            path.write_bytes(page)
        (self.tmp / "taken.webp").write_bytes(b"somebody else's")
        result = c.process_file(same, c.Options(fmt="keep"), replace_original=True)
        self.assertEqual((result.output, same.stat().st_size), (same, result.after))
        self.assertLess(result.after, len(page))
        self.assertEqual(c.process_file(changed, c.Options(fmt="webp"), replace_original=True).output.name, "changed.webp")
        self.assertFalse(changed.exists())
        result = c.process_file(taken, c.Options(fmt="webp"), replace_original=True)
        self.assertEqual((self.tmp / "taken.webp").read_bytes(), b"somebody else's")
        self.assertNotEqual(result.output, self.tmp / "taken.webp")
        self.assertFalse((self.tmp / "compressed").exists())

    def test_the_original_stays_when_it_cannot_be_replaced(self):
        source = make_zip(self.tmp / "a.cbz", {"1.png": save(colour_page(), "PNG")})
        before = source.read_bytes()
        for problem in (patch.object(c.zipfile.ZipFile, "testzip", return_value="1.webp"),
                        patch.object(c.os, "replace", side_effect=PermissionError)):
            with problem:
                result = c.process_file(source, c.Options(), replace_original=True)
            self.assertTrue(result.error)
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual([p.name for p in self.tmp.iterdir()], ["a.cbz"])

    def test_the_result_is_kept_when_only_the_last_rename_fails(self):
        source = self.tmp / "a.png"
        source.write_bytes(save(bw_page().convert("RGB"), "PNG"))
        with patch.object(c, "recycle", side_effect=lambda path: path.unlink()), patch.object(c.time, "sleep"), \
                patch.object(c.os, "replace", side_effect=PermissionError):
            result = c.process_file(source, c.Options(fmt="keep"), replace_original=True)
        left, = self.tmp.iterdir()
        self.assertIn(left.name, result.error)
        load(left.read_bytes())

    def test_thumbnails(self):
        page = save(colour_page(), "PNG")
        (self.tmp / "a.png").write_bytes(page)
        (self.tmp / "bad.png").write_bytes(b"broken")
        comic = make_zip(self.tmp / "c.cbz", {"notes.txt": b"x", "2.png": save(bw_page(), "PNG"), "1.png": page})
        self.assertEqual(c.thumbnail(self.tmp / "a.png", 64).size, (48, 64))
        self.assertEqual(c.thumbnail(comic, 64).tobytes(), c.thumbnail(self.tmp / "a.png", 64).tobytes())
        self.assertIsNotNone(c.thumbnail(self.tmp, 64))
        self.assertIsNone(c.thumbnail(self.tmp / "bad.png", 64))

    def test_a_folder_of_images_becomes_a_cbz(self):
        folder = self.tmp / "Ch 3"
        folder.mkdir()
        for name in ("10.png", "2.png", "1.png"):
            (folder / name).write_bytes(save(bw_page(), "PNG"))
        (folder / "ComicInfo.xml").write_bytes(b"<x/>")
        self.assertEqual(c.find_image_folders([self.tmp]), [folder])
        result = c.process_file(folder, c.Options(), replace_original=True)
        self.assertEqual((result.error, result.output.name, result.pages), ("", "Ch 3.cbz", 3))
        names = list(read_zip(result.output))
        self.assertIn("ComicInfo.xml", names)
        self.assertEqual([n.split(".")[0] for n in names if n != "ComicInfo.xml"], ["1", "2", "10"])
        self.assertEqual(len(list(folder.iterdir())), 4)        # a folder is never removed

    def test_command_line_pack_and_replace(self):
        folder = self.tmp / "Ch 4"
        folder.mkdir()
        page = save(bw_page().convert("RGB"), "PNG")
        (folder / "1.png").write_bytes(page)

        def run(*args, answer="n"):
            with contextlib.redirect_stdout(io.StringIO()), patch("builtins.input", return_value=answer):
                return c.main([str(folder), *args])

        self.assertEqual(run("--pack"), 0)
        self.assertTrue((self.tmp / "compressed" / "Ch 4.cbz").is_file())
        self.assertEqual(run("--replace", "--format", "keep"), 1)
        self.assertEqual((folder / "1.png").read_bytes(), page)
        self.assertEqual(run("--replace", "--format", "keep", "--yes"), 0)
        self.assertLess((folder / "1.png").stat().st_size, len(page))
        for other in ("--pack", "--out=x"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                run("--replace", other)

    def test_command_line(self):
        (self.tmp / "in" / "compressed").mkdir(parents=True)
        page = save(bw_page().convert("RGB"), "PNG")
        (self.tmp / "in" / "a.png").write_bytes(page)
        (self.tmp / "in" / "compressed" / "old.png").write_bytes(page)
        self.assertEqual([p.name for p in c.find_files([self.tmp / "in"])], ["a.png"])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = c.main([str(self.tmp / "in"), "--format", "webp", "--out", str(self.tmp / "out")])
            c.main([str(self.tmp / "in"), "--crop", "10,0,10,0", "--stretch", "1:1", "--flip", "--out", str(self.tmp / "sq")])
        self.assertEqual(code, 0)
        made, = (self.tmp / "sq").iterdir()
        self.assertEqual(len(set(load(made.read_bytes()).size)), 1)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            c.main([str(self.tmp / "in"), "--crop", "60,0,60,0"])
        self.assertTrue((self.tmp / "out" / "a.webp").is_file())
        self.assertIn("a.png", out.getvalue())
        self.assertEqual([c.parse_size(t) for t in ("800KB", "1.5 MB", "2")], [819200, 1572864, 2097152])


@unittest.skipIf(c._oxipng() is None, "pyoxipng is not installed")
class PngHelperTest(unittest.TestCase):
    def setUp(self):
        self.helpers = c._Helpers()
        self.addCleanup(lambda: [self.helpers._end(h) for _used, h in self.helpers._idle])
        self.page = save(colour_page(), "PNG", compress_level=1)

    def test_one_process_does_many_pages_and_survives_a_bad_one(self):
        first = self.helpers.run(self.page, "normal", False)
        self.assertLess(len(first), len(self.page))
        self.assertEqual(pixels(first), pixels(self.page))
        process = self.helpers._idle[0][1]
        self.assertIsNone(self.helpers.run(b"not a png", "fast", False))
        self.assertEqual(self.helpers.run(self.page, "normal", False), first)
        self.assertEqual([h for _used, h in self.helpers._idle], [process])

    def test_idle_processes_end(self):
        self.helpers.IDLE_SECONDS = 1
        self.helpers.run(self.page, "fast", False)
        process = self.helpers._idle[0][1]
        self.assertEqual(process.wait(15), 0)
        self.assertEqual(self.helpers._idle, [])

    def test_pages_are_still_done_when_no_process_can_start(self):
        with patch.object(c._Helpers, "_start", side_effect=OSError("blocked")), \
                patch.object(c, "_helpers", c._Helpers()):
            self.assertLess(len(c._repack_png(self.page, "normal")), len(self.page))


class WindowTest(unittest.TestCase):
    """The standalone compressor window and the switch in Settings."""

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

    def _wait(self, window):
        deadline = time.monotonic() + 30
        while window.is_running() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertFalse(window.is_running())

    def test_compresses_a_folder_and_remembers_the_options(self):
        from mangadot_app.gui.compressor_window import CompareDialog, CompressorWindow
        pics = self.tmp / "pics"
        pics.mkdir()
        (pics / "a.png").write_bytes(save(bw_page().convert("RGB"), "PNG"))
        (pics / "bad.png").write_bytes(b"broken")
        make_zip(pics / "c.cbz", {"1.png": save(colour_page(), "PNG")})
        window = CompressorWindow([pics])
        window.add_paths([pics])                                # no duplicates
        self.assertEqual(window.table.rowCount(), 3)
        window.format_combo.setCurrentIndex(window.format_combo.findData("webp"))
        window.width_spin.setValue(100)
        window._start()
        self.assertFalse(window.start_button.isEnabled())
        self._wait(window)
        self.assertEqual(sorted(p.name for p in (pics / "compressed").iterdir()), ["a.webp", "c.cbz"])
        self.assertIn("1 failed", window.summary.text())
        window.table.selectRow(2)
        dialog = CompareDialog(window._selected_result(), window)
        self.assertIn("KB", dialog.info.text())
        dialog.close()
        window.close()
        again = CompressorWindow()
        self.assertEqual((again.options().fmt, again.options().max_width), ("webp", 100))
        again.close()

    def test_closing_while_running_stops_first(self):
        from mangadot_app.gui.compressor_window import CompressorWindow
        window = CompressorWindow([make_zip(self.tmp / "c.cbz", {f"{i}.png": save(colour_page((900, 1200)), "PNG")
                                                                 for i in range(12)})])
        window.show()
        window._start()
        window.close()
        self.assertTrue(window.isVisible())
        self._wait(window)
        self.app.processEvents()
        self.assertFalse(window.isVisible())
        self.assertEqual([p.name for p in self.tmp.rglob("*") if p.suffix == ".cbz"], ["c.cbz"])

    def test_replacing_asks_first_and_can_run_again(self):
        from mangadot_app.gui.compressor_window import CompressorWindow
        source = self.tmp / "a.png"
        source.write_bytes(save(bw_page().convert("RGB"), "PNG"))
        before = source.read_bytes()
        window = CompressorWindow([source])
        self.assertFalse(window.replace_check.isChecked())
        window.format_combo.setCurrentIndex(window.format_combo.findData("webp"))
        window.replace_check.setChecked(True)
        self.assertFalse(window.out_button.isEnabled())
        with patch.object(window, "_confirm_replace", return_value=False):
            window._start()
        self.assertFalse(window.is_running())
        self.assertEqual(source.read_bytes(), before)
        for _ in range(2):
            with patch.object(window, "_confirm_replace", return_value=True):
                window._start()
            self._wait(window)
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.is_file()], ["a.webp"])
        self.assertNotIn("failed", window.summary.text())
        window.table.selectRow(0)
        self.assertFalse(window.compare_button.isEnabled())
        window.close()
        again = CompressorWindow()
        self.assertFalse(again.replace_check.isChecked())       # never left on by an earlier day
        again.close()

    def test_folder_to_cbz(self):
        from mangadot_app.gui.compressor_window import CompressorWindow
        folder = self.tmp / "in" / "Ch 1"
        folder.mkdir(parents=True)
        (folder / "1.png").write_bytes(save(bw_page(), "PNG"))
        window = CompressorWindow()
        window.add_paths([self.tmp / "in"], pack=True)
        self.assertEqual(window.table.item(0, 0).text(), "Ch 1 (folder)")
        window._start()
        self._wait(window)
        self.assertTrue((self.tmp / "in" / "compressed" / "Ch 1.cbz").is_file())
        window.close()

    def _picture(self, name, page=None):
        path = self.tmp / name
        path.write_bytes(save(page or colour_page(), "PNG"))
        return path

    def test_crop_belongs_to_a_file(self):
        from mangadot_app.gui.compressor_window import CompressorWindow
        from mangadot_app.gui.compressor_dialogs import CropDialog
        window = CompressorWindow([self._picture("a.png"), self._picture("b.png")])
        dialog = CropDialog(self.tmp / "a.png", (), window)
        self.assertEqual(dialog.crop(), ())
        dialog.view.set_crop((0, 0, 0.5, 1))
        self.assertIn("120 x 320", dialog.info.text())
        window.set_crop([0], dialog.crop())
        dialog.close()
        window._start()
        self._wait(window)
        sizes = [load(window._results[row].output.read_bytes()).size for row in (0, 1)]
        self.assertEqual(sizes, [(120, 320), (240, 320)])
        window.close()

    def test_compare_knows_which_halves_belong_to_a_page(self):
        from mangadot_app.gui.compressor_dialogs import CompareDialog
        pairs = CompareDialog._pairs
        self.assertEqual(pairs(["1.png", "2.png"], ["1.webp", "2_1.webp", "2_2.webp"]),
                         [("1.png", "1.webp"), ("2.png", "2_1.webp"), ("2.png", "2_2.webp")])
        self.assertEqual(pairs(["a", "b", "c"], ["x", "y"]), [("a", "x"), ("b", "y")])

    def test_pause_and_continue(self):
        from mangadot_app.gui.compressor_window import CompressorWindow
        window = CompressorWindow([self._picture(f"{i}.png") for i in range(8)])
        window._start()
        window._pause()
        time.sleep(1)                                           # what was already started may finish
        self.app.processEvents()
        done = len(window._results)
        self.assertLess(done, 8)
        time.sleep(0.5)
        self.app.processEvents()
        self.assertEqual((len(window._results), window.is_running()), (done, True))
        window._pause()
        self._wait(window)
        self.assertEqual(len(window._results), 8)
        window._start()
        window._pause()
        window._stop()                                          # stopping works while paused
        self._wait(window)
        window.close()

    def test_paste_remove_and_compare_two_files(self):
        from PySide6.QtCore import QMimeData, QUrl
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication
        from mangadot_app.gui import compressor_window as cw
        window = cw.CompressorWindow()
        files = QMimeData()
        files.setUrls([QUrl.fromLocalFile(str(self._picture(n))) for n in ("a.png", "b.png", "c.png")])
        QApplication.clipboard().setMimeData(files)
        window._paste()
        self.assertEqual(window.table.rowCount(), 3)
        window.table.selectRow(0)
        window._remove_selected()
        self.assertEqual([p.name for p in window._files], ["b.png", "c.png"])
        window.table.selectAll()
        self.assertEqual([p.name for p in (window._comparison().source, window._comparison().output)], ["b.png", "c.png"])
        self.assertFalse(window.output_urls().hasUrls())
        window._start()
        self._wait(window)
        self.assertEqual(len(window.output_urls().urls()), 2)
        QApplication.clipboard().setImage(QImage(20, 30, QImage.Format_RGB32))
        with patch.object(cw.QStandardPaths, "writableLocation", return_value=str(self.tmp / "Pictures")):
            window._paste()
        self.assertEqual(window.table.rowCount(), 3)
        self.assertTrue(window._files[2].is_file())
        window.close()

    def test_a_wrong_shape_does_not_start(self):
        from mangadot_app.gui.compressor_window import CompressorWindow
        window = CompressorWindow([self._picture("a.png")])
        window.shape_edit.setText("wide")
        window._start()
        self.assertFalse(window.is_running())
        self.assertIn("2:3", window.summary.text())
        window.shape_edit.clear()
        window.close()

    def test_history_counts_a_file_once(self):
        from mangadot_app import compressor_history as history
        from mangadot_app.gui.compressor_dialogs import HistoryDialog
        page = self._picture("a.png", bw_page().convert("RGB"))
        lossless, small = (c.process_file(page, o, self.tmp / "out") for o in (c.Options(), c.Options(max_width=50)))
        history.record([lossless])
        history.record([small, c.process_file(self.tmp / "none.png", c.Options())])
        history.record([lossless])
        entry, = history.load()
        self.assertEqual((entry["name"], entry["after"]), ("a.png", small.after))
        dialog = HistoryDialog()
        self.assertEqual(dialog.table.rowCount(), 1)
        dialog.close()
        for broken in ("{", "[1]", '[{"time": 1}]', "{}"):
            history._path().write_text(broken, encoding="utf-8")
            self.assertEqual(history.load(), [])
        history.clear()
        self.assertFalse(history._path().exists())

    def test_it_is_an_app_of_its_own(self):
        code = ("import sys, compressor_app; from PySide6.QtCore import QTimer; from PySide6.QtWidgets import QApplication\n"
                "app = QApplication([]); QTimer.singleShot(300, app.quit); compressor_app.main([sys.argv[1]])\n"
                "assert app._compressor_window.table.rowCount() == 1\n"
                "assert not [m for m in sys.modules if 'WebEngine' in m or m in ('main', 'websocket')]")
        (self.tmp / "a.png").write_bytes(save(bw_page(), "PNG"))
        env = {**os.environ, "LOCALAPPDATA": str(self.tmp), "HOME": str(self.tmp), "XDG_CACHE_HOME": str(self.tmp)}
        done = subprocess.run([sys.executable, "-c", code, str(self.tmp / "a.png")], cwd=APP_BUNDLE, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_settings_switch(self):
        from mangadot_app.gui.settings_dialog import SettingsDialog
        dialog = SettingsDialog()
        self.assertTrue(dialog.mangadot_compression_cb.isChecked())
        dialog.mangadot_compression_cb.setChecked(False)
        self.assertFalse(config_mod.get_mangadot_compression())
        dialog.close()


class _Server(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _reply(self, code, headers=(), body=b"{}"):
        self.send_response(code)
        for key, value in headers:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _handle(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        uploads = self.server.uploads
        self.server.paths.append(self.path)
        if self.path.endswith("/batch/init"):
            return self._reply(200, body=b'{"batch_id": "b1"}')
        if self.path == "/api/tus/":
            meta = dict(kv.strip().split(" ") for kv in self.headers["Upload-Metadata"].split(",") if " " in kv.strip())
            uploads.append({"name": base64.b64decode(meta["filename"]).decode(), "data": bytearray(), "stitch": "stitch_spreads" in meta,
                            "size": int(self.headers["Upload-Length"])})
            return self._reply(201, [("Location", f"/api/tus/{len(uploads) - 1}")])
        if self.path.startswith("/api/tus/"):
            upload = uploads[int(self.path.rsplit("/", 1)[1])]
            if self.command == "PATCH":
                if int(self.headers["Upload-Offset"]) != len(upload["data"]):
                    return self._reply(409)
                upload["data"] += body
            return self._reply(204 if self.command == "PATCH" else 200, [("Upload-Offset", str(len(upload["data"])))])
        return self._reply(200)

    do_GET = do_POST = do_PATCH = do_HEAD = _handle


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass                            # the client hangs up when an upload is paused


class UploadTest(unittest.TestCase):
    """What the server receives, from the GUI's and the CLI's upload engine."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.server = _QuietServer(("127.0.0.1", 0), _Server)
        self.server.uploads, self.server.paths = [], []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        url = f"http://127.0.0.1:{self.server.server_port}"
        patches = [patch.object(config_mod, "CACHE_DIR", self.tmp / "cache"),
                   patch.object(config_mod, "CONFIG_PATH", self.tmp / "cache" / "config.json"),
                   patch.object(uploader, "_enqueue_batch_complete", return_value=None)]
        modules = [uploader]
        if cli_mod is not None:
            modules.append(cli_mod)
            patches += [patch.object(cli_mod, "TOKENS_PATH", self.tmp / "cache" / "uploader_state.db"),
                        patch.object(cli_mod, "CONFIG_PATH", self.tmp / "cli.json"),
                        patch.object(cli_mod, "_send_batch_complete", return_value=None)]
        for module in modules:
            patches += [patch.object(module, "TUS_ENDPOINT", url + "/api/tus/"),
                        patch.object(module, "BATCH_INIT_ENDPOINT", url + "/api/uploads/batch/init")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.copies = self.tmp / "cache" / "upload_copies"

    def chapter(self, name="Ch 1.cbz", filler=0):
        path = make_zip(self.tmp / name, {"001.png": save(colour_page(), "PNG"), "002.png": save(bw_page(), "PNG"),
                                          "filler.bin": os.urandom(filler)})
        return {"filename": name, "filepath": str(path), "norm_filepath": uploader.parser_mod.norm_filepath(str(path)),
                "number": 1.0, "title": "One", "size": path.stat().st_size, "groups": []}

    @needs_7zip
    def test_a_7z_is_sent_as_cbz_and_resumes(self):
        name = "Ch 7.cb7"
        path = make_7z(self.tmp / name, {"001.png": save(colour_page(), "PNG"), "filler.bin": os.urandom(22 * 1024 * 1024)})
        chapter = {**self.chapter(), "filename": name, "filepath": str(path), "size": path.stat().st_size,
                   "norm_filepath": uploader.parser_mod.norm_filepath(str(path))}
        saved = self._pause_after_first_chunk(chapter)
        self.assertEqual(self._resume_gui(saved), [])
        self.assertEqual([u["name"] for u in self.server.uploads], ["Ch 7.cbz"])
        if cli_mod is not None:
            self.assertEqual(self.upload_cli([chapter])[0], [])
            self.assertEqual(self.server.uploads[1]["name"], "Ch 7.cbz")
        for upload in self.server.uploads:
            self.assertEqual(sorted(read_zip(io.BytesIO(bytes(upload["data"])))), ["001.webp", "filler.bin"])
        self.assertEqual(list(self.copies.iterdir()), [])

    def upload_gui(self, files, **kwargs):
        return uploader.process_uploads(files, requests.Session(), 1, [], "chapter", "en", None, 2,
                                        skip_verification=True, **kwargs)[0]

    def upload_cli(self, files, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            return cli_mod.process_uploads(files, requests.Session(), 1, [], "chapter", "en", None, 2,
                                           skip_verification=True, **kwargs)

    def assert_compressed(self, upload, chapter):
        self.assertEqual(len(upload["data"]), upload["size"])
        self.assertLess(upload["size"], chapter["size"])
        self.assertEqual(upload["name"], chapter["filename"])
        self.assertEqual(list(read_zip(io.BytesIO(bytes(upload["data"])))), ["001.webp", "002.webp", "filler.bin"])

    def test_compressed_by_default_and_original_when_switched_off(self):
        chapter = self.chapter()
        engines = {"gui": self.upload_gui}
        if cli_mod is not None:
            engines["cli"] = self.upload_cli
        for name, upload in engines.items():
            with self.subTest(name):
                self.server.uploads.clear()
                config_mod.set_mangadot_compression(True)
                upload([chapter])
                self.assert_compressed(self.server.uploads[0], chapter)
                config_mod.set_mangadot_compression(False)     # the CLI follows the GUI's switch
                upload([chapter])
                self.assertEqual(bytes(self.server.uploads[1]["data"]), Path(chapter["filepath"]).read_bytes())
                self.assertEqual(list(self.copies.iterdir()), [])

    def test_the_original_is_uploaded_when_compressing_fails(self):
        chapter = self.chapter()
        original = Path(chapter["filepath"]).read_bytes()
        blocked = self.tmp / "a file"
        blocked.write_bytes(b"")
        engines = [("gui", self.upload_gui, c, patch.object(config_mod, "upload_copies_dir",
                                                            return_value=blocked / "copies"))]
        if cli_mod is not None:                     # the CLI loads its own copy of the module
            engines.append(("cli", lambda files: self.upload_cli(files)[0], cli_mod._load_compressor(),
                            patch.object(cli_mod, "_upload_copies_dir", return_value=blocked / "copies")))
        for name, upload, module, no_folder in engines:
            real = module.mangadot_page

            def fails_on_page_2(data, page, real=real):
                if page == "002.png":
                    raise MemoryError
                return real(data, page)

            for problem, broken in {
                    "disk full": patch.object(module, "_rewrite_zip", side_effect=OSError(28, "No space left")),
                    "no memory": patch.object(module, "_rewrite_zip", side_effect=MemoryError),
                    "bug": patch.object(module, "_rewrite_zip", side_effect=RuntimeError("surprise")),
                    "one page": patch.object(module, "mangadot_page", side_effect=fails_on_page_2),
                    "no folder": no_folder}.items():
                with self.subTest(engine=name, problem=problem):
                    self.server.uploads.clear()
                    with broken:
                        self.assertEqual(upload([chapter]), [])
                    self.assertEqual(len(self.server.uploads), 1)
                    sent = bytes(self.server.uploads[0]["data"])
                    if problem == "one page":       # that page goes as it is, or the whole chapter does
                        self.assertEqual(read_zip(io.BytesIO(sent))["002.png"], read_zip(chapter["filepath"])["002.png"])
                    else:
                        self.assertEqual(sent, original)
                    self.assertEqual(list(self.copies.iterdir()) if self.copies.exists() else [], [])

    @unittest.skipIf(cli_mod is None, "the CLI's packages are not installed")
    def test_cli_flag_wins_over_the_gui_switch(self):
        self.assertTrue(cli_mod._mangadot_compression_on())
        cli_mod._remember_setting_force("mangadot_compression", False)
        self.assertFalse(cli_mod._mangadot_compression_on())

    def _pause_after_first_chunk(self, chapter):
        pause, paused = threading.Event(), []
        self.upload_gui([chapter], pause_event=pause, on_file_offset=lambda _f, _l, offset: offset and pause.set(),
                        on_file_paused=lambda f, location, offset, done: paused.append(
                            {**f, "upload_location": location, "offset": offset, "fully_uploaded": done}))
        self.assertEqual(len(paused), 1)
        self.assertGreater(paused[0]["offset"], 0)
        return paused[0]

    def _resume_gui(self, saved):
        state = {"files": [saved], "batch_config": {
            "manga_id": 1, "group_ids": [], "upload_type": "chapter", "language": "en", "scanlator_name": None,
            "thread_count": 2, "skip_verification": True}}
        return uploader.resume_paused_upload(state, requests.Session())[0]

    def test_resume_continues_with_the_same_compressed_bytes(self):
        chapter = self.chapter(filler=22 * 1024 * 1024)
        saved = self._pause_after_first_chunk(chapter)
        self.assertEqual(len(list(self.copies.iterdir())), 1)
        config_mod.set_mangadot_compression(False)              # must not matter any more
        self.assertEqual(self._resume_gui(saved), [])
        self.assertEqual(len(self.server.uploads), 1)
        self.assert_compressed(self.server.uploads[0], chapter)
        self.assertEqual(list(self.copies.iterdir()), [])
        self.assertFalse([p for p in self.server.paths if "sent" in p])

    def test_resume_starts_over_when_the_copy_is_gone(self):
        chapter = self.chapter(filler=22 * 1024 * 1024)
        saved = self._pause_after_first_chunk(chapter)
        c._remove_folder(self.copies)
        self.assertEqual(self._resume_gui(saved), [])
        self.assertEqual(len(self.server.uploads), 2)
        self.assert_compressed(self.server.uploads[1], chapter)

    @unittest.skipIf(cli_mod is None, "the CLI's packages are not installed")
    def test_cli_resumes_with_the_same_compressed_bytes(self):
        chapter = self.chapter(filler=22 * 1024 * 1024)
        saved = self._pause_after_first_chunk(chapter)
        hint = {k: saved[k] for k in ("upload_location", "offset", "fully_uploaded")}
        failed, _expired, _why, paused = self.upload_cli([chapter], resume_hints={chapter["filename"]: hint})
        self.assertEqual((failed, paused, len(self.server.uploads)), ([], {}, 1))
        self.assert_compressed(self.server.uploads[0], chapter)

    def test_picked_pages_are_sent_as_one(self):
        first, second = self.chapter(), self.chapter("Ch 2.cbz")
        picks = {first["norm_filepath"]: {"pairs": [["001.png", "002.png"]], "rtl": True}}
        config_mod.set_mangadot_compression(False)              # stitching does not need it
        self.upload_gui([first, second], stitch_spreads=picks)
        sent = {u["name"]: (u["stitch"], sorted(read_zip(io.BytesIO(u["data"])))) for u in self.server.uploads}
        self.assertEqual(sent, {"Ch 1.cbz": (False, ["001.webp", "filler.bin"]),
                                "Ch 2.cbz": (False, ["001.png", "002.png", "filler.bin"])})
        self.server.uploads.clear()
        self.upload_gui([first], stitch_spreads=True)           # no preview: the server decides
        self.assertTrue(self.server.uploads[0]["stitch"])

    def test_picked_pages_after_a_pause(self):
        chapter = self.chapter(filler=22 * 1024 * 1024)
        picks = {chapter["norm_filepath"]: {"pairs": [["001.png", "002.png"]], "rtl": True}}
        state = {"files": [{**chapter, "upload_location": None, "offset": 0, "fully_uploaded": False}], "batch_config": {
            "manga_id": 1, "group_ids": [], "upload_type": "chapter", "language": "en", "scanlator_name": None,
            "thread_count": 2, "skip_verification": True, "stitch_spreads": json.loads(json.dumps(picks))}}
        self.assertEqual(uploader.resume_paused_upload(state, requests.Session())[0], [])
        self.assertEqual(sorted(read_zip(io.BytesIO(self.server.uploads[0]["data"]))), ["001.webp", "filler.bin"])

    def test_cancelling_one_file_removes_its_copy(self):
        chapter = self.chapter(filler=22 * 1024 * 1024)
        control = uploader.FileControl()
        failed = self.upload_gui([chapter], file_controls={chapter["norm_filepath"]: control},
                                 on_file_offset=lambda _f, _l, offset: offset and control.cancel())
        self.assertEqual(failed, [chapter["filename"]])
        self.assertEqual(list(self.copies.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
