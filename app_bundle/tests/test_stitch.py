"""Stitching double pages that were picked in the preview: finding them, joining them and the
preview window. That the picks reach the server is tested in test_compressor.UploadTest."""
import io
import os
import random
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageChops, ImageDraw
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from mangadot_app import compressor, config
from mangadot_app.batch_job import SeriesJob
from mangadot_app.gui.stitch_dialog import StitchDialog
from mangadot_app.gui.title_review_screen import TitleReviewScreen
from mangadot_app.parser import norm_filepath

W, H = 200, 300


def drawing(width, seed):
    r = random.Random(seed)
    im = Image.new("RGB", (width, H), (235, 235, 235))
    d = ImageDraw.Draw(im)
    for _ in range(14):
        x, y, q, g = r.randrange(-40, width), r.randrange(-30, H), r.randrange(40, 150), r.randrange(30, 220)
        d.ellipse((x, y, x + 2 * q, y + q), fill=(g, g, g), outline=(0, 0, 0), width=3)
    return im


def with_margin(seed):
    im = Image.new("RGB", (W, H), "white")
    im.paste(drawing(W - 30, seed).crop((0, 0, W - 30, H - 30)), (15, 15))
    return im


def picture(im, fmt="PNG", **kwargs):
    out = io.BytesIO()
    im.save(out, fmt, **kwargs)
    return out.getvalue()


def spread(seed=1):
    """(the whole picture, its right half, its left half)"""
    whole = drawing(2 * W, seed)
    return whole, whole.crop((W, 0, 2 * W, H)), whole.crop((0, 0, W, H))


def comic(path, pages):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in pages.items():
            z.writestr(name, data if isinstance(data, bytes) else picture(data))
    return Path(path)


def read(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()}


def difference(data, im):
    with Image.open(io.BytesIO(data)) as made:
        return max(high for _low, high in ImageChops.difference(made.convert("RGB"), im).getextrema())


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name, value in (("CACHE_DIR", self.tmp), ("CONFIG_PATH", self.tmp / "config.json"),
                            ("DB_PATH", self.tmp / "history.json"), ("PAUSED_UPLOAD_PATH", self.tmp / "paused.json")):
            patcher = patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.whole, self.right, self.left = spread()

    def chapter(self, name="Ch 1.cbz", right_to_left=True):
        first, second = (self.right, self.left) if right_to_left else (self.left, self.right)
        return comic(self.tmp / name, {"10.png": with_margin(9), "1.png": with_margin(5), "2.png": first, "3.png": second,
                                       "ComicInfo.xml": b"<x/>"})

    def info(self, path, number=1):
        return {"filename": path.name, "filepath": str(path), "number": number, "title": "T", "size": path.stat().st_size,
                "norm_filepath": norm_filepath(str(path)), "groups": [], "language": "en"}


