"""Unit tests for DatasetAnalyzer, repeat_algorithms, ComplexityTagger, and DuplicateFinder."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import core.complexity_tagger as ct_mod
import core.dataset_analyzer as da_mod
import core.duplicate_finder as df_mod
import core.repeat_algorithms as ra_mod


def _save_solid_png(path: Path, size: tuple[int, int], color: tuple[int, ...], mode: str = 'RGB') -> None:
    img = Image.new(mode, size, color)
    img.save(path, format='PNG')


class TestDatasetAnalyzerAndRepeats(unittest.TestCase):
    def test_log_ratio_bucket_and_symmetric_ar_mismatch(self) -> None:
        buckets = [0.5, 1.0, 2.0]
        self.assertEqual(da_mod.DatasetAnalyzer._best_bucket_index(1.3, buckets), 1)
        self.assertEqual(da_mod.DatasetAnalyzer._best_bucket_index(1.6, buckets), 2)
        self.assertEqual(da_mod.DatasetAnalyzer._best_bucket_index(1.9, buckets), 2)
        self.assertEqual(da_mod.DatasetAnalyzer._best_bucket_index(1.0 / 1.9, buckets), 0)

        self.assertTrue(da_mod.DatasetAnalyzer._is_ar_mismatch(1.31, 1.0, 1.3))
        self.assertTrue(da_mod.DatasetAnalyzer._is_ar_mismatch(1.0, 1.31, 1.3))
        self.assertFalse(da_mod.DatasetAnalyzer._is_ar_mismatch(1.29, 1.0, 1.3))
        self.assertFalse(da_mod.DatasetAnalyzer._is_ar_mismatch(1.0, 1.29, 1.3))

    def test_waste_guards_and_pooled_waste(self) -> None:
        self.assertEqual(
            da_mod.DatasetAnalyzer.calculate_waste({'1024x1024': 5}, 2, batch_total=0),
            (0, 0.0, 0),
        )
        folders = [
            {'buckets': {'1024x1024': 1}, 'repeat': 1},
            {'buckets': {'1024x1024': 1}, 'repeat': 1},
        ]
        # Individually each has remainder 1 with batch=2, but pooled total = 2 -> 0 waste
        waste, ratio, total_steps = da_mod.DatasetAnalyzer.calculate_pooled_waste(folders, batch_total=2)
        self.assertEqual(waste, 0)
        self.assertEqual(ratio, 0.0)
        self.assertEqual(total_steps, 1)

    def test_scan_directories_and_snapshot_collect_non_leaf_images(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _save_solid_png(root / 'root_img.png', (128, 128), (10, 20, 30))
            (root / 'root_img.txt').write_text('root', encoding='utf-8')
            mid = root / 'mid'
            mid.mkdir()
            _save_solid_png(mid / 'mid_img.png', (128, 128), (40, 50, 60))
            (mid / 'mid_img.txt').write_text('mid', encoding='utf-8')
            leaf = mid / 'leaf'
            leaf.mkdir()
            _save_solid_png(leaf / 'leaf_img.png', (128, 128), (70, 80, 90))

            scanned = da_mod.DatasetAnalyzer.scan_directories(
                str(root), recursive=True, include_empty=False, include_untagged=True, num_cores=1
            )
            scanned_paths = {Path(d['folder_path']).resolve(): d['count'] for d in scanned}
            self.assertEqual(scanned_paths[root.resolve()], 1)
            self.assertEqual(scanned_paths[mid.resolve()], 1)
            self.assertEqual(scanned_paths[leaf.resolve()], 1)

            snap1 = da_mod.DatasetSnapshot.collect(str(root))
            self.assertIsNotNone(snap1)
            self.assertEqual(snap1['total_images'], 3)
            self.assertEqual(snap1['total_pairs'], 2)

            (mid / 'mid_img.txt').unlink()
            snap2 = da_mod.DatasetSnapshot.collect(str(root))
            diff = da_mod.DatasetSnapshot.compare(snap1, snap2)
            self.assertEqual(diff['summary']['delta_pairs'], -1)
            self.assertEqual(diff['summary']['changed_count'], 1)

    def test_batch_mover_windows_safe_number_self_guard_and_merge_pairs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'src_folder'
            dst_root = root / 'dest_root'
            src.mkdir()
            dst_root.mkdir()
            dst_existing = dst_root / 'char_a'
            dst_existing.mkdir()

            (dst_existing / 'img.webp').write_bytes(b'old_webp')
            (dst_existing / 'img.txt').write_text('old_txt', encoding='utf-8')

            # Self-path guard: src -> src must be a no-op
            _save_solid_png(src / 'img.png', (32, 32), (1, 2, 3))
            da_mod.BatchMover.process_one_folder(
                str(src), str(src), src.name, str(root), op='move', dup='merge'
            )
            self.assertTrue((src / 'img.png').exists())

            # dup='number' creates char_a_1 (not forbidden '|' char)
            copy_src = root / 'copy_src'
            copy_src.mkdir()
            (copy_src / 'sample.png').write_bytes(b'png')
            da_mod.BatchMover.process_one_folder(
                str(copy_src), str(dst_existing), 'char_a', str(dst_root), op='copy', dup='number'
            )
            self.assertTrue((dst_root / 'char_a_1' / 'sample.png').exists())

            # dup='merge' with conflicting img.webp + img.txt allocates matching _000001 stem
            merge_src = root / 'merge_src'
            merge_src.mkdir()
            (merge_src / 'img.webp').write_bytes(b'new_webp')
            (merge_src / 'img.txt').write_text('new_txt', encoding='utf-8')
            da_mod.BatchMover.process_one_folder(
                str(merge_src), str(dst_existing), 'char_a', str(dst_root), op='move', dup='merge'
            )
            self.assertTrue((dst_existing / 'img_000001.webp').exists())
            self.assertTrue((dst_existing / 'img_000001.txt').exists())
            self.assertEqual((dst_existing / 'img_000001.txt').read_text(encoding='utf-8'), 'new_txt')

    def test_repeat_algorithms_variants(self) -> None:
        folders = [
            {'count': 10, 'buckets': {'1024x1024': 10}},
            {'count': 40, 'buckets': {'1024x1024': 40}},
            {'count': 100, 'buckets': {'1024x1024': 100}},
        ]
        opt = ra_mod.calculate_optimal_repeats(folders, batch_total=2, tolerance=3.0)
        geo = ra_mod.calculate_equalize_repeats(folders, batch_total=2, target_mode='geomean')
        stable = ra_mod.calculate_stable_average_repeats(folders, batch_total=2)
        for res in (opt, geo, stable):
            self.assertEqual(len(res), 3)
            self.assertTrue(all(r >= 1 for r in res), res)


class TestComplexityTagger(unittest.TestCase):
    def test_v11_dark_saturation_color_temp_mid_caption_and_lock(self) -> None:
        self.assertEqual(ct_mod.METRIC_VERSION, 'v11')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_parent = root / 'ws'
            ws_parent.mkdir()
            ds = root / 'ds'
            ds.mkdir()
            sub = ds / 'sub'
            sub.mkdir()

            navy = ds / 'navy.png'
            gray = ds / 'gray.png'
            near_blk_a = ds / 'blk_a.png'
            near_blk_b = ds / 'blk_b.png'
            sub_img = sub / 'sub.png'

            _save_solid_png(navy, (64, 64), (0, 0, 40))
            _save_solid_png(gray, (64, 64), (20, 20, 20))
            _save_solid_png(near_blk_a, (64, 64), (2, 2, 2))
            _save_solid_png(near_blk_b, (64, 64), (3, 2, 1))
            _save_solid_png(sub_img, (64, 64), (80, 120, 160))

            _, _, m_navy = ct_mod.analyze_image(str(navy))
            _, _, m_gray = ct_mod.analyze_image(str(gray))
            _, _, m_ba = ct_mod.analyze_image(str(near_blk_a))
            _, _, m_bb = ct_mod.analyze_image(str(near_blk_b))

            self.assertGreater(m_navy['saturation'], 0.0)
            self.assertEqual(m_gray['saturation'], 0.0)
            self.assertGreater(m_navy['saturation'], m_gray['saturation'])
            # Damped color_temperature keeps extreme dark (3,2,1) bounded instead of blowing up to 0.5
            self.assertLess(abs(m_ba['color_temperature']), 0.05)
            self.assertLess(abs(m_bb['color_temperature']), 0.15)

            b_lbl = ct_mod.LABELS['brightness'][0]
            c_lbl = ct_mod.LABELS['complexity'][0]
            cap = f'1girl, brightness={b_lbl}, complexity={c_lbl}, smile'
            cleaned, found = ct_mod.split_tag(cap)
            self.assertEqual(found, {'brightness': b_lbl, 'complexity': c_lbl})
            self.assertEqual(cleaned, '1girl, smile')
            self.assertIn(ct_mod.tag_status(cap), ('partial', 'complete'))
            self.assertEqual(ct_mod.strip_tag(cap), '1girl, smile')

            t_default = ct_mod.ComplexityTagger(name='unit_ws')
            self.assertTrue(
                t_default.workspace.startswith(os.path.abspath(str(ct_mod.APP_DIR))),
                t_default.workspace,
            )

            tagger = ct_mod.ComplexityTagger(name='custom', workspace_dir=str(ws_parent))
            cal = tagger.calibrate(str(ds), workers=1, recursive=False)
            self.assertEqual(cal['images'], 4)
            with open(tagger.json_path, 'r', encoding='utf-8') as f:
                cal_json = json.load(f)
            self.assertTrue(ct_mod._metric_matches(cal_json['metric']))
            b_vals = [
                ct_mod.analyze_image(str(p))[2]['brightness']
                for p in (navy, gray, near_blk_a, near_blk_b)
            ]
            self.assertAlmostEqual(
                cal_json['stats']['brightness']['std'],
                float(np.std(b_vals, ddof=0)),
                places=5,
            )

            lock_file = Path(tagger.workspace) / '.lock'
            with mock.patch.object(ct_mod.psutil, 'pid_exists', return_value=False):
                lock_file.write_text('999999\n', encoding='ascii')
                acquired = tagger._lock()
                try:
                    self.assertTrue(os.path.exists(acquired))
                finally:
                    os.unlink(acquired)

            (ds / 'navy.txt').write_text(
                f'1girl, brightness={b_lbl}, complexity={c_lbl}, blue_hair', encoding='utf-8'
            )
            (sub / 'sub.txt').write_text(
                f'1girl, brightness={b_lbl}, complexity={c_lbl}, tree', encoding='utf-8'
            )
            res = tagger.remove_tags(str(ds), recursive=False)
            self.assertEqual(res['removed'], 1)
            self.assertEqual((ds / 'navy.txt').read_text(encoding='utf-8'), '1girl, blue_hair')
            self.assertIn(f'brightness={b_lbl}', (sub / 'sub.txt').read_text(encoding='utf-8'))


class TestDuplicateFinder(unittest.TestCase):
    def test_iterative_union_find_no_recursion_error(self) -> None:
        nodes = list(range(2501))
        uf = df_mod.UnionFind(nodes)
        for i in range(2500):
            uf.union(i, i + 1)
        roots = {uf.find(i) for i in nodes}
        self.assertEqual(len(roots), 1)

    def test_rgba_white_bg_dhash_distinction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rgba_path = root / 'trans_black_border.png'
            arr = np.zeros((64, 64, 4), dtype=np.uint8)
            arr[:, 32:, :3] = 0
            arr[:, 32:, 3] = 255
            Image.fromarray(arr, mode='RGBA').save(rgba_path)

            all_black = root / 'all_black.png'
            _save_solid_png(all_black, (64, 64), (0, 0, 0))

            _, h_rgba = df_mod.compute_dhash_worker(str(rgba_path))
            _, h_blk = df_mod.compute_dhash_worker(str(all_black))
            self.assertIsNotNone(h_rgba)
            self.assertIsNotNone(h_blk)
            self.assertNotEqual(h_rgba, h_blk)

    def test_continuous_log_ar_md5_mih_exactness_and_range_separation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def _write_pattern(name: str, w: int, h: int) -> Path:
                base_x = np.linspace(0, 255, w, dtype=np.float32)[None, :]
                base_y = np.linspace(0, 255, h, dtype=np.float32)[:, None]
                img_f = 0.6 * base_x + 0.4 * base_y
                rgb = np.clip(np.stack([img_f, img_f * 0.8, 255 - img_f * 0.5], axis=-1), 0, 255).astype(np.uint8)
                p = root / name
                Image.fromarray(rgb, mode='RGB').save(p)
                return p

            _write_pattern('ar_1000x750.png', 1000, 750)
            _write_pattern('ar_1002x749.png', 1002, 749)
            finder = df_mod.DuplicateFinder()
            res_ar = finder.find_duplicates(
                str(root),
                check_md5=False,
                check_dhash=True,
                match_resolution=True,
                similarity_threshold=4,
                max_workers=1,
            )
            grouped_ar = [
                {Path(item.path).name for item in g['items']}
                for g in res_ar.values()
            ]
            self.assertTrue(
                any({'ar_1000x750.png', 'ar_1002x749.png'}.issubset(s) for s in grouped_ar),
                grouped_ar,
            )

        with tempfile.TemporaryDirectory() as tmp2:
            r2 = Path(tmp2)
            rng = np.random.default_rng(77)
            paths: list[Path] = []
            for idx in range(20):
                cluster = idx // 4
                sub_rng = np.random.default_rng(1000 + cluster)
                base_patch = sub_rng.integers(0, 256, size=(16, 16, 3), dtype=np.uint8)
                img = Image.fromarray(base_patch).resize((64, 64), Image.Resampling.BILINEAR)
                arr = np.asarray(img, dtype=np.int16).copy()
                arr = np.clip(arr + rng.integers(-25, 25, size=arr.shape) * (idx % 4), 0, 255).astype(np.uint8)
                p = r2 / f's_{idx:02d}.png'
                Image.fromarray(arr).save(p)
                paths.append(p)

            hashes = {str(p): df_mod.compute_dhash_worker(str(p))[1] for p in paths}
            th = 6
            path_strs = [str(p) for p in paths]
            bf_uf = df_mod.UnionFind(path_strs)
            for i in range(len(path_strs)):
                for j in range(i + 1, len(path_strs)):
                    if (hashes[path_strs[i]] ^ hashes[path_strs[j]]).bit_count() <= th:
                        bf_uf.union(path_strs[i], path_strs[j])
            bf_comps = {}
            for ps in path_strs:
                bf_comps.setdefault(bf_uf.find(ps), set()).add(os.path.normcase(os.path.abspath(ps)))
            expected_sets = sorted(
                sorted(v) for v in bf_comps.values() if len(v) > 1
            )

            finder2 = df_mod.DuplicateFinder()
            mih_res = finder2.find_duplicates(
                str(r2),
                check_md5=False,
                check_dhash=True,
                match_resolution=False,
                similarity_threshold=th,
                max_workers=1,
            )
            actual_sets = sorted(
                sorted(os.path.normcase(os.path.abspath(item.path)) for item in g['items'])
                for g in mih_res.values()
            )
            self.assertEqual(actual_sets, expected_sets)

        with tempfile.TemporaryDirectory() as tmp3:
            r3 = Path(tmp3)
            base_arr = np.tile(np.arange(0, 64, dtype=np.uint8) * 4, (64, 1))
            rgb = np.stack([base_arr, np.flipud(base_arr), base_arr // 2], axis=-1)
            m1 = r3 / 'md5_a.png'
            m2 = r3 / 'md5_b.png'
            Image.fromarray(rgb).save(m1)
            m2.write_bytes(m1.read_bytes())

            rng3 = np.random.default_rng(999)
            pat = rng3.integers(0, 256, size=(8, 8, 3), dtype=np.uint8)
            p_arr = np.asarray(Image.fromarray(pat).resize((64, 64), Image.Resampling.BILINEAR), dtype=np.uint8).copy()
            c1 = r3 / 'near_1.png'
            c2 = r3 / 'near_2.png'
            Image.fromarray(p_arr).save(c1)
            p_arr2 = p_arr.copy()
            p_arr2[0:12, 0:12, :] = 255 - p_arr2[0:12, 0:12, :]
            Image.fromarray(p_arr2).save(c2)
            d12 = (df_mod.compute_dhash_worker(str(c1))[1] ^ df_mod.compute_dhash_worker(str(c2))[1]).bit_count()
            self.assertGreater(d12, 0)

            end_th = max(8, d12 + 1)
            range_res = df_mod.DuplicateFinder().find_duplicates(
                str(r3),
                check_md5=True,
                check_dhash=True,
                match_resolution=False,
                similarity_threshold=end_th,
                range_threshold=(1, end_th),
                max_workers=1,
            )
            self.assertEqual(range_res['mode'], 'range')
            md5_sets = [{Path(item.path).name for item in g['items']} for g in range_res['md5'].values()]
            self.assertEqual(md5_sets, [{'md5_a.png', 'md5_b.png'}])
            self.assertTrue(all(1 <= th <= end_th for th in range_res['dhash']))
            if d12 > 1 and (d12 - 1) in range_res['dhash']:
                below_sets = [{Path(item.path).name for item in g['items']} for g in range_res['dhash'][d12 - 1].values()]
                self.assertFalse(any({'near_1.png', 'near_2.png'}.issubset(s) for s in below_sets))
            at_d12_sets = [{Path(item.path).name for item in g['items']} for g in range_res['dhash'][d12].values()]
            self.assertTrue(any({'near_1.png', 'near_2.png'}.issubset(s) for s in at_d12_sets))

            # Verify md5_edges are NOT injected into dhash range buckets even if dHash differs/unavailable
            orig_dhash = df_mod.compute_dhash_worker

            def _skip_md5_dhash(p: str):
                if os.path.basename(p).startswith('md5_'):
                    return p, None
                return orig_dhash(p)

            with mock.patch.object(df_mod, 'compute_dhash_worker', side_effect=_skip_md5_dhash):
                range_res2 = df_mod.DuplicateFinder().find_duplicates(
                    str(r3),
                    check_md5=True,
                    check_dhash=True,
                    match_resolution=False,
                    similarity_threshold=end_th,
                    range_threshold=(1, end_th),
                    max_workers=1,
                )
            md5_sets2 = [{Path(item.path).name for item in g['items']} for g in range_res2['md5'].values()]
            self.assertEqual(md5_sets2, [{'md5_a.png', 'md5_b.png'}])
            for th_groups in range_res2['dhash'].values():
                for g in th_groups.values():
                    names = {Path(item.path).name for item in g['items']}
                    self.assertNotIn('md5_a.png', names)
                    self.assertNotIn('md5_b.png', names)


if __name__ == '__main__':
    unittest.main()
