"""Unit tests for core/rename_processor.py, core/tag_processor.py, core/file_manager.py, and core/search_filter.py."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import core.file_manager as fm_mod
import core.rename_processor as rp_mod
import core.search_filter as sf_mod
import core.tag_processor as tp_mod


def _make_png(path: Path, size: tuple[int, int] = (32, 32), color=(255, 0, 0)) -> None:
    img = Image.new('RGB', size, color)
    img.save(path, format='PNG')


class TestRenameProcessor(unittest.TestCase):
    def test_forward_shift_swap_case_only_and_undo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / 'dataset'
            undo_dir = root / 'undo'
            work.mkdir()
            undo_dir.mkdir()

            (work / 'img_0001.png').write_bytes(b'ONE')
            (work / 'img_0001.txt').write_text('one', encoding='utf-8')
            (work / 'img_0002.png').write_bytes(b'TWO')
            (work / 'img_0002.txt').write_text('two', encoding='utf-8')

            with mock.patch.object(rp_mod, 'UNDO_DIR', undo_dir):
                # Overlapping forward shift: img_0001 -> img_0002, img_0002 -> img_0003
                s, f, logs = rp_mod.RenameProcessor.rename_file_pairs(
                    str(work), 'img', 2, 4
                )
                self.assertEqual((s, f), (2, 0), logs)
                self.assertEqual((work / 'img_0002.png').read_bytes(), b'ONE')
                self.assertEqual((work / 'img_0003.png').read_bytes(), b'TWO')
                self.assertFalse((work / 'img_0001.png').exists())

                # Undo back to 0001 and 0002
                us, uf, ulogs = rp_mod.RenameProcessor.undo_rename(str(work))
                self.assertEqual((us, uf), (2, 0), ulogs)
                self.assertEqual((work / 'img_0001.png').read_bytes(), b'ONE')
                self.assertEqual((work / 'img_0002.png').read_bytes(), b'TWO')

                # Case-only rename on Windows/Linux (img_0001 -> IMG_0001)
                s2, f2, logs2 = rp_mod.RenameProcessor.rename_file_pairs(
                    str(work), 'IMG', 1, 4
                )
                self.assertEqual((s2, f2), (2, 0), logs2)
                actual_names = {p.name for p in work.iterdir()}
                self.assertIn('IMG_0001.png', actual_names)
                self.assertIn('IMG_0002.txt', actual_names)

                # Invalid base_name rejection
                s_bad, f_bad, _ = rp_mod.RenameProcessor.rename_file_pairs(
                    str(work), '../bad:name', 1, 4
                )
                self.assertEqual((s_bad, f_bad), (0, 0))

                preview = rp_mod.RenameProcessor.preview_rename(str(work), '../bad', 1, 4)
                self.assertTrue(
                    any('오류' in line or '경로' in line or '사용' in line for line in preview)
                )

    def test_duplicate_txt_collision_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / 'dataset'
            undo_dir = root / 'undo'
            work.mkdir()
            undo_dir.mkdir()

            # Two distinct image extensions sharing the same stem -> shared .txt stem
            (work / 'dup.png').write_bytes(b'PNG')
            (work / 'dup.jpg').write_bytes(b'JPG')
            (work / 'dup.txt').write_text('shared', encoding='utf-8')

            with mock.patch.object(rp_mod, 'UNDO_DIR', undo_dir):
                s, f, logs = rp_mod.RenameProcessor.rename_file_pairs(
                    str(work), 'item', 1, 3
                )
                self.assertEqual((s, f), (0, 2), logs)
                self.assertTrue(logs and '공유' in logs[0], logs)
                self.assertEqual((work / 'dup.png').read_bytes(), b'PNG')
                self.assertEqual((work / 'dup.jpg').read_bytes(), b'JPG')
                self.assertEqual((work / 'dup.txt').read_text(encoding='utf-8'), 'shared')


class TestTagProcessor(unittest.TestCase):
    def test_person_tags_escape_parity_csv_empty_and_bom_newline(self) -> None:
        content = '1girl, solo, (red eyes), \\(blue\\)'
        options = {
            'use_missing_tag': True,
            'missing_gender': 'girl',
            'missing_count': '1',
            'escape_parentheses': True,
            'use_csv_process': True,
            'csv_mode': 'delete',
            'csv_input_text': ' , , ',
            'csv_tags_set': {'solo'},
        }
        out, changes = tp_mod.TagProcessor.process_tags_logic(content, options)
        # 1girl is in PERSON_COUNT_TAGS -> must NOT insert duplicate 1girl
        self.assertEqual(out.count('1girl'), 1)
        # Parentheses escaped without double-escaping \(blue\)
        self.assertIn('\\(red eyes\\)', out)
        self.assertNotIn('\\\\(', out)
        # CSV 'solo' deleted
        self.assertNotIn('solo', out)
        self.assertTrue(changes)

        # UTF-8 BOM + CRLF trailing newline fidelity via process_single_file
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'bom_crlf.txt'
            p.write_bytes(b'\xef\xbb\xbf1girl, solo, (red eyes)\r\n')
            ok, msg, _, orig = tp_mod.TagProcessor.process_single_file(p, options)
            self.assertTrue(ok, msg)
            raw = p.read_bytes()
            self.assertFalse(raw.startswith(b'\xef\xbb\xbf'))  # utf-8-sig stripped BOM
            self.assertTrue(raw.endswith(b'\r\n'))             # CRLF ending preserved
            text = p.read_text(encoding='utf-8')
            self.assertIn('\\(red eyes\\)', text)
            self.assertNotIn('solo', text)

    def test_process_single_file_error_in_filename_and_did_move(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f_path = root / '오류_sample.txt'
            f_path.write_text('cat, dog', encoding='utf-8')

            ok, msg, changes, orig = tp_mod.TagProcessor.process_single_file(
                f_path,
                {'use_add': True, 'add_tags': 'cute'},
            )
            self.assertTrue(ok)
            self.assertTrue(msg.startswith('변경됨:'), msg)
            self.assertEqual(orig, 'cat, dog')
            self.assertIn('cute', f_path.read_text(encoding='utf-8'))
            self.assertFalse(any('위치 이동' in line for line in changes))

    def test_undo_preserves_file_on_partial_failure_and_preview_minimal_opts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / 'tags'
            undo_dir = root / 'undo'
            work.mkdir()
            undo_dir.mkdir()

            f1 = work / 'a.txt'
            f2 = work / 'b.txt'
            f1.write_text('tag_a', encoding='utf-8')
            f2.write_text('tag_b', encoding='utf-8')

            with mock.patch.object(tp_mod, 'UNDO_DIR', undo_dir):
                s, f, logs = tp_mod.TagProcessor.process_folder(
                    [f1, f2],
                    {'use_add': True, 'add_tags': 'added'},
                    num_cores=1,
                    folder_path=str(work),
                )
                self.assertEqual((s, f), (2, 0), logs)
                undo_files = list(undo_dir.glob('undo_tag_*.json'))
                self.assertEqual(len(undo_files), 1)

                # Replace f2 with a directory so undo fails for b.txt cleanly
                f2.unlink()
                f2.mkdir()
                us, uf, _ = tp_mod.TagProcessor.undo_last_processing(str(work))
                self.assertEqual((us, uf), (1, 1))
                # Undo file MUST remain because fail > 0
                self.assertTrue(undo_files[0].exists())

                # Remove blocking dir and re-undo -> now fails == 0 and undo file unlinked
                f2.rmdir()
                us2, uf2, _ = tp_mod.TagProcessor.undo_last_processing(str(work))
                self.assertEqual((us2, uf2), (2, 0))
                self.assertFalse(undo_files[0].exists())

            preview = tp_mod.TagProcessor.preview_tag_processing([f1], {})
            self.assertGreater(len(preview), 0)
            self.assertTrue(any('a.txt' in line or '대상' in line for line in preview), preview)


class TestFileManager(unittest.TestCase):
    def test_paired_bmp_tiff_not_orphans_and_empty_dest_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'p1.bmp').write_bytes(b'bmp')
            (root / 'p1.txt').write_text('ok', encoding='utf-8')
            (root / 'p2.tiff').write_bytes(b'tif')
            (root / 'p2.txt').write_text('ok', encoding='utf-8')
            (root / 'single_img.jpg').write_bytes(b'jpg')
            (root / 'single_txt.txt').write_text('alone', encoding='utf-8')

            mgr = fm_mod.FileManager(str(root))
            self.assertEqual([p.name for p in mgr.find_single_images()], ['single_img.jpg'])
            self.assertEqual([p.name for p in mgr.find_single_texts()], ['single_txt.txt'])

            s, f = mgr.move_files([root / 'single_img.jpg'], '')
            self.assertEqual((s, f), (0, 1))
            self.assertTrue((root / 'single_img.jpg').exists())


class TestSearchFilter(unittest.TestCase):
    def test_file_entry_cache_not_tag_demorgan_empty_not_and_paired_move(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'src'
            dst = root / 'dst'
            src.mkdir()
            dst.mkdir()

            p1 = src / 'alpha.bmp'
            _make_png(p1, size=(64, 48))
            t1 = src / 'alpha.txt'
            t1.write_text('girl, red_hair', encoding='utf-8')

            p2 = src / 'beta.png'
            _make_png(p2, size=(128, 96))
            t2 = src / 'beta.txt'
            t2.write_text('boy, blue_eyes', encoding='utf-8')

            # Lazy cache retains properties after deleting original
            entry = sf_mod.FileEntry(image_path=p1, txt_path=t1)
            entry.preload()
            _ = (entry.file_size_bytes, entry.resolution, entry.tag_content)
            p1.unlink()
            self.assertEqual(entry.resolution, (64, 48))
            self.assertIn('red_hair', entry.tag_content)
            _make_png(p1, size=(64, 48))

            # NOT tag De Morgan ('|'-delimited): exclude 'red_hair' OR 'blue_eyes' -> 0 results
            conds = [
                {'type': 'tag', 'mode': 'not', 'query': 'red_hair | blue_eyes'},
                {'type': 'size', 'mode': 'not', 'min_kb': None, 'max_kb': None},
                {'type': 'resolution', 'mode': 'not', 'min_w': None, 'max_w': None, 'min_h': None, 'max_h': None},
            ]
            none_res = sf_mod.search_files(str(src), False, conds, num_cores=1)
            self.assertEqual(none_res, [])

            # NOT 'blue_eyes' only -> keeps alpha.bmp
            conds[0]['query'] = 'blue_eyes'
            alpha_only = sf_mod.search_files(str(src), False, conds, num_cores=1)
            self.assertEqual([e.stem for e in alpha_only], ['alpha'])

            # Paired 'both' move with stem collision in dst
            (dst / 'alpha.bmp').write_bytes(b'existing')
            (dst / 'alpha.txt').write_text('existing', encoding='utf-8')

            bad_s, bad_f, _ = sf_mod.process_entries(alpha_only, 'move', 'both', '')
            self.assertEqual((bad_s, bad_f), (0, 1))

            same_s, same_f, _ = sf_mod.process_entries(alpha_only, 'move', 'both', str(src))
            self.assertEqual((same_s, same_f), (0, 0))
            self.assertTrue((src / 'alpha.bmp').exists())

            ok_s, ok_f, _ = sf_mod.process_entries(alpha_only, 'move', 'both', str(dst))
            self.assertEqual((ok_s, ok_f), (2, 0))
            self.assertTrue((dst / 'alpha_1.bmp').exists())
            self.assertTrue((dst / 'alpha_1.txt').exists())
            self.assertEqual((dst / 'alpha_1.txt').read_text(encoding='utf-8'), 'girl, red_hair')


if __name__ == '__main__':
    unittest.main()
