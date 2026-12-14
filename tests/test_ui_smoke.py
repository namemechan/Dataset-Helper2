"""Offscreen Qt UI smoke tests for MainWindow, tabs, and ImageViewerDialog."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PIL import Image
from PySide6.QtCore    import QRect
from PySide6.QtGui     import QImage
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QMessageBox, QRadioButton, QStyle, QTreeWidgetItem,
)

import ui.constants as ui_constants
import ui.tabs.complexity_tab as complexity_tab_mod
import ui.tabs.converter_tab as converter_tab_mod
import ui.tabs.xy_plot_tab as xy_plot_tab_mod
import utils.settings as settings_mod
from ui.main_window import MainWindow
from ui.styles import AppProxyStyle, build_qss
from ui.themes import DARK_THEME, LIGHT_THEME
from ui.tabs.complexity_tab import ComplexityTab
from ui.tabs.converter_tab import ConverterTab
from ui.tabs.duplicate_tab import DuplicateTab
from ui.tabs.xy_plot_tab import XYPlotTab
from ui.widgets.folder_selector import FolderSelector
from ui.widgets.image_viewer import ImageViewerDialog


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class TestUISmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _get_qapp()

    def test_main_window_init_and_close(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_cfg = Path(tmp) / 'app_settings.json'
            conv_cfg = Path(tmp) / 'conv_settings.json'
            with mock.patch.object(settings_mod, 'APP_SETTINGS_FILE', app_cfg), \
                 mock.patch.object(settings_mod, 'CONVERTER_CONFIG_FILE', conv_cfg), \
                 mock.patch.object(converter_tab_mod, 'save_converter_settings', lambda s: None):
                win = MainWindow()
                self.assertEqual(win.tabs.count(), 9)
                for i in range(win.tabs.count()):
                    self.assertTrue(hasattr(win.tabs.widget(i), 'stop_workers'))
                win.close()
                win.deleteLater()

    def test_xy_plot_tab_add_folder_and_theme_preserves_custom_labels(self) -> None:
        tab = XYPlotTab()
        try:
            initial_rows = len(tab._folder_rows)
            tab.add_folder_btn.click()
            self.assertEqual(len(tab._folder_rows), initial_rows + 1)

            self.assertGreater(len(tab._label_entries), 0)
            target_edit = next(
                cell for row in tab._label_entries for cell in row if cell is not None
            )
            target_edit.setText('MY_CUSTOM_LABEL')

            orig_theme = ui_constants.get_theme_name()
            try:
                ui_constants.set_theme('dark')
                ui_constants.set_theme('light')
                self.assertEqual(target_edit.text(), 'MY_CUSTOM_LABEL')
            finally:
                ui_constants.set_theme(orig_theme)
        finally:
            tab.stop_workers()
            tab.deleteLater()

    def test_converter_tab_single_ext_uncheck_and_jpg_mapping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conv_cfg = Path(tmp) / 'conv_settings.json'
            with mock.patch.object(settings_mod, 'CONVERTER_CONFIG_FILE', conv_cfg):
                tab = ConverterTab()
                try:
                    # Select all extensions first via all_ext_chk
                    tab.all_ext_chk.setChecked(True)
                    tab._ext_chks['PNG'].setChecked(False)
                    self.assertFalse(tab.all_ext_chk.isChecked())
                    for ext_name, chk in tab._ext_chks.items():
                        if ext_name != 'PNG':
                            self.assertTrue(chk.isChecked(), ext_name)

                    # JPG checked in supported_formats maps both jpg and jpeg
                    tab._ext_chks['JPG'].setChecked(True)
                    built = tab._build_settings()
                    fmts = built['input_settings']['supported_formats']
                    self.assertIn('jpg', fmts)
                    self.assertIn('jpeg', fmts)

                    # Selecting JPG radio button outputs 'jpg' target_format cleanly
                    if 'jpg' in tab._fmt_rbs:
                        tab._fmt_rbs['jpg'].setChecked(True)
                        self.assertEqual(tab._build_settings()['output_settings']['target_format'], 'jpg')

                    # webp_white_bg_chk: disabled for non-WEBP, enabled for WEBP, state persisted
                    tab._fmt_rbs['png'].setChecked(True)
                    self.assertFalse(tab.webp_white_bg_chk.isEnabled())
                    self.assertFalse(tab.webp_white_bg_chk.isChecked())

                    tab._fmt_rbs['webp'].setChecked(True)
                    self.assertTrue(tab.webp_white_bg_chk.isEnabled())
                    tab.webp_white_bg_chk.setChecked(True)
                    self.assertTrue(tab._build_settings()['conversion_settings']['webp_white_bg'])

                    # Switching format disables the checkbox without losing its checked state
                    tab._fmt_rbs['png'].setChecked(True)
                    self.assertFalse(tab.webp_white_bg_chk.isEnabled())
                    self.assertTrue(tab.webp_white_bg_chk.isChecked())

                    tab._fmt_rbs['webp'].setChecked(True)
                    self.assertTrue(tab.webp_white_bg_chk.isEnabled())
                    self.assertTrue(tab.webp_white_bg_chk.isChecked())
                    settings_mod.save_converter_settings(tab._build_settings())
                finally:
                    tab.stop_workers()
                    tab.deleteLater()

                tab2 = ConverterTab()
                try:
                    self.assertEqual(tab2._selected_format(), 'webp')
                    self.assertTrue(tab2.webp_white_bg_chk.isEnabled())
                    self.assertTrue(tab2.webp_white_bg_chk.isChecked())
                finally:
                    tab2.stop_workers()
                    tab2.deleteLater()

    def test_complexity_tab_remove_honors_non_recursive_checkbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tab = ComplexityTab()
            try:
                tab.set_folder(tmp)
                tab.recursive_chk.setChecked(False)
                with mock.patch.object(
                    QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes
                ), mock.patch.object(
                    complexity_tab_mod._AttributeWorker, 'start', return_value=None
                ):
                    tab._remove()
                self.assertIsNotNone(tab._worker)
                self.assertFalse(tab._worker.recursive)
            finally:
                tab.deleteLater()

    def test_image_viewer_zoom_and_listener_unregister_on_done(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / 'view.png'
            Image.new('RGB', (200, 150), (30, 60, 90)).save(img_path)

            before_count = len(ui_constants._theme_listeners)
            dlg = ImageViewerDialog.from_path(img_path)
            after_open = len(ui_constants._theme_listeners)
            self.assertEqual(after_open, before_count + 1)

            dlg._zoom_by(1.5)
            dlg.done(0)
            after_close = len(ui_constants._theme_listeners)
            self.assertEqual(after_close, before_count)
            dlg.deleteLater()

    def test_duplicate_tab_header_selection_clears_state_and_disables_buttons(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / 'dup.png'
            Image.new('RGB', (64, 64), (200, 100, 50)).save(img_path)

            tab = DuplicateTab()
            try:
                header = QTreeWidgetItem(['그룹 1', '', '', ''])
                child = QTreeWidgetItem(['dup.png', '64x64', '1 KB', str(img_path)])
                header.addChild(child)
                tab.tree.addTopLevelItem(header)
                header.setExpanded(True)

                # Selecting valid child selects path & enables action buttons
                tab.tree.setCurrentItem(child)
                tab._on_tree_select()
                self.assertEqual(tab._selected_path, str(img_path))
                self.assertTrue(tab.del_btn.isEnabled())
                self.assertTrue(tab.move_btn.isEnabled())
                self.assertTrue(tab.open_btn.isEnabled())

                # Selecting group header clears _selected_path & disables action buttons
                tab.tree.setCurrentItem(header)
                tab._on_tree_select()
                self.assertEqual(tab._selected_path, '')
                self.assertFalse(tab.del_btn.isEnabled())
                self.assertFalse(tab.move_btn.isEnabled())
                self.assertFalse(tab.open_btn.isEnabled())
            finally:
                tab.stop_workers()
                tab.deleteLater()

    def test_wcag_aa_contrast_and_qss_proxy_style(self) -> None:
        def lum(hx: str) -> float:
            hx = hx.lstrip('#')
            rgb = [int(hx[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
            lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
            return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

        def contrast(c1: str, c2: str) -> float:
            l1, l2 = lum(c1), lum(c2)
            return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)

        for key in ('bg_dark', 'bg_panel', 'bg_input'):
            self.assertGreaterEqual(contrast(LIGHT_THEME['text_secondary'], LIGHT_THEME[key]), 4.5, key)
            self.assertGreaterEqual(contrast(DARK_THEME['text_secondary'], DARK_THEME[key]), 4.5, key)

        self.assertGreaterEqual(contrast('#ffffff', LIGHT_THEME['accent']), 4.5)
        self.assertGreaterEqual(contrast(LIGHT_THEME['accent'], LIGHT_THEME['bg_panel']), 4.5)
        self.assertGreaterEqual(contrast(LIGHT_THEME['success'], LIGHT_THEME['bg_panel']), 4.5)
        self.assertGreaterEqual(contrast(LIGHT_THEME['warning'], LIGHT_THEME['bg_panel']), 4.5)
        self.assertGreaterEqual(contrast('#ffffff', DARK_THEME['accent']), 4.5)
        self.assertGreaterEqual(contrast(DARK_THEME['accent_hover'], DARK_THEME['bg_panel']), 4.5)

        qss_dark = build_qss(DARK_THEME)
        for rule in (
            'QPushButton[accent="true"]:disabled',
            'QPushButton[danger="true"]:disabled',
            'QComboBox:focus',
            'QSplitter::handle:hover',
            'QStatusBar',
        ):
            self.assertIn(rule, qss_dark)

        rendered_elements = []

        class _SpyStyle(AppProxyStyle):
            def drawPrimitive(self, element, option, painter, widget=None):
                rendered_elements.append(element)
                return super().drawPrimitive(element, option, painter, widget)

        self.app.setStyle(_SpyStyle())
        self.app.setProperty('_has_app_proxy_style', True)
        self.app.setStyleSheet(qss_dark)

        cb = QCheckBox('opt')
        cb.setChecked(True)
        cb.resize(80, 24)
        img_cb = QImage(80, 24, QImage.Format.Format_ARGB32)
        img_cb.fill(0)
        cb.render(img_cb)

        rb = QRadioButton('rad')
        rb.setChecked(True)
        rb.resize(80, 24)
        img_rb = QImage(80, 24, QImage.Format.Format_ARGB32)
        img_rb.fill(0)
        rb.render(img_rb)

        self.assertIn(QStyle.PrimitiveElement.PE_IndicatorCheckBox, rendered_elements)
        self.assertIn(QStyle.PrimitiveElement.PE_IndicatorRadioButton, rendered_elements)

    def test_responsive_layout_state_persistence_and_conservative_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_cfg = Path(tmp) / 'app_settings.json'
            conv_cfg = Path(tmp) / 'conv_settings.json'
            with mock.patch.object(settings_mod, 'APP_SETTINGS_FILE', app_cfg), \
                 mock.patch.object(settings_mod, 'CONVERTER_CONFIG_FILE', conv_cfg), \
                 mock.patch.object(converter_tab_mod, 'save_converter_settings', lambda s: None):
                self.app.setStyle(AppProxyStyle())
                self.app.setStyleSheet(build_qss(LIGHT_THEME))
                win = MainWindow()
                try:
                    win.resize(960, 680)
                    win.show()
                    self.app.processEvents()

                    self.assertLessEqual(win.tabs.tabBar().sizeHint().width(), 960)
                    for i in range(win.tabs.count()):
                        msh = win.tabs.widget(i).minimumSizeHint()
                        self.assertLessEqual(msh.width(), 960, win.tabs.tabText(i))
                        self.assertLessEqual(msh.height(), 680, win.tabs.tabText(i))

                    # StatusBar and FolderSelector open button
                    self.assertIsNotNone(win.statusBar())
                    self.assertIn('현재 탭:', win._status_left_lbl.text())
                    self.assertIsNotNone(win.folder_selector.open_btn)
                    self.assertFalse(win.folder_selector.open_btn.isEnabled())
                    win.folder_selector.set_path(tmp)
                    self.assertTrue(win.folder_selector.open_btn.isEnabled())

                    # Persist window size & active tab across close -> reopen
                    win.resize(1040, 720)
                    win.tabs.setCurrentIndex(4)
                    win.close()

                    saved = json.loads(app_cfg.read_text(encoding='utf-8'))
                    self.assertEqual(saved['window_width'], 1040)
                    self.assertEqual(saved['window_height'], 720)
                    self.assertEqual(saved['active_tab_index'], 4)

                    fake_screen = mock.MagicMock()
                    fake_screen.availableGeometry.return_value = QRect(0, 0, 1920, 1080)
                    with mock.patch.object(QApplication, 'primaryScreen', return_value=fake_screen), \
                         mock.patch.object(MainWindow, 'screen', return_value=fake_screen):
                        win2 = MainWindow()
                    try:
                        self.assertEqual(win2.tabs.currentIndex(), 4)
                        self.assertEqual(win2.size().width(), 1040)
                        self.assertEqual(win2.size().height(), 720)
                    finally:
                        win2.close()
                        win2.deleteLater()
                finally:
                    win.deleteLater()

        # Standalone FolderSelector open_btn disabled by default
        plain_fs = FolderSelector()
        try:
            self.assertIsNone(plain_fs.open_btn)
        finally:
            plain_fs.deleteLater()

        # Conservative UX boundary: zero Drag&Drop and zero QShortcut regressions in ui/
        ui_root = Path(__file__).resolve().parent.parent / 'ui'
        for py in ui_root.rglob('*.py'):
            txt = py.read_text(encoding='utf-8')
            self.assertNotIn('setAcceptDrops', txt, str(py))
            self.assertNotIn('QShortcut', txt, str(py))

    def test_status_bar_reflects_active_tab_path_and_recursive_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app_cfg = root / 'app_settings.json'
            conv_cfg = root / 'conv_settings.json'
            main_dir = root / 'main_ds'
            indep_dir = root / 'indep_ds'
            conv_dir = root / 'conv_src'
            xy_parent = root / 'xy_parent'
            xy_a = root / 'xy_a'
            xy_b = root / 'xy_b'
            for d in (main_dir, indep_dir, conv_dir, xy_parent, xy_a, xy_b):
                d.mkdir()

            with mock.patch.object(settings_mod, 'APP_SETTINGS_FILE', app_cfg), \
                 mock.patch.object(settings_mod, 'CONVERTER_CONFIG_FILE', conv_cfg), \
                 mock.patch.object(converter_tab_mod, 'save_converter_settings', lambda s: None):
                win = MainWindow()
                try:
                    win.folder_selector.set_path(str(main_dir))

                    # RenameTab: 작업 폴더, 하위폴더 미포함
                    win.tabs.setCurrentWidget(win.rename_tab)
                    self.assertIn(f'작업 폴더: {main_dir}', win._status_left_lbl.text())
                    self.assertNotIn('(하위폴더포함)', win._status_left_lbl.text())

                    # SingleFileTab: recursive_chk 실시간 반영
                    win.tabs.setCurrentWidget(win.single_tab)
                    win.single_tab.recursive_chk.setChecked(True)
                    self.assertIn(f'작업 폴더: {main_dir} (하위폴더포함)', win._status_left_lbl.text())
                    win.single_tab.recursive_chk.setChecked(False)
                    self.assertNotIn('(하위폴더포함)', win._status_left_lbl.text())

                    # TagTab: subdirs_chk 실시간 반영
                    win.tabs.setCurrentWidget(win.tag_tab)
                    win.tag_tab.subdirs_chk.setChecked(True)
                    self.assertIn(f'작업 폴더: {main_dir} (하위폴더포함)', win._status_left_lbl.text())

                    # ConverterTab: 입력 폴더 + 항상 하위폴더포함
                    win.tabs.setCurrentWidget(win.converter_tab)
                    win.converter_tab.src_selector.set_path(str(conv_dir))
                    self.assertIn(f'입력 폴더: {conv_dir} (하위폴더포함)', win._status_left_lbl.text())

                    # DuplicateTab: 독립 경로 전환 (항상 하위폴더포함)
                    win.tabs.setCurrentWidget(win.duplicate_tab)
                    self.assertIn(f'작업 폴더: {main_dir} (하위폴더포함)', win._status_left_lbl.text())
                    win.duplicate_tab.indep_chk.setChecked(True)
                    win.duplicate_tab.indep_sel.set_path(str(indep_dir))
                    self.assertIn(f'독립 경로: {indep_dir} (하위폴더포함)', win._status_left_lbl.text())

                    # Analyzer / SearchFilter / Complexity tabs: 독립 경로 + recursive_chk 조합
                    for tab in (win.analyzer_tab, win.sf_tab, win.complexity_tab):
                        win.tabs.setCurrentWidget(tab)
                        tab.indep_chk.setChecked(True)
                        tab.indep_sel.set_path(str(indep_dir))
                        tab.recursive_chk.setChecked(True)
                        self.assertIn(f'독립 경로: {indep_dir} (하위폴더포함)', win._status_left_lbl.text())
                        tab.recursive_chk.setChecked(False)
                        self.assertIn(f'독립 경로: {indep_dir}', win._status_left_lbl.text())
                        self.assertNotIn('(하위폴더포함)', win._status_left_lbl.text())

                    # XYPlotTab: 상위 폴더 / 셀프 선택 모드 실시간 반영
                    win.tabs.setCurrentWidget(win.xy_tab)
                    win.xy_tab.auto_rb.setChecked(True)
                    win.xy_tab.parent_edit.setText(str(xy_parent))
                    self.assertIn(f'상위 폴더: {xy_parent}', win._status_left_lbl.text())

                    while len(win.xy_tab._folder_rows) > 0:
                        win.xy_tab._remove_last_folder()
                    win.xy_tab._add_folder_row(str(xy_a), 'A')
                    win.xy_tab._add_folder_row(str(xy_b), 'B')
                    win.xy_tab.manual_rb.setChecked(True)
                    self.assertIn(f'셀프 선택: {xy_a} 외 1개 폴더', win._status_left_lbl.text())
                finally:
                    win.close()
                    win.deleteLater()


if __name__ == '__main__':
    unittest.main()
