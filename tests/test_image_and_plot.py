"""Unit tests for image/metadata.py, image/converter_engine.py, image/file_utils.py, and core/xyz_plot_engine.py."""

from __future__ import annotations

import gzip
import os
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np
import piexif
from PIL import Image

import core.xyz_plot_engine as xyz
import image.converter_engine as ce
import image.file_utils as fu
import image.metadata as md
import utils.settings as settings_mod


def _make_legacy_row_major_stealth(payload: str, compressed: bool = True) -> Image.Image:
    """Construct a legacy row-major 16-byte NUL-padded stealth alpha PNG."""
    raw = gzip.compress(payload.encode('utf-8')) if compressed else payload.encode('utf-8')
    sig = b'stealth_pngcomp\x00' if compressed else b'stealth_pnginfo\x00'
    blob = sig + struct.pack('>I', len(raw) * 8) + raw
    bits = np.unpackbits(np.frombuffer(blob, dtype=np.uint8))

    arr = np.full((128, 128, 4), 200, dtype=np.uint8)
    arr[:, :, 3] = 254  # Clear LSB across alpha
    flat_alpha = arr[:, :, 3].reshape(-1)
    flat_alpha[:bits.size] = (flat_alpha[:bits.size] & 0xFE) | bits
    return Image.fromarray(arr, mode='RGBA')


class TestImageMetadata(unittest.TestCase):
    def test_stealth_roundtrip_modes_legacy_capacity_and_corrupt(self) -> None:
        base_rgba = Image.new('RGBA', (128, 128), (120, 140, 160, 255))
        base_rgb = Image.new('RGB', (128, 128), (90, 100, 110))
        payload = 'masterpiece, 1girl, solo, prompt=test'

        for mode, img, comp in (
            ('alpha', base_rgba, True),
            ('alpha', base_rgba, False),
            ('rgb', base_rgb, True),
            ('rgb', base_rgb, False),
        ):
            embedded = md.embed_stealth_pnginfo(img, payload, mode=mode, compressed=comp)
            extracted = md.extract_stealth_pnginfo(embedded)
            self.assertIsNotNone(extracted, (mode, comp))
            self.assertEqual(extracted['data'], payload)
            self.assertEqual(extracted['mode'], mode)
            self.assertEqual(extracted['compressed'], comp)

        # Legacy 16-byte NUL-padded row-major fallback
        legacy_img = _make_legacy_row_major_stealth('legacy_payload_ok', compressed=True)
        legacy_res = md.extract_stealth_pnginfo(legacy_img)
        self.assertIsNotNone(legacy_res)
        self.assertEqual(legacy_res['data'], 'legacy_payload_ok')

        # Capacity overflow raises ValueError
        tiny = Image.new('RGBA', (8, 8), (0, 0, 0, 255))
        with self.assertRaises(ValueError):
            md.embed_stealth_pnginfo(tiny, 'x' * 500, mode='alpha', compressed=False)

        # Corrupt payload with valid 15B header + bad gzip bytes -> None
        bad_payload = b'\x00\xff\x01\x02invalid_gzip_stream'
        hdr = b'stealth_pngcomp' + struct.pack('>I', len(bad_payload) * 8) + bad_payload
        hdr_bits = np.unpackbits(np.frombuffer(hdr, dtype=np.uint8))
        arr = np.full((128, 128, 4), 200, dtype=np.uint8)
        col_alpha = arr[:, :, 3].T.reshape(-1)
        col_alpha[:hdr_bits.size] = (col_alpha[:hdr_bits.size] & 0xFE) | hdr_bits
        arr[:, :, 3] = col_alpha.reshape(128, 128).T
        self.assertIsNone(md.extract_stealth_pnginfo(Image.fromarray(arr, mode='RGBA')))

    def test_prepare_save_options_exif_41729_and_preserve_disabled(self) -> None:
        exif_dict = {
            '0th': {piexif.ImageIFD.Make: b'TestCam'},
            'Exif': {41729: 1, piexif.ExifIFD.UserComment: b'ASCII\x00\x00\x00hello'},
            'GPS': {},
            '1st': {},
            'thumbnail': None,
        }
        source_meta = {
            'standard_metadata': {'exif': exif_dict, 'icc_profile': None, 'dpi': (72, 72)},
            'png_text_data': {},
            'stealth_pnginfo': None,
        }
        opts = md.prepare_save_options(
            source_meta, 'JPG', {'preserve_enabled': True, 'preservation_methods': {'exif': True}}
        )
        self.assertIn('exif', opts)
        self.assertIsInstance(opts['exif'], bytes)
        # Original caller dict must not be mutated
        self.assertEqual(exif_dict['Exif'][41729], 1)

        # Disabled preservation returns empty dict
        self.assertEqual(
            md.prepare_save_options(source_meta, 'JPG', {'preserve_enabled': False}),
            {},
        )


