"""
ui/main_window.py

메인 윈도우 — 탭 컨테이너, 공용 폴더 선택, 코어 수 설정, 테마 토글, 설정 저장/로드.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore    import Qt, Slot
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTabWidget, QLabel, QSpinBox, QPushButton, QSizePolicy,
    QApplication,
)

from ui.constants import (
    WIN_MIN_WIDTH, WIN_MIN_HEIGHT,
    WIN_DEFAULT_WIDTH, WIN_DEFAULT_HEIGHT,
    PADDING_SMALL, SPACING_SMALL,
    set_theme, get_theme_name, INITIAL_THEME_NAME,
)
from ui.themes import get_theme
from ui.styles  import AppProxyStyle, build_qss
from ui.widgets.folder_selector import FolderSelector
from ui.tabs.rename_tab         import RenameTab
from ui.tabs.single_file_tab    import SingleFileTab
from ui.tabs.tag_tab            import TagTab
from ui.tabs.converter_tab      import ConverterTab
from ui.tabs.duplicate_tab      import DuplicateTab
from ui.tabs.analyzer_tab       import AnalyzerTab
from ui.tabs.search_filter_tab  import SearchFilterTab
from ui.tabs.xy_plot_tab        import XYPlotTab
from ui.tabs.complexity_tab     import ComplexityTab

from utils.settings import load_app_settings, save_app_settings
from utils.logger   import logger


class MainWindow(QMainWindow):
    """데이터셋 헬퍼 메인 윈도우."""

    def __init__(self) -> None:
        super().__init__()
        self._folder: str = ''
        self._build_ui()
        self._connect_signals()
        self._load_settings()
        # 저장된 설정이 없는 첫 실행에도 상단 기본 코어 수를 모든 탭에 전달한다.
        # QSpinBox의 초기 setValue()는 시그널 연결 전이므로, 이 호출이 없으면
        # 일부 탭이 내부 기본값(1코어)으로 남을 수 있다.
        self._broadcast_cores(self.core_spin.value())

    def _build_ui(self) -> None:
        self.setWindowTitle('dataset-helper')
        self.setMinimumSize(WIN_MIN_WIDTH, WIN_MIN_HEIGHT)
        self.resize(WIN_DEFAULT_WIDTH, WIN_DEFAULT_HEIGHT)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(PADDING_SMALL, PADDING_SMALL,
                                PADDING_SMALL, PADDING_SMALL)
        root.setSpacing(SPACING_SMALL)

        # 상단 툴바
        toolbar = QHBoxLayout()
        toolbar.setSpacing(SPACING_SMALL)

        folder_lbl = QLabel('작업 폴더:')
        folder_lbl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self.folder_selector = FolderSelector('폴더를 선택하세요', show_open_btn=True)

        # '사용 코어' 영역은 창 너비에 관계없이 항상 보여야 하므로
        # 별도 위젯으로 감싸 Fixed 정책을 줘서 폴더 입력창에 밀려 잘리지 않게 한다.
        core_widget = QWidget()
        core_widget.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        core_layout = QHBoxLayout(core_widget)
        core_layout.setContentsMargins(0, 0, 0, 0)
        core_layout.setSpacing(SPACING_SMALL)

        core_lbl = QLabel('사용 코어:')
        self.core_spin = QSpinBox()
        available_cores = os.cpu_count() or 1
        self.core_spin.setRange(1, available_cores)
        # 첫 실행 기본값은 4코어로 두되, 4코어 미만 환경에서는 가능한 최대값을 사용한다.
        # 이후 사용자가 바꾼 값은 app_settings.json에서 다시 불러온다.
        self.core_spin.setValue(min(4, available_cores))
        self.core_spin.setFixedWidth(55)

        core_layout.addWidget(core_lbl)
        core_layout.addWidget(self.core_spin)

        # 테마 토글 버튼 (클릭 한 번에 라이트<->다크 전환)
        theme_widget = QWidget()
        theme_widget.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        theme_layout = QHBoxLayout(theme_widget)
        theme_layout.setContentsMargins(0, 0, 0, 0)

        self.theme_btn = QPushButton()
        self.theme_btn.setFixedWidth(72)
        self.theme_btn.setToolTip('라이트 / 다크 테마 전환')
        theme_layout.addWidget(self.theme_btn)

        toolbar.addWidget(folder_lbl)
        toolbar.addWidget(self.folder_selector, stretch=1)
        toolbar.addWidget(core_widget)
        toolbar.addWidget(theme_widget)
        root.addLayout(toolbar)

        # 탭 위젯
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)

        self.rename_tab    = RenameTab()
        self.single_tab    = SingleFileTab()
        self.tag_tab       = TagTab()
        self.converter_tab = ConverterTab()
        self.duplicate_tab = DuplicateTab()
        self.analyzer_tab  = AnalyzerTab()
        self.sf_tab        = SearchFilterTab()
        self.xy_tab        = XYPlotTab()
        self.complexity_tab = ComplexityTab()

        self.tabs.addTab(self.rename_tab,    '이름 변경')
        self.tabs.addTab(self.single_tab,    '단일 파일 찾기')
        self.tabs.addTab(self.tag_tab,       '태그 처리')
        self.tabs.addTab(self.converter_tab, '이미지 변환')
        self.tabs.addTab(self.duplicate_tab, '중복/유사 이미지')
        self.tabs.addTab(self.analyzer_tab,  '데이터셋 분석')
        self.tabs.addTab(self.sf_tab,        '검색 및 분류')
        self.tabs.addTab(self.xy_tab,        'XY표 만들기')
        self.tabs.addTab(self.complexity_tab, '복잡도 태깅')

        root.addWidget(self.tabs, stretch=1)

        # 하단 상태바 (비차단 작업/환경 요약)
        sb = self.statusBar()
        sb.setSizeGripEnabled(True)
        self._status_left_lbl = QLabel()
        self._status_left_lbl.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self._status_right_lbl = QLabel()
        self._status_right_lbl.setProperty('secondary', True)
        sb.addWidget(self._status_left_lbl, 1)
        sb.addPermanentWidget(self._status_right_lbl)

        self._refresh_theme_btn_label()
        self._refresh_status_bar()

    def _connect_signals(self) -> None:
        self.folder_selector.path_changed.connect(self._on_folder_changed)
        self.core_spin.valueChanged.connect(self._on_core_changed)
        self.theme_btn.clicked.connect(self._on_toggle_theme)
        self.tabs.currentChanged.connect(lambda _idx: self._refresh_status_bar())

        # 각 탭의 독립 경로 / 입력 폴더 / 하위 폴더 옵션 변경 시 상태바 즉시 갱신
        self.single_tab.recursive_chk.toggled.connect(lambda _c: self._refresh_status_bar())
        self.tag_tab.subdirs_chk.toggled.connect(lambda _c: self._refresh_status_bar())
        self.converter_tab.src_selector.path_changed.connect(lambda _p: self._refresh_status_bar())

        self.duplicate_tab.indep_chk.toggled.connect(lambda _c: self._refresh_status_bar())
        self.duplicate_tab.indep_sel.path_changed.connect(lambda _p: self._refresh_status_bar())

        for tab in (self.analyzer_tab, self.sf_tab, self.complexity_tab):
            tab.indep_chk.toggled.connect(lambda _c: self._refresh_status_bar())
            tab.indep_sel.path_changed.connect(lambda _p: self._refresh_status_bar())
            tab.recursive_chk.toggled.connect(lambda _c: self._refresh_status_bar())

        self.xy_tab.path_state_changed.connect(self._refresh_status_bar)

    def _broadcast_folder(self, folder: str) -> None:
        for tab in (self.rename_tab, self.single_tab, self.tag_tab,
                    self.duplicate_tab, self.analyzer_tab, self.sf_tab,
                    self.complexity_tab):
            tab.set_folder(folder)

    def _broadcast_cores(self, n: int) -> None:
        for tab in (self.tag_tab, self.converter_tab,
                    self.duplicate_tab, self.analyzer_tab,
                    self.sf_tab, self.xy_tab, self.complexity_tab):
            tab.set_num_cores(n)

    @Slot(str)
    def _on_folder_changed(self, folder: str) -> None:
        if folder and Path(folder).is_dir():
            self._folder = folder
            self._broadcast_folder(folder)
        self._refresh_status_bar()

    @Slot(int)
    def _on_core_changed(self, n: int) -> None:
        self._broadcast_cores(n)
        self._refresh_status_bar()

    def _current_tab_path_info(self, tab: QWidget | None) -> tuple[str, str, bool]:
        """현재 활성 탭의 (경로 구분 라벨, 실제 적용 경로, 하위폴더 포함 여부)를 반환한다."""
        if tab is self.single_tab:
            return ('작업 폴더', self._folder, self.single_tab.recursive_chk.isChecked())
        if tab is self.tag_tab:
            return ('작업 폴더', self._folder, self.tag_tab.subdirs_chk.isChecked())
        if tab is self.converter_tab:
            return ('입력 폴더', self.converter_tab.src_selector.path(), True)
        if tab is self.duplicate_tab:
            if self.duplicate_tab.indep_chk.isChecked():
                return ('독립 경로', self.duplicate_tab.indep_sel.path(), True)
            return ('작업 폴더', self._folder, True)
        if tab in (self.analyzer_tab, self.sf_tab, self.complexity_tab):
            rec = tab.recursive_chk.isChecked()
            if tab.indep_chk.isChecked():
                return ('독립 경로', tab.indep_sel.path(), rec)
            return ('작업 폴더', self._folder, rec)
        if tab is self.xy_tab:
            if self.xy_tab.manual_rb.isChecked():
                paths = [r.path() for r in self.xy_tab._folder_rows if r.path()]
                if not paths:
                    disp = ''
                elif len(paths) == 1:
                    disp = paths[0]
                else:
                    disp = f'{paths[0]} 외 {len(paths) - 1}개 폴더'
                return ('셀프 선택', disp, False)
            return ('상위 폴더', self.xy_tab.parent_edit.text().strip(), False)
        return ('작업 폴더', self._folder, False)

    def _refresh_status_bar(self) -> None:
        tab_idx = self.tabs.currentIndex()
        tab_name = self.tabs.tabText(tab_idx) if tab_idx >= 0 else ''
        label, path_val, include_subdirs = self._current_tab_path_info(self.tabs.currentWidget())
        path_display = path_val if path_val else '선택 안 됨'
        rec_suffix = ' (하위폴더포함)' if include_subdirs else ''
        left_text = f'현재 탭: {tab_name}  |  {label}: {path_display}{rec_suffix}'
        self._status_left_lbl.setText(left_text)
        self._status_left_lbl.setToolTip(left_text)
        theme_label = '다크' if get_theme_name() == 'dark' else '라이트'
        self._status_right_lbl.setText(f'코어 {self.core_spin.value()}개  |  테마: {theme_label}')

    # ------------------------------------------------------------------
    # 테마 전환
    # ------------------------------------------------------------------

    def _refresh_theme_btn_label(self) -> None:
        """현재 테마와 반대되는, '눌렀을 때 바뀔 테마'를 버튼 라벨로 보여준다."""
        if get_theme_name() == 'dark':
            self.theme_btn.setText('☀ 라이트')
        else:
            self.theme_btn.setText('🌙 다크')

    @Slot()
    def _on_toggle_theme(self) -> None:
        new_name = 'light' if get_theme_name() == 'dark' else 'dark'
        self._apply_theme(new_name)

    def _apply_theme(self, name: str) -> None:
        """테마를 전환하고 즉시 전체 앱에 QSS를 재적용한다."""
        theme = set_theme(name)
        app = QApplication.instance()
        if app is not None:
            if not app.property('_has_app_proxy_style'):
                app.setStyle(AppProxyStyle())
                app.setProperty('_has_app_proxy_style', True)
            app.setStyleSheet(build_qss(theme))
        self._refresh_theme_btn_label()
        self._refresh_status_bar()

    # ------------------------------------------------------------------
    # 설정 저장 / 로드
    # ------------------------------------------------------------------

    def _collect_settings(self) -> dict:
        geom = self.normalGeometry() if self.isMaximized() else self.geometry()
        w = geom.width() if geom.isValid() and geom.width() >= WIN_MIN_WIDTH else self.width()
        h = geom.height() if geom.isValid() and geom.height() >= WIN_MIN_HEIGHT else self.height()
        s: dict = {
            'folder_path':      self._folder,
            'core_count':       self.core_spin.value(),
            'theme':            get_theme_name(),
            'window_width':     max(WIN_MIN_WIDTH, int(w)),
            'window_height':    max(WIN_MIN_HEIGHT, int(h)),
            'window_maximized': self.isMaximized(),
            'active_tab_index': self.tabs.currentIndex(),
        }
        for tab in (self.rename_tab, self.single_tab, self.tag_tab,
                    self.converter_tab, self.duplicate_tab, self.analyzer_tab,
                    self.sf_tab, self.xy_tab, self.complexity_tab):
            s.update(tab.get_settings())
        return s

    def _apply_settings(self, s: dict) -> None:
        folder = s.get('folder_path', '')
        if folder and Path(folder).is_dir():
            self.folder_selector.set_path(folder)
            self._folder = folder
            self._broadcast_folder(folder)

        max_cores = os.cpu_count() or 1
        raw_cores = int(s.get('core_count', max_cores))
        cores = max(1, min(raw_cores, max_cores))
        self.core_spin.setValue(cores)
        self._broadcast_cores(cores)

        # 설정 파일에 theme 키가 없는 경우(구버전 설정 등)에는
        # "처음 실행했을 때 보여줄 테마"와 동일하게 라이트를 기본값으로 한다.
        theme_name = s.get('theme', INITIAL_THEME_NAME)
        self._apply_theme(theme_name)

        for tab in (self.rename_tab, self.single_tab, self.tag_tab,
                    self.converter_tab, self.duplicate_tab, self.analyzer_tab,
                    self.sf_tab, self.xy_tab, self.complexity_tab):
            tab.load_settings(s)

        # 창 크기·최대화 상태·마지막 탭 복원
        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        raw_w = s.get('window_width')
        raw_h = s.get('window_height')
        if raw_w is not None and raw_h is not None:
            try:
                w = max(WIN_MIN_WIDTH, int(raw_w))
                h = max(WIN_MIN_HEIGHT, int(raw_h))
                if avail is not None:
                    w = min(w, max(WIN_MIN_WIDTH, avail.width()))
                    h = min(h, max(WIN_MIN_HEIGHT, avail.height()))
                self.resize(w, h)
            except (TypeError, ValueError):
                pass
        if s.get('window_maximized'):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

        tab_idx = s.get('active_tab_index')
        if tab_idx is not None:
            try:
                idx = int(tab_idx)
                if 0 <= idx < self.tabs.count():
                    self.tabs.setCurrentIndex(idx)
            except (TypeError, ValueError):
                pass
        self._refresh_status_bar()

    def _load_settings(self) -> None:
        try:
            s = load_app_settings()
            if s:
                self._apply_settings(s)
        except Exception as e:
            logger.warning(f'설정 로드 실패: {e}', module='main_window')

    def _save_settings(self) -> None:
        try:
            save_app_settings(self._collect_settings())
        except Exception as e:
            logger.warning(f'설정 저장 실패: {e}', module='main_window')

    def closeEvent(self, event) -> None:
        for tab in (self.rename_tab, self.single_tab, self.tag_tab,
                    self.converter_tab, self.duplicate_tab, self.analyzer_tab,
                    self.sf_tab, self.xy_tab, self.complexity_tab):
            try:
                tab.stop_workers()
            except Exception as e:
                logger.warning(f'워커 종료 중 오류: {e}', module='main_window')
        try:
            self.converter_tab.save_settings_on_close()
        except Exception as e:
            logger.warning(f'변환기 설정 저장 실패: {e}', module='main_window')
        self._save_settings()
        logger.remove_gui_handler()
        super().closeEvent(event)
