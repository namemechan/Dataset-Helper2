"""Unit tests for utils/common.py, utils/settings.py, and utils/logger.py."""

from __future__ import annotations

import importlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import utils.common as common
import utils.settings as settings

logger_mod = importlib.import_module('utils.logger')


def _double_value(x: int) -> int:
    return x * 2


class TestCommonUtils(unittest.TestCase):
    def test_image_extensions_contains_expected_formats(self) -> None:
        self.assertEqual(
            common.IMAGE_EXTENSIONS,
            {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.tif', '.tiff'},
        )

    def test_get_paired_files_case_insensitive_and_recursive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'a.PNG').write_bytes(b'png')
            (root / 'a.TXT').write_text('tag1', encoding='utf-8')
            (root / 'b.bmp').write_bytes(b'bmp')
            (root / 'b.txt').write_text('tag2', encoding='utf-8')
            (root / 'orphan.tiff').write_bytes(b'tif')
            sub = root / 'sub'
            sub.mkdir()
            (sub / 'c.TIFF').write_bytes(b'tiff')
            (sub / 'c.txt').write_text('tag3', encoding='utf-8')

            top_pairs = common.get_paired_files(str(root), recursive=False)
            self.assertEqual(
                sorted(p[0].name.lower() for p in top_pairs),
                ['a.png', 'b.bmp'],
            )

            all_pairs = common.get_paired_files(str(root), recursive=True)
            self.assertEqual(
                sorted(p[0].name.lower() for p in all_pairs),
                ['a.png', 'b.bmp', 'c.tiff'],
            )

    def test_process_with_multicore_empty_and_single(self) -> None:
        self.assertEqual(common.process_with_multicore(_double_value, [], 4), [])
        self.assertEqual(common.process_with_multicore(_double_value, [21], 4), [42])

    def test_format_file_size_guards(self) -> None:
        self.assertEqual(common.format_file_size(0), '0 B')
        self.assertEqual(common.format_file_size(-2048), '-2.0 KB')
        huge = common.format_file_size(1024 ** 9)
        self.assertTrue(huge.endswith('YB'))

    def test_estimate_remaining_time_guards(self) -> None:
        self.assertEqual(common.estimate_remaining_time(100.0, 0, 100.0), '계산 중...')
        self.assertEqual(common.estimate_remaining_time(100.0, 10, 0.0), '계산 중...')
        with mock.patch.object(common.time, 'monotonic', return_value=110.0):
            msg = common.estimate_remaining_time(100.0, 50.0, 100.0)
        self.assertIsInstance(msg, str)
        self.assertNotEqual(msg, '')

    def test_rate_limiter_monotonic(self) -> None:
        t = [100.0]

        def fake_monotonic() -> float:
            return t[0]

        with mock.patch.object(common.time, 'monotonic', side_effect=fake_monotonic):
            rl = common.RateLimiter(10.0)
            self.assertTrue(rl.is_allowed())
            t[0] += 0.02
            self.assertFalse(rl.is_allowed())
            t[0] += 0.10
            self.assertTrue(rl.is_allowed())


class TestSettingsUtils(unittest.TestCase):
    def test_corrupt_and_non_dict_json_fallback_and_deep_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_path = Path(tmp) / 'app_settings.json'
            conv_path = Path(tmp) / 'conv_settings.json'

            with mock.patch.object(settings, 'APP_SETTINGS_FILE', app_path), \
                 mock.patch.object(settings, 'CONVERTER_CONFIG_FILE', conv_path):
                # Corrupt JSON and non-dict JSON fallback
                app_path.write_text('{bad json', encoding='utf-8')
                conv_path.write_text('[]', encoding='utf-8')

                app_cfg = settings.load_app_settings()
                conv_cfg = settings.load_converter_settings()
                self.assertIsInstance(app_cfg, dict)
                self.assertIsInstance(conv_cfg, dict)
                self.assertIn('input_settings', conv_cfg)
                self.assertGreaterEqual(
                    len(conv_cfg['input_settings']['supported_formats']), 6
                )

                # Non-dict app JSON -> defaults
                app_path.write_text('[1, 2, 3]', encoding='utf-8')
                self.assertIsInstance(settings.load_app_settings(), dict)

                # Partial nested dict -> preserved + deep-merged with defaults
                partial = {
                    'conversion_settings': {'quality_value': 70},
                    'custom_flag': True,
                }
                conv_path.write_text(json.dumps(partial), encoding='utf-8')
                merged = settings.load_converter_settings()
                self.assertEqual(merged['conversion_settings']['quality_value'], 70)
                self.assertTrue(merged['conversion_settings']['optimize'])
                self.assertTrue(merged['custom_flag'])

                # Atomic roundtrip
                app_cfg['theme'] = 'Dark'
                settings.save_app_settings(app_cfg)
                reloaded = settings.load_app_settings()
                self.assertEqual(reloaded['theme'], 'Dark')


class TestLoggerUtils(unittest.TestCase):
    def test_double_setup_handler_count_and_thread_safe_stats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_logger = logger_mod.AppLogger(name=f'TestDatasetHelper_{id(self)}')
            try:
                log_dir = Path(tmp) / 'logs'
                app_logger.setup(log_level='INFO', log_dir=log_dir)
                app_logger.setup(log_level='DEBUG', log_dir=log_dir)

                self.assertFalse(app_logger._logger.propagate)
                # Console + single file handler (no duplicate handler accumulation)
                self.assertEqual(len(app_logger._logger.handlers), 2)

                def _worker(idx: int) -> None:
                    app_logger.info(f'msg {idx}')
                    app_logger.warning(f'warn {idx}')
                    app_logger.log_error('IO', f'err {idx}', file_path=f'file_{idx}')

                threads = [threading.Thread(target=_worker, args=(i,)) for i in range(4)]
                for th in threads:
                    th.start()
                for th in threads:
                    th.join()

                stats = app_logger.get_statistics()
                self.assertEqual(stats['failed_files'], 4)
                stats['failed_files'] = 999
                self.assertEqual(app_logger.get_statistics()['failed_files'], 4)
            finally:
                inner = app_logger._logger
                for h in list(inner.handlers):
                    inner.removeHandler(h)
                    try:
                        h.close()
                    except Exception:
                        pass
                app_logger._file_handler = None
                app_logger._gui_handler = None


if __name__ == '__main__':
    unittest.main()