class TestConverterEngineAndFileUtils(unittest.TestCase):
    def test_orient_image_and_prepare_image_for_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'oriented.jpg'
            img = Image.new('RGB', (60, 40), (20, 120, 220))
            exif_bytes = piexif.dump({'0th': {piexif.ImageIFD.Orientation: 6}})
            img.save(p, format='JPEG', exif=exif_bytes)

            with Image.open(p) as opened:
                oriented = ce.orient_image(opened)
                self.assertEqual(oriented.size, (40, 60))
                # Second orient_image must not rotate again
                oriented_twice = ce.orient_image(oriented)
                self.assertEqual(oriented_twice.size, (40, 60))

        # Format conversions
        cmyk = Image.new('CMYK', (16, 16), (0, 128, 255, 0))
        self.assertEqual(ce.prepare_image_for_format(cmyk, 'PNG').mode, 'RGB')
        self.assertEqual(ce.prepare_image_for_format(cmyk, 'GIF').mode, 'RGB')

        pa = Image.new('RGBA', (16, 16), (100, 150, 200, 128)).convert('PA')
        self.assertEqual(ce.prepare_image_for_format(pa, 'JPEG').mode, 'RGB')

        la = Image.new('LA', (16, 16), (180, 128))
        self.assertEqual(ce.prepare_image_for_format(la, 'JPEG').mode, 'RGB')

        i16 = Image.fromarray(np.full((16, 16), 30000, dtype=np.uint16))
        self.assertIn(i16.mode, ('I;16', 'I'))
        self.assertEqual(ce.prepare_image_for_format(i16, 'JPEG').mode, 'L')
        self.assertIn(ce.prepare_image_for_format(i16, 'PNG').mode, ('I;16', 'L'))

    def test_convert_jpg_alias_and_batch_overwrite_original_paths_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'in.png'
            out_dir = root / 'out'
            out_dir.mkdir()
            Image.new('RGB', (32, 32), (255, 100, 50)).save(src)

            s = settings_mod._default_converter_settings()
            s['output_settings']['target_folder'] = str(out_dir)
            s['output_settings']['target_format'] = 'JPG'
            s['output_settings']['use_suffix'] = False
            s['output_settings']['naming_pattern'] = '{original_name}'
            s['conversion_settings']['multiprocessing_enabled'] = False

            res = ce.convert_image(str(src), s)
            self.assertEqual(res['status'], 'success', res)
            out_file = Path(res['output'])
            self.assertTrue(out_file.exists())
            with Image.open(out_file) as verify_img:
                self.assertEqual(verify_img.format, 'JPEG')

            # Batch overwrite in place (output_to_input + overwrite + same format)
            in_place = root / 'same.png'
            Image.new('RGB', (32, 32), (10, 20, 30)).save(in_place)
            s2 = settings_mod._default_converter_settings()
            s2['output_settings']['target_format'] = 'png'
            s2['output_settings']['output_to_input'] = True
            s2['output_settings']['input_conflict_mode'] = 'overwrite'
            s2['output_settings']['use_suffix'] = False
            s2['output_settings']['naming_pattern'] = '{original_name}'
            s2['conversion_settings']['multiprocessing_enabled'] = False

            batch_res = ce.batch_convert_images([str(in_place)], s2)
            self.assertEqual(len(batch_res['success']), 1, batch_res)
            self.assertNotIn(str(in_place), batch_res['original_paths'])
            self.assertTrue(in_place.exists())

    def test_webp_white_background_option_static_animated_and_png_unaffected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / 'out'
            out_dir.mkdir()

            # 1. RGBA with transparent, semi-transparent, and opaque pixels
            rgba_src = root / 'alpha.png'
            rgba_img = Image.new('RGBA', (16, 16), (0, 0, 0, 0))
            for x in range(8, 16):
                for y in range(8):
                    rgba_img.putpixel((x, y), (255, 0, 0, 128))
            for x in range(8, 16):
                for y in range(8, 16):
                    rgba_img.putpixel((x, y), (10, 20, 30, 255))
            rgba_img.save(rgba_src)

            def _make_settings(fmt: str, white_bg: bool) -> dict:
                s = settings_mod._default_converter_settings()
                s['output_settings']['target_folder'] = str(out_dir)
                s['output_settings']['target_format'] = fmt
                s['output_settings']['use_suffix'] = False
                s['output_settings']['naming_pattern'] = '{original_name}'
                s['output_settings']['overwrite_policy'] = 'overwrite'
                s['conversion_settings']['quality_enabled'] = True
                s['conversion_settings']['quality_value'] = 100
                s['conversion_settings']['webp_white_bg'] = white_bg
                s['processing_settings']['multiprocessing_enabled'] = False
                return s

            # Default webp_white_bg=False preserves RGBA transparency
            res_keep = ce.convert_image(str(rgba_src), _make_settings('webp', False))
            self.assertEqual(res_keep['status'], 'success', res_keep)
            with Image.open(res_keep['output']) as kept:
                self.assertEqual(kept.format, 'WEBP')
                self.assertEqual(kept.mode, 'RGBA')
                self.assertEqual(kept.getpixel((0, 0))[3], 0)

            # webp_white_bg=True composites transparent pixels onto white RGB
            res_white = ce.convert_image(str(rgba_src), _make_settings('webp', True))
            self.assertEqual(res_white['status'], 'success', res_white)
            with Image.open(res_white['output']) as flattened:
                self.assertEqual(flattened.format, 'WEBP')
                self.assertEqual(flattened.mode, 'RGB')
                self.assertEqual(flattened.getpixel((0, 0)), (255, 255, 255))
                self.assertEqual(flattened.getpixel((12, 2)), (255, 127, 127))
                self.assertEqual(flattened.getpixel((12, 12)), (10, 20, 30))

            # LA and palette P with transparency -> white RGB
            la_src = root / 'la.png'
            Image.new('LA', (8, 8), (0, 0)).save(la_src)
            res_la = ce.convert_image(str(la_src), _make_settings('webp', True))
            self.assertEqual(res_la['status'], 'success', res_la)
            with Image.open(res_la['output']) as la_out:
                self.assertEqual(la_out.mode, 'RGB')
                self.assertEqual(la_out.getpixel((0, 0)), (255, 255, 255))

            p_src = root / 'pal.png'
            p_img = Image.new('P', (8, 8), 0)
            p_img.putpalette([0, 0, 0, 255, 0, 0] + [0, 0, 0] * 254)
            p_img.info['transparency'] = 0
            p_img.save(p_src, transparency=0)
            res_p = ce.convert_image(str(p_src), _make_settings('webp', True))
            self.assertEqual(res_p['status'], 'success', res_p)
            with Image.open(res_p['output']) as p_out:
                self.assertEqual(p_out.mode, 'RGB')
                self.assertEqual(p_out.getpixel((0, 0)), (255, 255, 255))

            # Animated transparent GIF -> animated WEBP with white background on every frame
            gif_src = root / 'anim.gif'
            f0 = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
            f0.putpixel((2, 2), (255, 0, 0, 255))
            f1 = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
            f1.putpixel((5, 5), (0, 0, 255, 255))
            f0.save(gif_src, format='GIF', save_all=True, append_images=[f1], duration=[100, 100], disposal=2, transparency=0)
            res_anim = ce.convert_image(str(gif_src), _make_settings('webp', True))
            self.assertEqual(res_anim['status'], 'success', res_anim)
            with Image.open(res_anim['output']) as anim_out:
                self.assertEqual(anim_out.format, 'WEBP')
                self.assertEqual(getattr(anim_out, 'n_frames', 1), 2)
                for idx in range(2):
                    anim_out.seek(idx)
                    px = anim_out.convert('RGBA').getpixel((0, 0))
                    self.assertEqual(px, (255, 255, 255, 255))

            # webp_white_bg=True must NOT alter PNG alpha preservation
            res_png = ce.convert_image(str(rgba_src), _make_settings('png', True))
            self.assertEqual(res_png['status'], 'success', res_png)
            with Image.open(res_png['output']) as png_out:
                self.assertEqual(png_out.format, 'PNG')
                self.assertEqual(png_out.mode, 'RGBA')
                self.assertEqual(png_out.getpixel((0, 0))[3], 0)

    def test_file_utils_sanitization_access_and_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Unsupported '{0}' format placeholder and trailing slash sanitization
            out = fu.generate_output_filename(
                str(root / 'photo.png'), str(root), 'png', naming_pattern='{0}/sub\\name:'
            )
            self.assertTrue(Path(out).parent == root)
            self.assertNotIn(':', Path(out).name)
            self.assertNotIn('/', Path(out).name)

            new_writable = root / 'sub_new' / 'file.txt'
            self.assertFalse(new_writable.exists())
            # Parent doesn't exist yet? Create parent for 'w' mode check
            new_writable.parent.mkdir()
            self.assertTrue(fu.validate_file_access(str(new_writable), mode='w'))

            src_file = root / 'orig.png'
            src_file.write_bytes(b'data1')
            bk_dir = root / 'backups'
            b1 = fu.create_backup(str(src_file), str(bk_dir))
            b2 = fu.create_backup(str(src_file), str(bk_dir))
            self.assertIsNotNone(b1)
            self.assertIsNotNone(b2)
            self.assertNotEqual(b1, b2)
            self.assertTrue(Path(b1).exists() and Path(b2).exists())


