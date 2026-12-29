import sys
import tempfile
import unittest
from pathlib import Path
import os
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import framecraft as f
from privacy import local_path, offline
from studio_plan import choose


class LocalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.photo = self.root / "identity-비공개.jpg"
        self.x = np.random.default_rng(12).random((120, 160, 3), dtype=np.float32)
        exif = Image.Exif()
        exif[315] = "PrivateArtist"
        exif[274] = 6
        exif[34853] = {1: "N", 2: (12, 15, 20)}
        Image.fromarray(f.u8(self.x)).save(self.photo, exif=exif)

    def test_metadata(self):
        before = self.photo.read_bytes()
        image, _ = f.read(self.photo)
        self.assertEqual(image.shape, (160, 120, 3))
        for fmt in ("png16", "png", "jpg"):
            out, data, _ = f.export(
                self.photo, self.root, image, choose(image), fmt, None
            )
            self.assertNotIn("identity", out.name)
            self.assertNotIn(b"PrivateArtist", out.read_bytes())
            with Image.open(out) as im:
                self.assertFalse(im.getexif())
                self.assertIn("icc_profile", im.info)
            self.assertEqual(data["png_verified"], fmt != "jpg")
        self.assertEqual(before, self.photo.read_bytes())
        self.assertEqual(len(list(self.root.iterdir())), 4)

    def test_no_overwrite(self):
        a = f.store_file(self.root / "same.png", b"a")
        b = f.store_file(a, b"b")
        self.assertNotEqual(a, b)
        self.assertEqual(a.read_bytes(), b"a")

    def test_paths(self):
        for p in (
            "//host/share/image.jpg",
            r"\\host\share",
            "https://example.invalid/image.jpg",
        ):
            with self.assertRaises(ValueError):
                local_path(p)
        if sys.platform == "win32":
            with patch.dict(os.environ, {"OneDrive": str(self.root)}):
                with self.assertRaises(ValueError):
                    local_path(self.photo)
            with self.assertRaises(ValueError):
                local_path(str(self.photo) + ":ads")

    def test_offline(self):
        with self.assertRaises(PermissionError):
            offline("socket.connect", ())
        self.assertFalse(
            {"onnxruntime", "torch", "transformers"}.intersection(sys.modules)
        )

    def test_private_argument_errors(self):
        import contextlib
        import io
        import runpy

        launch = Path(__file__).resolve().parents[1] / "launch.py"
        parser = runpy.run_path(str(launch))["PrivateParser"](prog="launch.py")
        parser.add_argument("--angle", type=float)
        for args in (["private-photo.jpg"], ["--angle", "private-photo.jpg"]):
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as err:
                parser.parse_args(args)
            self.assertEqual(err.exception.code, 2)
            self.assertNotIn("private-photo", errors.getvalue())

    def test_text_metadata_removed(self):
        from PIL.PngImagePlugin import PngInfo

        meta = PngInfo()
        meta.add_text("Author", "SyntheticPrivateLabel")
        meta.add_itxt("XML:com.adobe.xmp", "<xmp>SyntheticPrivateLabel</xmp>")
        path = self.root / "SyntheticPrivateLabel.png"
        Image.fromarray(f.u8(self.x)).save(path, pnginfo=meta)
        image, notes = f.read(path)
        for fmt in ("jpg", "png", "png16"):
            out, _, warnings = f.export(
                path, self.root, image, choose(image), fmt, None, notes
            )
            self.assertNotIn("SyntheticPrivateLabel", out.name + str(warnings))
            self.assertNotIn(b"SyntheticPrivateLabel", out.read_bytes())
            with Image.open(out) as exported:
                self.assertNotIn("XML:com.adobe.xmp", exported.info)
                self.assertNotIn("Author", exported.info)

    def test_precision(self):
        path = f.store_file(self.root / "sixteen.png", f.save_bytes(self.x, "png16"))
        y, _ = f.read(path)
        np.testing.assert_allclose(self.x, y, atol=1 / 65535)

    def test_tile_boundaries(self):
        s = choose(self.x)
        np.testing.assert_allclose(
            f.develop(self.x, s, tile=64), f.develop(self.x, s), atol=2e-4
        )

    def test_light_map_across_tiles(self):
        # Include a manual print, which has a separate peripheral light mask.
        for style in ("clean", "ember", "graphite", "neon"):
            for spatial in (False, True):
                s = f.Settings(style=style, spatial=spatial, adaptive=True)
                np.testing.assert_allclose(
                    f.develop(self.x, s, tile=49), f.develop(self.x, s), atol=2e-4
                )

    def test_keep_strong_red(self):
        x = np.full_like(self.x, (0.78, 0.04, 0.03))
        x[:, 80:] = 0.3
        s = f.Settings(style="clean", adaptive=True, rolloff=True, spatial=True)
        after = f.develop(x, s)
        old = f.develop(x, f.replace(s, spatial=False))
        self.assertLess(abs(after[:, :60] - x[:, :60]).mean(),
                        abs(old[:, :60] - x[:, :60]).mean())

    def test_same_size_replacement(self):
        path = self.root / "replace.bmp"
        Image.new("RGB", (100, 80), "red").save(path)
        before = path.stat()
        _, _, signature = f.read_verified(path)
        f.read_verified(path, signature)
        Image.new("RGB", (100, 80), "blue").save(path)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(before.st_size, path.stat().st_size)
        self.assertEqual(before.st_mtime_ns, path.stat().st_mtime_ns)
        with patch.object(f, "_decode") as decode, self.assertRaises(ValueError):
            f.read_verified(path, signature)
        decode.assert_not_called()

    def test_decoders_do_not_reopen_path(self):
        path = self.root / "original.png"
        path.write_bytes(f.save_bytes(self.x, "png16"))
        with patch.object(f.np, "fromfile", side_effect=AssertionError):
            restored, _, _ = f.read_verified(path)
        np.testing.assert_allclose(restored, self.x, atol=1 / 65535)

    def test_uninformative_frame(self):
        for c in (0, 0.5, 1):
            a = np.full_like(self.x, c)
            np.testing.assert_array_equal(a, f.develop(a, choose(a)))

    def test_geometry(self):
        for kwargs in (dict(angle=1.2), dict(radial=0.015, perspective=(0.01, -0.03))):
            out, data, _ = f.export(
                self.photo, self.root, self.x, f.Settings(**kwargs), "png16", None
            )
            self.assertTrue(data["png_verified"])
            with Image.open(out) as im:
                self.assertLess(im.width, 160)
        with self.assertRaises(ValueError):
            f.Settings(angle=2, radial=0.01).validate()

    def test_rotated_gray(self):
        gray = np.arange(120 * 160, dtype=np.uint16).reshape(120, 160) * 3
        exif = Image.Exif()
        exif[274] = 6
        p = self.root / "gray.png"
        Image.fromarray(gray).save(p, exif=exif)
        x, _ = f.read(p)
        np.testing.assert_allclose(x[:, :, 0], np.rot90(gray, -1) / 65535, atol=0.00002)

    def test_panorama(self):
        x = np.tile(self.x, (1, 12, 1))
        self.assertGreater(choose(x).strength, 0)
        self.assertEqual(choose(x, "silver").style, "silver")
        self.assertEqual(choose(np.full_like(self.x, 0.4), "silver").style, "silver")

    def test_modes(self):
        for m in ("story", "soft", "silver", "classic", "original"):
            y = f.develop(self.x, choose(self.x, m))
            self.assertTrue(np.isfinite(y).all() and y.min() >= 0 and y.max() <= 1)
            np.testing.assert_array_equal(y, f.develop(self.x, choose(self.x, m)))

    def test_unedited_copy(self):
        image, notes = f.read(self.photo)
        plan = choose(image, "original")
        np.testing.assert_array_equal(f.develop(image, plan), image)
        out, _, _ = f.export(self.photo, self.root, image, plan, "png16", None, notes)
        np.testing.assert_allclose(f.read(out)[0], image, atol=1 / 65535)
        with Image.open(out) as im:
            self.assertFalse(im.getexif())
        self.assertNotIn(b"PrivateArtist", out.read_bytes())

    def test_classic_versus_story(self):
        self.assertFalse(choose(self.x, "classic").spatial)
        self.assertTrue(choose(self.x, "story").spatial)
        self.assertTrue(choose(self.x, "focus").spatial)
        self.assertFalse(choose(self.x, "soft").spatial)

    def test_partial_cleanup(self):
        def fail(_):
            raise OSError("simulated")

        with self.assertRaises(OSError):
            f.store_file(self.root / "bad.jpg", b"data", fail)
        self.assertEqual(list(self.root.iterdir()), [self.photo])

    def test_hidden_channels(self):
        a = np.full((256, 300, 4), 65535, dtype="uint16")
        for alpha in (0, 65534):
            a[0, 0, 3] = alpha
            path = self.root / "hidden.png"
            path.write_bytes(f.cv.imencode(".png", a)[1].tobytes())
            with self.assertRaises(ValueError):
                f.read(path)

    def test_centers(self):
        from studio_plan import guide

        s = choose(self.x)
        self.assertEqual(guide(self.x, s, []), s)
        q = guide(self.x, s, [(0.25, 0.3), (0.75, 0.7)])
        self.assertEqual(q.anchor, (0.5, 0.5))
        self.assertFalse(q.frame)
        self.assertTrue(np.isfinite(f.develop(self.x, q)).all())

    def test_composition(self):
        from composition import frame

        x = np.full((320, 256, 3), 0.6, dtype=np.float32)
        self.assertFalse(frame(x))
        x[150:260, 100:160] = 0.2
        box = frame(x)
        self.assertTrue(box)
        a, b, c, d = box
        self.assertTrue(
            (c - a) * (d - b) > 0.60
            and a < 100 / 256
            and c > 160 / 256
            and b < 150 / 320
            and d > 260 / 320
        )

    def test_local_only(self):
        plan = f.Settings(local_only=True, spots=((0.5, 0.5, 0.18, 0.38),))
        y = f.develop(self.x, plan)
        np.testing.assert_array_equal(self.x[:20], y[:20])
        self.assertGreater(abs(y - self.x).max(), 0.001)

    def test_reject(self):
        f1 = self.root / "fake.jpg"
        f1.write_bytes(b"test")
        with self.assertRaises((OSError, ValueError)):
            f.read(f1)
        f2 = self.root / "alpha.png"
        Image.new("RGBA", (128, 128)).save(f2)
        with self.assertRaises(ValueError):
            f.read(f2)


if __name__ == "__main__":
    unittest.main()