class JoinTest(_Case):
    PICKS = {"pairs": [["2.png", "3.png"]], "rtl": True}

    def test_the_pages_of_a_spread_are_found_in_reading_order(self):
        for way in (True, False):
            pages = list(compressor.small_pages(self.chapter(right_to_left=way), 300))
            self.assertEqual([p[0] for p in pages], ["1.png", "2.png", "3.png", "10.png"])
            self.assertEqual(pages[0][1], (W, H))
            sides = [(size, compressor.compressor_stitch.edges(im)) for _n, size, im in pages]
            found, sure = compressor.compressor_stitch.find_pairs(sides, way)
            self.assertEqual(found, {1})
            self.assertGreater(sure, compressor.compressor_stitch.find_pairs(sides, not way)[1])

    def test_a_pair_becomes_one_page(self):
        source = self.chapter()
        before = source.read_bytes()
        copy = compressor.make_upload_copy(source, self.tmp / "copies", stitch=self.PICKS, compress=False)
        made = read(copy)
        self.assertEqual(list(made), ["10.png", "1.png", "2.webp", "ComicInfo.xml"])
        self.assertEqual(difference(made["2.webp"], self.whole), 0)             # not a pixel lost
        self.assertEqual(made["1.png"], read(source)["1.png"])
        self.assertEqual(source.read_bytes(), before)

    def test_with_compression_and_left_to_right(self):
        copy = compressor.make_upload_copy(self.chapter(right_to_left=False), self.tmp / "copies",
                                           stitch={"pairs": [["2.png", "3.png"]], "rtl": False})
        made = read(copy)
        self.assertEqual(sorted(made), ["1.webp", "10.webp", "2.webp", "ComicInfo.xml"])
        self.assertLess(difference(made["2.webp"], self.whole), 60)

    def test_webp_pages_lose_nothing_a_second_time(self):
        halves = [picture(im, "WEBP", quality=80) for im in (self.right, self.left)]
        source = comic(self.tmp / "a.cbz", {"1.webp": halves[0], "2.webp": halves[1]})
        made = read(compressor.make_upload_copy(source, self.tmp / "copies", stitch={"pairs": [["1.webp", "2.webp"]], "rtl": True}))
        with Image.open(io.BytesIO(halves[1])) as left:
            with Image.open(io.BytesIO(made["1.webp"])) as whole:
                self.assertIsNone(ImageChops.difference(whole.convert("RGB").crop((0, 0, W, H)), left.convert("RGB")).getbbox())

    def test_halves_of_different_sizes_and_colours(self):
        small = self.left.convert("L").resize((W // 2, H // 2))
        source = comic(self.tmp / "a.cbz", {"1.png": self.right, "2.png": small})
        made = read(compressor.make_upload_copy(source, self.tmp / "copies", stitch={"pairs": [["1.png", "2.png"]], "rtl": True}))
        with Image.open(io.BytesIO(made["1.webp"])) as whole:
            self.assertEqual(whole.size, (2 * W, H))

    def test_the_new_name_is_free(self):
        source = comic(self.tmp / "a.cbz", {"1.png": self.right, "1.jpg": picture(self.left, "JPEG"), "2.png": self.left})
        made = read(compressor.make_upload_copy(source, self.tmp / "copies", stitch={"pairs": [["1.png", "2.png"]], "rtl": True}))
        self.assertEqual(list(made)[0], "1_stitched.webp")
        self.assertEqual(len(made), 2)

    def test_pages_that_are_gone_stop_the_upload(self):
        sent = []
        result = compressor.upload_with_copy(self.info(self.chapter()), self.tmp / "copies", lambda *a: sent.append(a), enabled=True,
                                             stitch={"pairs": [["2.png", "99.png"]], "rtl": True})
        self.assertFalse(result["success"])
        self.assertIn("could not be stitched", result["error"])
        self.assertEqual(sent, [])
        self.assertEqual(list((self.tmp / "copies").iterdir()), [])

    def test_choice_for_one_file(self):
        picks = {"a": self.PICKS, "b": True}
        for choice, path, wanted in ((True, "a", (True, None)), (False, "a", (False, None)), (picks, "a", (False, self.PICKS)),
                                     (picks, "b", (True, None)), (picks, "c", (False, None)), ({}, "a", (False, None))):
            self.assertEqual(compressor.stitch_choice(choice, path), wanted)

    def test_picks_survive_a_saved_queue(self):
        job = SeriesJob(folder="x", stitch_spreads={"a": self.PICKS})
        self.assertEqual(SeriesJob.from_queue_entry(job.to_queue_entry()).stitch_spreads, {"a": self.PICKS})


class PreviewTest(_Case):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, files, remembered=None):
        dialog = StitchDialog(files, remembered=remembered)
        self.addCleanup(lambda: dialog.isVisible() and dialog.close())
        self.addCleanup(dialog._reader.close)
        self.assertFalse(dialog.continue_button.isEnabled())
        self.wait(lambda: not dialog._left)
        return dialog

    def wait(self, ready):
        end = time.time() + 15
        while not ready():
            self.assertLess(time.time(), end, "took too long")
            self.app.processEvents()
            time.sleep(0.005)

    def test_found_pairs_can_be_changed(self):
        info = self.info(self.chapter())
        dialog = self.dialog([info])
        self.assertTrue(dialog.continue_button.isEnabled())
        self.assertEqual(dialog.choice(), {info["norm_filepath"]: {"pairs": [["2.png", "3.png"]], "rtl": True}})
        self.assertIn("1 double page in 1 of 1 chapter.", dialog.footer.note.text())
        self.assertFalse(dialog.found_button.isVisibleTo(dialog))
        dialog.none_button.click()
        self.assertEqual(dialog.choice(), {})
        dialog.grid.toggle(2)                                        # page 3 with page 4
        self.assertEqual(dialog.choice()[info["norm_filepath"]]["pairs"], [["3.png", "10.png"]])
        self.assertFalse(dialog.grid.can_join(1))                    # page 3 is taken
        again = self.dialog([info], dialog.memory())
        self.assertEqual(again.choice(), dialog.choice())
        dialog.found_button.click()
        self.assertEqual(dialog.choice()[info["norm_filepath"]]["pairs"], [["2.png", "3.png"]])

    def test_reading_direction(self):
        dialog = self.dialog([self.info(self.chapter(right_to_left=False))])
        self.assertFalse(dialog.right_to_left)                       # found out by itself
        self.assertEqual(dialog.count(), 1)
        dialog.direction._select(True)
        self.assertEqual(dialog.count(), 0)

    def test_mouse_and_keys(self):
        dialog = self.dialog([self.info(self.chapter())])
        dialog.show()
        self.wait(lambda: len(dialog.grid.pictures) == 4)
        grid = dialog.grid
        self.assertEqual([t[2] for t in grid._tiles], [1, 2, 1])
        QTest.mouseClick(grid, Qt.LeftButton, Qt.NoModifier, grid._tiles[1][0].center())
        self.assertEqual(dialog.count(), 0)
        self.assertEqual(len(grid.pictures), 4)                      # not read again
        QTest.keyClick(grid, Qt.Key_Left)
        for _ in range(9):
            QTest.keyClick(grid, Qt.Key_Left)
        QTest.keyClick(grid, Qt.Key_Space)
        self.assertEqual(grid.pairs, {0})
        self.assertIn("apart", grid._tip(0))
        self.assertIn("can't", grid._tip(len(grid._tiles) - 1))
        QTest.mouseMove(grid, QPoint(5, 5))
        grid.grab()

    def test_a_chapter_that_cannot_be_read_is_left_to_mangadot(self):
        broken = self.tmp / "bad.cbz"
        broken.write_bytes(b"PK\x03\x04 broken")
        info = self.info(broken)
        dialog = self.dialog([info, self.info(self.chapter(), 2)])
        self.assertIs(dialog.choice()[info["norm_filepath"]], True)
        self.assertIs(dialog.views.currentWidget(), dialog.empty)
        self.assertIn("MangaDot decides", dialog.list.item(0).text())

    def test_closing_early_stops_the_reading(self):
        dialog = StitchDialog([self.info(self.chapter(f"{i}.cbz"), i) for i in range(12)])
        folder = Path(dialog._reader._folder.name)
        dialog.reject()
        self.assertFalse(folder.exists())
        self.assertEqual(dialog.result(), QDialog.Rejected)

    def test_the_switch_on_the_review_screen(self):
        info = self.info(self.chapter())
        review = TitleReviewScreen([info])
        self.addCleanup(review.close)
        review.stitch_spreads_check.setChecked(False)
        self.assertFalse(review.stitch_preview_check.isVisibleTo(review))
        review.stitch_spreads_check.setChecked(True)
        self.assertIs(review.stitch_spreads, True)                   # no preview: MangaDot decides
        finished = []
        review.review_finished.connect(finished.append)
        with patch.object(StitchDialog, "exec", return_value=QDialog.Rejected) as shown:
            review._on_proceed()
            shown.assert_not_called()
            self.assertEqual(len(finished), 1)
            review.stitch_preview_check.setChecked(True)
            self.assertTrue(review.stitch_pick_button.isVisibleTo(review))
            review._on_proceed()                                     # cancelled: nothing goes on
            shown.assert_called_once()
            self.assertEqual(len(finished), 1)

        def accept(dialog):
            self.wait(lambda: not dialog._left)
            dialog.accept()
            return dialog.result()
        with patch.object(StitchDialog, "exec", accept):
            review._on_proceed()
        self.assertEqual(len(finished), 2)
        self.assertEqual(review.stitch_spreads, {info["norm_filepath"]: {"pairs": [["2.png", "3.png"]], "rtl": True}})
        self.assertIn("1 stitched", review.stitch_pick_button.text())
        with patch.object(StitchDialog, "exec") as shown:
            review._on_proceed()                                     # picked already
            shown.assert_not_called()
        again = TitleReviewScreen([info])
        self.addCleanup(again.close)
        self.assertTrue(again.stitch_preview_check.isChecked())      # remembered
        again.stitch_spreads_check.setChecked(False)
        self.assertIs(again.stitch_spreads, False)


if __name__ == "__main__":
    unittest.main()