class TestXYZPlotEngine(unittest.TestCase):
    def test_build_plot_preview_crop_transparent_labels_and_empty_custom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f1 = root / 'r1'
            f2 = root / 'r2'
            f1.mkdir()
            f2.mkdir()

            # Odd size solid red image -> crop must produce zero black border pixels
            Image.new('RGB', (101, 73), (255, 0, 0)).save(f1 / 'a_img.png')
            Image.new('RGB', (101, 73), (255, 0, 0)).save(f1 / 'b_img.png')

            # Transparent LA and P images -> must composite onto white background
            la_img = Image.new('LA', (64, 64), (0, 0))  # fully transparent black -> white
            la_img.save(f2 / 'a_img.png')
            p_img = Image.new('P', (64, 64), 0)
            p_img.putpalette([0, 0, 0] + [255, 255, 255] * 255)
            p_img.info['transparency'] = 0
            p_img.save(f2 / 'b_img.png', transparency=0)

            cfg_crop = xyz.XYPlotConfig(
                entries=[xyz.FolderEntry(str(f1), 'row1'), xyz.FolderEntry(str(f2), 'row2')],
                col_labels=['c1', 'c2'],
                row_labels_extra=['', 'custom_row_2'],
                grid_cols=2,
                grid_rows=2,
                resize_base=xyz.RESIZE_CUSTOM,
                resize_custom_wh=(100, 100),
                resize_method=xyz.METHOD_CROP,
                padding_enabled=False,
            )
            res = xyz.build_plot(cfg_crop)
            self.assertTrue(res.success, res.error_msg)
            self.assertIsNotNone(res.image)
            self.assertEqual(res.image.mode, 'RGB')

            # Preview streaming produces valid RGB image too
            prev = xyz.build_preview(cfg_crop)
            self.assertTrue(prev.success, prev.error_msg)
            self.assertIsNotNone(prev.image)

            # Single red cell crop test: entire image (with col_labels=[] and row_labels=[''] -> tight)
            # has zero pure black border pixels (all pixels red (255, 0, 0)).
            cfg_single_crop = xyz.XYPlotConfig(
                entries=[xyz.FolderEntry(str(f1), '')],
                col_labels=[''],
                row_labels_extra=[''],
                grid_cols=1,
                grid_rows=1,
                resize_base=xyz.RESIZE_CUSTOM,
                resize_custom_wh=(100, 100),
                resize_method=xyz.METHOD_CROP,
                padding_enabled=False,
            )
            # Pass single-image folder to isolate cell crop pixels cleanly
            f_single = root / 'single'
            f_single.mkdir()
            Image.new('RGB', (101, 73), (255, 0, 0)).save(f_single / 'only.png')
            cfg_single_crop.entries = [xyz.FolderEntry(str(f_single), '')]
            crop_res = xyz.build_plot(cfg_single_crop)
            self.assertTrue(crop_res.success, crop_res.error_msg)
            arr = np.asarray(crop_res.image)
            # Crop cell area has 1px grid border (180,180,180) and pure red interior (no IEEE-754 black gap)
            cell_region = arr[-100:, -100:]
            cell_interior = arr[-99:-1, -99:-1]
            self.assertEqual(cell_interior.shape, (98, 98, 3))
            self.assertTrue(np.all(cell_interior == np.array([255, 0, 0], dtype=np.uint8)))
            self.assertFalse(np.any(np.all(cell_region == 0, axis=-1)))

            # Transparent P and LA cell composite -> white interior (no black fill)
            f_trans = root / 'trans'
            f_trans.mkdir()
            la_img.save(f_trans / 'la.png')
            p_img.save(f_trans / 'p.png', transparency=0)
            cfg_trans = xyz.XYPlotConfig(
                entries=[xyz.FolderEntry(str(f_trans), '')],
                col_labels=['', ''],
                row_labels_extra=[''],
                grid_cols=2,
                grid_rows=1,
                resize_base=xyz.RESIZE_CUSTOM,
                resize_custom_wh=(64, 64),
                resize_method=xyz.METHOD_SCALE,
                padding_enabled=False,
            )
            trans_res = xyz.build_plot(cfg_trans)
            self.assertTrue(trans_res.success, trans_res.error_msg)
            t_arr = np.asarray(trans_res.image)
            t_cells = t_arr[-64:, -128:]
            self.assertGreaterEqual(int(t_cells.min()), 180)
            self.assertTrue(np.all(t_arr[-63:-1, -63:-1] == 255))
            self.assertTrue(np.all(t_arr[-63:-1, -127:-65] == 255))

            # RESIZE_CUSTOM on empty grid returns cleanly without crashing
            cfg_empty = xyz.XYPlotConfig(
                entries=[],
                col_labels=[],
                row_labels_extra=[],
                grid_cols=0,
                grid_rows=0,
                resize_base=xyz.RESIZE_CUSTOM,
                resize_custom_wh=(128, 128),
            )
            empty_res = xyz.build_plot(cfg_empty)
            self.assertFalse(empty_res.success)


if __name__ == '__main__':
    unittest.main()
