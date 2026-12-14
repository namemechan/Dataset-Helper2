"""
ui/styles/theme.py

ui/themes.py 의 팔레트(dict)를 받아 QSS 문자열로 조립해 반환한다.
테마를 전환할 때는 build_qss(new_theme) 를 다시 호출해
app.setStyleSheet(...) 으로 전체 앱에 재적용한다.
"""

from __future__ import annotations

from PySide6.QtCore    import QPointF, QRectF, Qt
from PySide6.QtGui     import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QProxyStyle, QStyle

from ui.themes import Theme
from ui.constants import (
    FONT_FAMILY_UI, FONT_FAMILY_MONO,
    FONT_SIZE_BASE, FONT_SIZE_SMALL, FONT_SIZE_MEDIUM,
    RADIUS_DEFAULT, RADIUS_SMALL,
    BTN_MIN_WIDTH, BTN_MIN_HEIGHT, INPUT_MIN_HEIGHT,
    current_colors,
)


class AppProxyStyle(QProxyStyle):
    """외부 아이콘 에셋 없이 체크박스(✓)·라디오(●) 인디케이터를 벡터로 그리는 스타일."""

    def drawPrimitive(self, element, option, painter, widget=None):
        if element in (
            QStyle.PrimitiveElement.PE_IndicatorCheckBox,
            QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck,
        ):
            self._draw_checkbox(option, painter)
            return
        if element == QStyle.PrimitiveElement.PE_IndicatorRadioButton:
            self._draw_radio(option, painter)
            return
        super().drawPrimitive(element, option, painter, widget)

    @staticmethod
    def _centered_square(rect, size: float = 14.0) -> QRectF:
        cx = rect.x() + rect.width() / 2.0
        cy = rect.y() + rect.height() / 2.0
        return QRectF(cx - size / 2.0, cy - size / 2.0, size, size)

    def _draw_checkbox(self, option, painter: QPainter) -> None:
        colors = current_colors()
        state = option.state
        enabled = bool(state & QStyle.StateFlag.State_Enabled)
        checked = bool(state & QStyle.StateFlag.State_On)
        tristate = bool(state & QStyle.StateFlag.State_NoChange)
        hovered = enabled and bool(state & QStyle.StateFlag.State_MouseOver)
        selected = bool(state & QStyle.StateFlag.State_Selected)

        box = self._centered_square(option.rect, 14.0).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if checked or tristate:
            fill = QColor(colors['accent'] if enabled else colors['border'])
            border = QColor('#ffffff' if selected else (colors['accent'] if enabled else colors['separator']))
            mark_color = QColor('#ffffff' if enabled else colors['text_secondary'])
        else:
            fill = QColor(colors['bg_input'] if enabled else colors['bg_dark'])
            border = QColor(colors['accent'] if hovered else (colors['border'] if enabled else colors['separator']))
            mark_color = None

        painter.setBrush(fill)
        painter.setPen(QPen(border, 1.2))
        painter.drawRoundedRect(box, 3.0, 3.0)

        if checked and mark_color is not None:
            pen = QPen(mark_color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            poly = QPolygonF([
                QPointF(box.left() + 2.8, box.center().y() + 0.3),
                QPointF(box.left() + 5.3, box.bottom() - 3.0),
                QPointF(box.right() - 2.6, box.top() + 3.2),
            ])
            painter.drawPolyline(poly)
        elif tristate and mark_color is not None:
            pen = QPen(mark_color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(
                QPointF(box.left() + 3.0, box.center().y()),
                QPointF(box.right() - 3.0, box.center().y()),
            )

        painter.restore()

    def _draw_radio(self, option, painter: QPainter) -> None:
        colors = current_colors()
        state = option.state
        enabled = bool(state & QStyle.StateFlag.State_Enabled)
        checked = bool(state & QStyle.StateFlag.State_On)
        hovered = enabled and bool(state & QStyle.StateFlag.State_MouseOver)

        circle = self._centered_square(option.rect, 14.0).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if checked:
            fill = QColor(colors['accent'] if enabled else colors['border'])
            border = QColor(colors['accent'] if enabled else colors['separator'])
            dot = QColor('#ffffff' if enabled else colors['text_secondary'])
        else:
            fill = QColor(colors['bg_input'] if enabled else colors['bg_dark'])
            border = QColor(colors['accent'] if hovered else (colors['border'] if enabled else colors['separator']))
            dot = None

        painter.setBrush(fill)
        painter.setPen(QPen(border, 1.2))
        painter.drawEllipse(circle)

        if dot is not None:
            painter.setBrush(dot)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(circle.center(), 2.8, 2.8)

        painter.restore()


def build_qss(theme: Theme) -> str:
    """전체 앱에 적용할 QSS 문자열을 반환한다.

    Args:
        theme: ui.themes.LIGHT_THEME 또는 ui.themes.DARK_THEME (또는 동일 스키마의 dict)
    """
    bg_dark        = theme['bg_dark']
    bg_panel       = theme['bg_panel']
    bg_input       = theme['bg_input']
    accent         = theme['accent']
    accent_hover   = theme['accent_hover']
    accent_press   = theme['accent_press']
    success        = theme['success']
    warning        = theme['warning']
    error          = theme['error']
    text_primary   = theme['text_primary']
    text_secondary = theme['text_secondary']
    border         = theme['border']
    separator      = theme['separator']
    log_bg         = theme['log_bg']
    log_text       = theme['log_text']
    hover_row      = theme['hover_row']

    # 강조 버튼 글자색 및 다크 모드 그룹 제목 강조색
    accent_text = '#ffffff'
    title_accent = accent_hover if theme.get('name') == 'dark' else accent

    return f"""
/* ─────────────────────────────────────────────
   전역 기본값
───────────────────────────────────────────── */
* {{
    font-family: "{FONT_FAMILY_UI}", sans-serif;
    font-size: {FONT_SIZE_BASE}pt;
    color: {text_primary};
    outline: none;
}}

QMainWindow, QDialog {{
    background-color: {bg_dark};
}}

QWidget {{
    background-color: {bg_dark};
}}

/* ─────────────────────────────────────────────
   탭 위젯
───────────────────────────────────────────── */
QTabWidget::pane {{
    border: 1px solid {border};
    border-radius: {RADIUS_DEFAULT};
    background-color: {bg_panel};
    top: -1px;
}}

QTabBar::tab {{
    background-color: {bg_dark};
    color: {text_secondary};
    padding: 5px 10px;
    border: 1px solid {border};
    border-bottom: none;
    border-top-left-radius: {RADIUS_SMALL};
    border-top-right-radius: {RADIUS_SMALL};
    min-width: 60px;
    font-size: {FONT_SIZE_SMALL}pt;
}}

QTabBar::tab:selected {{
    background-color: {bg_panel};
    color: {text_primary};
    border-bottom: 2px solid {accent};
    font-size: {FONT_SIZE_BASE}pt;
}}

QTabBar::tab:hover:!selected {{
    background-color: {bg_input};
    color: {text_primary};
}}

/* ─────────────────────────────────────────────
   버튼
───────────────────────────────────────────── */
QPushButton {{
    background-color: {bg_input};
    color: {text_primary};
    border: 1px solid {border};
    border-radius: {RADIUS_SMALL};
    padding: 2px 10px;
    min-width: {BTN_MIN_WIDTH}px;
    min-height: {BTN_MIN_HEIGHT}px;
    font-size: {FONT_SIZE_SMALL}pt;
}}

QPushButton:hover {{
    background-color: {hover_row};
    border-color: {accent};
    color: {text_primary};
}}

QPushButton:pressed {{
    background-color: {bg_panel};
    border-color: {accent_press};
    color: {text_primary};
}}

QPushButton:disabled {{
    background-color: {bg_dark};
    color: {text_secondary};
    border-color: {separator};
}}

/* 강조 버튼 */
QPushButton[accent="true"] {{
    background-color: {accent};
    border-color: {accent};
    color: {accent_text};
    font-size: {FONT_SIZE_BASE}pt;
    font-weight: bold;
}}

QPushButton[accent="true"]:hover {{
    background-color: {accent_hover};
    border-color: {accent_hover};
    color: {accent_text};
}}

QPushButton[accent="true"]:pressed {{
    background-color: {accent_press};
    border-color: {accent_press};
    color: {accent_text};
}}

QPushButton[accent="true"]:disabled {{
    background-color: {bg_dark};
    color: {text_secondary};
    border-color: {separator};
}}

/* 위험(삭제) 버튼 */
QPushButton[danger="true"] {{
    background-color: transparent;
    border-color: {error};
    color: {error};
}}

QPushButton[danger="true"]:hover {{
    background-color: {error};
    border-color: {error};
    color: #ffffff;
}}

QPushButton[danger="true"]:pressed {{
    background-color: {error};
    border-color: {error};
    color: #ffffff;
}}

QPushButton[danger="true"]:disabled {{
    background-color: {bg_dark};
    color: {text_secondary};
    border-color: {separator};
}}

/* ─────────────────────────────────────────────
   입력 위젯
───────────────────────────────────────────── */
QLineEdit, QTextEdit, QPlainTextEdit,
QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: {bg_input};
    border: 1px solid {border};
    border-radius: {RADIUS_SMALL};
    padding: 2px 6px;
    min-height: {INPUT_MIN_HEIGHT}px;
    color: {text_primary};
    selection-background-color: {accent};
    selection-color: #ffffff;
    font-size: {FONT_SIZE_SMALL}pt;
}}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: {accent};
}}

QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled,
QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    background-color: {bg_dark};
    color: {text_secondary};
}}

QComboBox::drop-down {{
    border: none;
    width: 20px;
}}

QComboBox QAbstractItemView {{
    background-color: {bg_panel};
    border: 1px solid {border};
    selection-background-color: {accent};
    selection-color: #ffffff;
    color: {text_primary};
    font-size: {FONT_SIZE_SMALL}pt;
}}

QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    background-color: {bg_panel};
    border: none;
    width: 16px;
}}

/* 로그·모노 출력 */
QPlainTextEdit[mono="true"], QTextEdit[mono="true"] {{
    font-family: "{FONT_FAMILY_MONO}", monospace;
    font-size: {FONT_SIZE_SMALL}pt;
    background-color: {log_bg};
    color: {log_text};
    border: 1px solid {border};
    line-height: 1.4;
}}

/* ─────────────────────────────────────────────
   체크박스 / 라디오버튼 (벡터 인디케이터는 AppProxyStyle이 렌더링)
───────────────────────────────────────────── */
QCheckBox, QRadioButton {{
    spacing: 5px;
    color: {text_primary};
    font-size: {FONT_SIZE_SMALL}pt;
}}

QCheckBox:disabled, QRadioButton:disabled {{
    color: {text_secondary};
}}

/* ─────────────────────────────────────────────
   그룹박스
───────────────────────────────────────────── */
QGroupBox {{
    border: 1px solid {border};
    border-radius: {RADIUS_DEFAULT};
    margin-top: 10px;
    padding-top: 6px;
    font-size: {FONT_SIZE_SMALL}pt;
    color: {text_secondary};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 5px;
    left: 10px;
    color: {title_accent};
    font-size: {FONT_SIZE_SMALL}pt;
    font-weight: bold;
}}

/* ─────────────────────────────────────────────
   스크롤바
───────────────────────────────────────────── */
QScrollBar:vertical {{
    background-color: transparent;
    width: 8px;
}}

QScrollBar::handle:vertical {{
    background-color: {border};
    border-radius: 4px;
    min-height: 24px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {accent};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}

QScrollBar:horizontal {{
    background-color: transparent;
    height: 8px;
}}

QScrollBar::handle:horizontal {{
    background-color: {border};
    border-radius: 4px;
    min-width: 24px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {accent};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}

/* ─────────────────────────────────────────────
   리스트 / 트리 / 테이블
───────────────────────────────────────────── */
QListView, QTreeView, QTableView, QTreeWidget {{
    background-color: {bg_panel};
    border: 1px solid {border};
    border-radius: {RADIUS_SMALL};
    gridline-color: {separator};
    color: {text_primary};
    alternate-background-color: {bg_input};
    font-size: {FONT_SIZE_SMALL}pt;
}}

QListView::item:selected, QTreeView::item:selected,
QTableView::item:selected, QTreeWidget::item:selected {{
    background-color: {accent};
    color: #ffffff;
}}

QListView::item:hover:!selected, QTreeView::item:hover:!selected,
QTableView::item:hover:!selected, QTreeWidget::item:hover:!selected {{
    background-color: {hover_row};
}}

QHeaderView::section {{
    background-color: {bg_dark};
    color: {text_secondary};
    border: none;
    border-right: 1px solid {border};
    border-bottom: 1px solid {border};
    padding: 3px 6px;
    font-size: {FONT_SIZE_SMALL}pt;
}}

/* ─────────────────────────────────────────────
   레이블
───────────────────────────────────────────── */
QLabel {{
    background-color: transparent;
    color: {text_primary};
    font-size: {FONT_SIZE_SMALL}pt;
}}

QLabel[secondary="true"] {{
    color: {text_secondary};
}}

QLabel[success="true"] {{ color: {success}; }}
QLabel[warning="true"] {{ color: {warning}; }}
QLabel[error="true"]   {{ color: {error};   }}

/* ─────────────────────────────────────────────
   슬라이더
───────────────────────────────────────────── */
QSlider::groove:horizontal {{
    height: 3px;
    background-color: {border};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    background-color: {accent};
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 6px;
}}

QSlider::sub-page:horizontal {{
    background-color: {accent};
    border-radius: 2px;
}}

/* ─────────────────────────────────────────────
   프로그레스바
───────────────────────────────────────────── */
QProgressBar {{
    background-color: {bg_input};
    border: 1px solid {border};
    border-radius: {RADIUS_SMALL};
    height: 8px;
    text-align: center;
    color: transparent;
    font-size: {FONT_SIZE_SMALL}pt;
}}

QProgressBar::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {accent}, stop:1 {accent_hover});
    border-radius: {RADIUS_SMALL};
}}

/* ─────────────────────────────────────────────
   구분선
───────────────────────────────────────────── */
QFrame[frameShape="4"],
QFrame[frameShape="5"] {{
    color: {separator};
}}

/* ─────────────────────────────────────────────
   툴팁
───────────────────────────────────────────── */
QToolTip {{
    background-color: {bg_panel};
    color: {text_primary};
    border: 1px solid {accent};
    border-radius: {RADIUS_SMALL};
    padding: 3px 6px;
    font-size: {FONT_SIZE_SMALL}pt;
}}

/* ─────────────────────────────────────────────
   스플리터
───────────────────────────────────────────── */
QSplitter::handle {{
    background-color: {separator};
}}

QSplitter::handle:horizontal {{ width: 4px; }}
QSplitter::handle:vertical   {{ height: 4px; }}

QSplitter::handle:hover {{
    background-color: {accent};
}}

/* ─────────────────────────────────────────────
   상태바
───────────────────────────────────────────── */
QStatusBar {{
    background-color: {bg_dark};
    border-top: 1px solid {separator};
    color: {text_secondary};
    font-size: {FONT_SIZE_SMALL}pt;
}}

QStatusBar::item {{
    border: none;
}}
"""
