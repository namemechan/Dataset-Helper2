# Dataset-Helper-v2 - 개발자 가이드 (Developer Guide)

본 문서는 **Dataset-Helper-v2** 프로젝트의 아키텍처, 패키지 구조, 모듈 간 연결 관계를 설명하여 개발 및 유지보수를 돕기 위해 작성되었습니다.

---

## 0. 이 문서 사용법 — 무엇을 고치기 전에 먼저 여기를 보세요

파일 수가 많아 한 번에 전체 코드를 보기 어려우므로, **문제·개선·기능 추가 요청이 들어오면 코드를 열기 전에 먼저 이 문서에서 해당 영역을 찾고, 거기 적힌 "함께 확인할 파일" 목록만 열어보는 것**을 권장합니다.

| 요청 유형 | 먼저 볼 절 | 그 다음 열어볼 파일 |
|:---|:---|:---|
| 특정 탭의 버그/동작 이상 | §5 또는 §6.4의 해당 탭 행 | "연관 core/image 모듈" 컬럼에 적힌 파일 |
| "버튼을 눌러도 멈춘다 / 반응이 없다" | §7.4 (워커 안전망) | 그 탭의 `_XxxWorker` 클래스가 `SafeWorker`를 상속하는지 먼저 확인 |
| 화면이 깨지거나 정렬이 안 된다 | §7.1 (숫자 정렬), §6.3 (공용 위젯) | `NumericTreeItem`/`ZoomPanLabel`/`ImageViewerDialog` 사용 여부 |
| 새 탭 추가 | §2.5 (의존성 매트릭스), §6.4 | 기존 탭 중 가장 비슷한 것을 템플릿으로 삼기 |
| 새 설정 항목 추가 | §6.1 (`get_settings`/`load_settings` 계약) | `utils/settings.py`의 스키마도 함께 갱신 필요한지 확인 |
| XY표 만들기 관련 모든 것 | §7.2 — **반드시 먼저 읽기** | 사양을 임의로 바꾼 회귀가 두 번 있었던 영역 |
| exe 패키징/경로 문제 | §7.3 | `utils/settings.py` |
| "원본(v1.x tkinter)과 다르게 동작한다" | §2.5, 해당 모듈 행의 "원본 대응 파일" | 표에 적힌 원본 파일명으로 직접 대조 |
| 색상/팔레트를 바꾸고 싶다 | §6.2 | `ui/themes.py`의 `LIGHT_THEME`/`DARK_THEME` 딕셔너리만 수정 |
| "테마를 바꿔도 특정 영역만 색이 안 바뀐다" | §7.6 — **반드시 먼저 읽기** | 인라인 `setStyleSheet()`을 쓰면서 리스너 등록을 빠뜨린 위젯일 가능성이 높음 |

---

## 1. 아키텍처 개요 (Architecture Overview)

이 프로젝트는 **Python**과 **PySide6(Qt6)** 를 기반으로 한 GUI 애플리케이션입니다.

v1.x의 tkinter 기반 평탄(flat) 파일 구조에서, v2.0.0부터 **역할별 패키지 분리 구조**로 전면 리팩토링되었습니다.

### 핵심 디자인 패턴

- **UI / 로직 완전 분리:** `ui/` 패키지는 화면 표시와 사용자 입력만 담당하고, 실제 파일 처리·알고리즘은 `core/`, `image/` 패키지의 UI 비의존 모듈이 전담합니다. `core`·`image` 패키지는 PySide6를 import하지 않으므로, 향후 CLI나 다른 GUI 프레임워크로도 재사용할 수 있습니다.
  - **이 원칙은 한 번 깨진 적이 있습니다.** `analyzer_tab.py`에 파일시스템 조작 함수 5개가 직접 들어가 있던 회귀가 있었고, `core/dataset_analyzer.py`의 `BatchMover` 클래스로 이동시켜 복구했습니다(§5-F, §7.5 참고). 새 탭을 만들 때 "이 로직에 QWidget/QMessageBox가 전혀 안 보이는데도 탭 파일에 쓰고 있지 않은가"를 항상 점검하십시오.
- **스레드 분리 + 예외 안전망:** 시간이 걸리는 모든 작업은 `ui/widgets/worker_base.py`의 **`SafeWorker`**(`QThread` 서브클래스)로 분리되어 백그라운드에서 실행됩니다. `run()`을 직접 오버라이드하지 않고 `work()`를 오버라이드하면, 내부에서 예외가 나도 `error` 시그널이 자동으로 emit되어 UI가 영구히 멈추지 않습니다. **새 워커를 만들 때는 반드시 `SafeWorker`를 상속**하십시오(§7.4).
- **경로 중앙 관리 (exe 패키징 대응):** `utils/settings.py`의 `APP_DIR`이 "exe가 실행되는 폴더"와 "소스로 직접 실행할 때의 프로젝트 루트"를 동일한 방식으로 계산합니다. 설정·로그·실행취소·스냅샷 등 런타임에 생성되는 모든 파일이 **소스 실행과 exe 실행에서 완전히 동일하게 동작**합니다. 해당 폴더들은 소스에 포함되어 있지 않고, 앱 시작 시 `ensure_data_dirs()`가 없으면 자동으로 생성합니다.
- **테마 중앙화:** 색상·폰트·크기 토큰과 테마 리스너·스플리터 헬퍼는 `ui/constants.py`와 `ui/themes.py`에 정의되어 있고, `ui/styles/theme.py`의 `build_qss()`와 벡터 기반 `AppProxyStyle`이 이를 앱 전체에 일괄 적용합니다. 개별 위젯에서 `setStyleSheet()`을 산발적으로 호출하지 않습니다.
- **공용 위젯 재사용 (DRY):** 줌/팬 캔버스, 이미지 뷰어, 숫자 정렬 트리 항목처럼 두 곳 이상에서 필요한 UI 패턴은 `ui/widgets/`에 한 번만 구현하고 각 탭에서 import해 씁니다. 이 원칙도 한 번 깨져서(`xy_plot_tab.py`와 `search_filter_tab.py`에 거의 동일한 코드가 복제) §6.3의 4종 위젯으로 통합한 적이 있습니다. **줌/팬, 이미지 뷰어, 정렬 가능한 트리가 필요하면 새로 만들지 말고 먼저 `ui/widgets/`를 확인**하십시오.
- **설정 관리:** 사용자 설정은 JSON으로 영구 저장·로드됩니다. 메인 윈도우 및 9개 탭의 UI 상태는 `data/config/app_settings.json`에, 이미지 변환기 전용 설정은 `data/config/converter_config.json`에 별도로 저장됩니다.

---

## 2. 폴더 구조 (Folder Structure)

```
Dataset-Helper-v2/
├── main.py                    # 진입점 — QApplication 생성, 테마 적용, MainWindow 실행
├── requirements.txt
├── README.md
├── DEVELOPER_GUIDE.md
├── LICENSE
│
├── core/                      # 비즈니스 로직 (PySide6 비의존)
│   ├── tag_processor.py
│   ├── rename_processor.py
│   ├── file_manager.py
│   ├── search_filter.py
│   ├── duplicate_finder.py
│   ├── dataset_analyzer.py    # DatasetAnalyzer, DatasetSnapshot, BatchMover, format_size_generic
│   ├── repeat_algorithms.py   # 추천·최적·균등·기하평균·안정형 평균 리핏 알고리즘
│   ├── complexity_tagger.py   # 이미지 지표 분석(v11), 전체 데이터셋 기준선, 캡션 태깅
│   └── xyz_plot_engine.py
│
├── image/                     # 이미지 변환·메타데이터 전용 로직
│   ├── converter_engine.py
│   ├── file_utils.py
│   └── metadata.py
│
├── ui/                        # PySide6 UI 전체
│   ├── constants.py           # 폰트·크기 상수 + 테마 리스너 + 스플리터 저장/복원 헬퍼
│   ├── themes.py              # LIGHT_THEME / DARK_THEME 팔레트 (WCAG AA 대비 조율)
│   ├── main_window.py         # 메인 윈도우 (공통 툴바, 상태바, 창/탭 상태 저장, 종료 시 워커 정리)
│   ├── styles/
│   │   ├── __init__.py        # AppProxyStyle, build_qss export
│   │   └── theme.py           # 팔레트(dict) → QSS 변환 + 벡터 체크/라디오 AppProxyStyle
│   ├── widgets/                # 여러 탭에서 공유하는 커스텀 위젯 (새 UI 만들기 전 항상 먼저 확인)
│   │   ├── folder_selector.py     — FolderSelector (선택적 탐색기 열기 버튼 지원)
│   │   ├── log_widget.py          — LogWidget (배치 lines_appended 지원)
│   │   ├── worker_base.py         — SafeWorker
│   │   ├── zoom_pan_label.py      — ZoomPanLabel
│   │   ├── image_viewer.py        — ImageViewerDialog, pil_to_qimage, apply_exif_orientation
│   │   └── numeric_tree_item.py   — NumericTreeItem, SORT_KEY_ROLE
│   └── tabs/                   # 탭 9개, 각각 하나의 QWidget
│       ├── rename_tab.py
│       ├── single_file_tab.py
│       ├── tag_tab.py
│       ├── converter_tab.py
│       ├── duplicate_tab.py
│       ├── analyzer_tab.py
│       ├── search_filter_tab.py
│       ├── xy_plot_tab.py
│       └── complexity_tab.py
│
├── utils/                      # 공용 유틸리티
│   ├── common.py               # 상수(8종 이미지 확장자), 파일 쌍 탐색, monotonic RateLimiter 등
│   ├── logger.py               # 앱 전역 로거 싱글톤 (propagate=False, _stats_lock)
│   └── settings.py             # 경로 관리(APP_DIR 등) + 원자적 설정 저장/딥머지 로드
│
├── tests/                      # unittest 기반 단위·알고리즘·오프스크린 UI 테스트
│   ├── test_utils.py
│   ├── test_core_ops.py
│   ├── test_algorithms.py
│   ├── test_image_and_plot.py
│   └── test_ui_smoke.py
│
├── workspace/                  # 복잡도 태깅 기준선·이미지 분석 결과 (APP_DIR 기준 고정)
└── data/                       # 실행 중 자동 생성 (소스에는 존재하지 않음)
    ├── config/                 # app_settings.json, converter_config.json
    ├── logs/                   # app_YYYY-MM-DD.log
    ├── undo/                   # 이름변경·태그처리 실행취소 JSON
    └── snapshots/               # 데이터셋 스냅샷 JSON
```

### 패키지 간 의존 방향

```
ui/tabs/*  --depends on-->  core/*, image/*, utils/*, ui/widgets/*
ui/widgets --depends on-->  ui/constants
ui/styles  --depends on-->  ui/constants
core/*     --depends on-->  utils/common, utils/settings   (PySide6 import 없음)
image/*    --depends on-->  utils/logger                   (PySide6 import 없음)
```

`core`와 `image`는 어디서도 `ui`를 import하지 않습니다. 이 방향을 반대로 만드는 변경(예: `core` 모듈에서 `QMessageBox` 호출)은 아키텍처 원칙을 깨므로 지양합니다.

---

## 2.5 파일 종속성 매트릭스 — 무엇을 고치면 무엇을 같이 봐야 하는가

이 표는 "탭 파일 하나"가 실제로 의존하는 모든 파일을 나열합니다. 버그 수정이나 기능 추가 시, 해당 행에 적힌 파일을 전부 열어 영향 범위를 먼저 가늠하십시오. "원본 대응 파일"은 v1.x(tkinter) 시절 파일명으로, "원본과 다르게 동작한다"는 보고가 들어왔을 때 대조용으로 씁니다.

| 탭 (`ui/tabs/`) | 직접 의존하는 `core`/`image` 모듈 | 사용하는 공용 위젯 (`ui/widgets/`) | 원본 대응 파일(v1.x) |
|:---|:---|:---|:---|
| `rename_tab.py` | `core/rename_processor.py` | `LogWidget` | `rename_processor.py` + `main.py`의 `create_rename_tab` |
| `single_file_tab.py` | `core/file_manager.py` | `LogWidget` | `file_manager.py` + `main.py`의 `create_find_single_tab` |
| `tag_tab.py` | `core/tag_processor.py`, `utils/common.py`(`get_paired_files`) | `LogWidget` | `tag_processor.py` + `main.py`의 태그 탭 섹션 |
| `converter_tab.py` | `image/converter_engine.py`, `image/file_utils.py`, `image/metadata.py`(간접, engine 경유), `utils/settings.py`(변환기 설정), `utils/common.py`(`RateLimiter`, `format_file_size`), `utils/logger.py` | `LogWidget`, `FolderSelector` | `image_converter_tab.py`, `image_converter_engine.py`, `image_settings.py`, `metadata_utils.py`, `stego_utils.py` |
| `duplicate_tab.py` | `core/duplicate_finder.py` | `FolderSelector` | `duplicate_finder_tab.py`, `duplicate_finder.py` |
| `analyzer_tab.py` | `core/dataset_analyzer.py`, `core/repeat_algorithms.py` | `FolderSelector`, `SafeWorker`, `NumericTreeItem` | `dataset_analyzer_tab.py`, `dataset_analyzer.py` (특히 `BatchMoveWindow`, `SnapshotWindow` 클래스) |
| `search_filter_tab.py` | `core/search_filter.py`, `utils/common.py`(`RateLimiter`), `utils/logger.py` | `FolderSelector`, `SafeWorker`, `ImageViewerDialog`, `NumericTreeItem` | `search_filter_tab.py`, `search_filter.py` (특히 `ImageViewerWindow`, `_show_result_log`) |
| `xy_plot_tab.py` | `core/xyz_plot_engine.py` (행/열 결정 로직은 임의로 손대지 말 것 — §7.2) | `SafeWorker`, `ImageViewerDialog`(상속해 `_XYPreviewDialog`로 확장) | `xyz_plot_tab.py`, `xyz_plot_engine.py` |
| `complexity_tab.py` | `core/complexity_tagger.py`, `utils/common.py`(`RateLimiter`), `utils/settings.py`(`APP_DIR`), Pillow, NumPy, OpenCV | `FolderSelector`, `SafeWorker` | 신규 탭 (v2.1.0) |

### 공용 위젯 역방향 참조 — 이 위젯을 고치면 영향받는 탭

```
ui/widgets/worker_base.py (SafeWorker)
    사용처: 9개 탭의 워커 13개 전부 (rename_tab x2, single_file_tab, tag_tab,
            converter_tab, duplicate_tab, analyzer_tab x2, search_filter_tab x2,
            xy_plot_tab x2, complexity_tab). 시그니처(work() 오버라이드, error 시그널)를
            바꾸면 13곳 전부 영향을 받는다.

ui/widgets/zoom_pan_label.py (ZoomPanLabel)
    사용처: ui/widgets/image_viewer.py 내부에서만 직접 사용.
            (탭에서 직접 쓰지 않고 항상 ImageViewerDialog를 경유)

ui/widgets/image_viewer.py (ImageViewerDialog)
    사용처: search_filter_tab.py (이미지 클릭 시 뷰어),
            xy_plot_tab.py (_XYPreviewDialog가 이 클래스를 상속해
            '미리보기 저장'/'완성본 저장' 버튼을 추가)
    이 클래스의 _zoom_by()/_render() 좌표 계산을 바꾸면 두 탭 모두 영향받는다.

ui/widgets/numeric_tree_item.py (NumericTreeItem, SORT_KEY_ROLE)
    사용처: analyzer_tab.py (결과 테이블 8개 컬럼 중 7개),
            search_filter_tab.py (용량·해상도 컬럼)
    새 트리 컬럼에 숫자 정렬을 추가하려면:
       1) NumericTreeItem으로 행 생성
       2) item.setData(컬럼인덱스, SORT_KEY_ROLE, float(값))
       3) tree.setSortingEnabled(True) 호출 잊지 말 것
          (이게 빠지면 인디케이터만 보이고 정렬이 동작하지 않는다 — §7.1 참고)
```

### 설정 스키마를 바꿀 때 같이 확인할 파일

탭에 새 옵션을 추가하면 다음 3곳이 항상 같이 바뀌어야 합니다 (하나라도 빠지면 "설정이 저장은 되는데 재시작하면 초기화된다" 류의 버그가 생깁니다).

1. 탭 파일의 `get_settings()` — 새 키 추가
2. 같은 탭 파일의 `load_settings()` — 같은 키를 읽어 위젯에 반영
3. (이미지 변환기 옵션인 경우만) `utils/settings.py`의 `_default_converter_settings()` — 기본값 추가

---

## 3. 공통 유틸리티 (`utils/`)

| 파일 | 역할 |
|:---|:---|
| `common.py` | `IMAGE_EXTENSIONS`(8종: `.jpg .jpeg .png .gif .webp .bmp .tif .tiff`), `TEXT_EXTENSION`, `PERSON_COUNT_TAGS` 상수. `is_image_file`/`is_text_file` 판별. 단일 패스 대소문자 무관 `get_paired_files`. `process_with_multicore`(1건 이하 우회 및 상한 제한 풀). 음수·대용량 가드 `format_file_size`, `total<=0` 가드 `estimate_remaining_time`. `time.monotonic()` 기반 `RateLimiter`. |
| `logger.py` | `AppLogger` 클래스와 전역 싱글톤 `logger`. `propagate=False`와 단일 `_ModuleFilter`, `setup()` 재호출 시 기존 핸들러 닫기, `_stats_lock` 스레드 안전 통계 복사본 반환(`get_statistics()`), UI 레이어 동적 `add_gui_handler()`. |
| `settings.py` | 경로: `APP_DIR`, `DATA_DIR`, `LOG_DIR`, `UNDO_DIR`와 `ensure_data_dirs()`. 설정: `_atomic_write_json` 원자적 저장, `_deep_merge` + dict 타입 검증 기반 `load_app_settings`/`load_converter_settings`(기본 확장자 6그룹 포함). |

`APP_DIR`은 `sys.frozen`(PyInstaller exe 여부)을 확인해 결정되므로, 이 파일을 수정할 때는 항상 두 환경(소스 실행 / exe 실행) 모두에서 같은 동작을 하는지 확인해야 합니다.

---

## 4. 이미지 처리 모듈 (`image/`)

| 파일 | 역할 |
|:---|:---|
| `converter_engine.py` | 단일 이미지 변환(`convert_image` — `JPG`→`JPEG`, 애니메이션 `save_all=True`, `tempfile.mkstemp`/`os.replace` 원자적 저장), 배치 변환(`batch_convert_images` — 출력 경로 사전 예약, 청크 풀 기반 일시정지·중지, 동일 파일 덮어쓰기 `original_paths` 제외), `orient_image`(회전 후 Orientation 초기화), `prepare_image_for_format`(`16비트 I;16*`/`I`, `CMYK`, `PA`/`LA`/`P`/컬러 키 투명도 흰 배경 합성 및 WEBP 선택적 `webp_white_bg` 흰색 배경 처리), `apply_quality_settings(..., quality_enabled=...)`. |
| `file_utils.py` | `os.scandir` 기반 `scan_directory`, `_sanitize_filename` 경로·포맷 가드 포함 출력 경로 생성, `reserve_output_path`(사전 예약 충돌 방지), `validate_file_access(..., 'w')`, 비덮어쓰기 `create_backup`. |
| `metadata.py` | EXIF/PNG텍스트/`jpeg_comment` 추출·보존, AI 도구 감지, `prepare_save_options`(`preserve_enabled` 반영 및 EXIF 딥카피 + 비-bytes 태그 `41729` 제거). NumPy 벡터화 LSB 스테가노그래피(`embed_stealth_pnginfo`/`extract_stealth_pnginfo`): 표준 column-major 15B 시그니처 쓰기/읽기 + 레거시 row-major 16B NUL-패딩 읽기 폴백, 헤더 슬라이스 조기 판별, 용량 초과 `ValueError` 및 손상 페이로드 `None` 반환. JPEG 파일은 Stealth 검사를 생략. |

이미지 변환기 전용 설정 스키마는 더 이상 `image/`에 있지 않고 `utils/settings.py`의 `_default_converter_settings()`로 통합되어 있다.

> 주의 (converter_tab.py와 연동): `prepare_save_options()`는 `settings` 인자를 받지만 EXIF/PNG텍스트/스테가노그래피를 개별로 끄는 기능은 구현되어 있지 않다(원본 v1.x부터 그랬다). `converter_tab.py`의 메타데이터 설정 UI는 이 사실에 맞춰 단일 체크박스(보존 전체 켜기/끄기)만 제공한다. 세부 체크박스 3개를 UI에 추가하면 동작하지 않는 죽은 옵션이 되므로 추가하지 말 것 — 한 번 추가됐다가 제거된 적이 있다.

---

## 5. 비즈니스 로직 모듈 (`core/`)

### A. 이름 변경 — `rename_processor.py`
`RenameProcessor` 클래스(정적 메서드 모음). `_validate_base_name`으로 금지 문자·경로 탈출을 사전 검증하고, 하나의 `.txt`를 여러 이미지가 공유하는 경우 중단한다. `rename_file_pairs`는 UUID 기반 고유 임시 이름 → 최종 이름의 2단계 전략으로 순방향 번호 이동·스왑·Windows 대소문자 전용 리네임까지 충돌 없이 처리하며, 단계 중 실패하면 2단계 롤백으로 가능한 파일을 원래 이름으로 되돌린다. undo JSON은 마이크로초 타임스탬프와 `.resolve()` 경로로 저장하며, `undo_rename` 역시 2단계 복구를 수행하고 일부 실패 시 이력을 지우지 않아 재시도할 수 있다. `preview_rename`도 동일하게 기본 이름을 사전 검증한 뒤 미리보기를 생성한다.

### B. 단일 파일 찾기 — `file_manager.py`
`FileManager(folder_path)` 클래스. 공용 `IMAGE_EXTENSIONS` 8종과 단일 패스 대소문자 무관 `_scan_stems`로 `.bmp`/`.tiff` 등 짝 있는 파일의 오탐을 막고, `find_single_images`/`find_single_texts`·`delete_files`/`move_files`를 제공한다. `move_files`는 빈 `dest_folder` 가드와 호이스팅된 `dest.resolve()`/`used_names` 집합으로 대량 이동 시 충돌 회피와 성능을 보장한다.

### C. 태그 처리 — `tag_processor.py`
`TagProcessor` 클래스(정적 메서드 모음). `process_single_file`은 `utf-8-sig`로 BOM을 처리하되 원본 줄끝 개행을 유지한다. 핵심 `process_tags_logic(content, options)`은 다음 순서로 옵션을 적용한다:

0. 선택한 줄바꿈 처리 (`use_newline_process`) — CRLF/CR을 LF로 정규화한 뒤 줄바꿈 삭제, `, ` 치환, 첫 줄만 유지 중 하나를 수행. 태그 파싱 전에 적용된다.
1. 누락 인원수 태그 주입 (`use_missing_tag`, `PERSON_COUNT_TAGS` 정확 일치 판별)
2. 태그 치환 (`use_replace`)
3. 인접 태그 접두/접미 수정 (`use_neighbor_modify`)
4. CSV 기반 특수 처리 (`use_csv_process` + `csv_tags_set`, 빈 입력 안전 처리) — 추가/치환/삭제 3모드
5. 삭제 (`use_delete`, 조건부 포함)
6. 인원수·solo·사용자지정 태그 이동 + 추가 (`use_move_person`/`use_move_solo`/`use_move_custom`/`use_add`, 조건부 포함, 이동 여부 `did_move` 정확 판별)
7. 문자 정리: 괄호 앞에 백슬래시를 추가하되 백슬래시 패리티(`\\(` vs `\\\\(`)로 이중 이스케이프를 구분한다. 언더바 치환은 예외 문자가 하나라도 들어 있는 태그 전체를 건너뛴다.

`(new_content, changes)`를 반환한다. `process_folder`는 `ThreadPoolExecutor`와 명시적 에러 플래그(`_process_single_file_ex`)로 파일명에 `'오류'`가 포함된 정상 파일도 오판 없이 처리하며, `undo_last_processing`은 `fail == 0`일 때만 undo 파일을 삭제한다(상대 경로 실패 시 절대 경로 fallback 지원). `preview_tag_processing`은 최소 옵션 딕셔너리(`.get()`)도 안전하게 처리한다.

> 주의: 4번(CSV 처리)은 한 번 구현에서 완전히 빠진 적이 있다(`tag_tab.py`는 옵션을 만들어 넘기는데 `process_tags_logic`에 처리 분기 자체가 없었음). `tag_tab.py`의 `_build_options()`가 채우는 키(`use_csv_process`, `csv_tags_set`, `csv_mode`, `csv_add_pos`, `csv_input_text`)와 `process_tags_logic`이 실제로 `options.get(...)`하는 키가 1:1로 일치하는지, 옵션을 추가할 때마다 양쪽을 함께 grep해 확인하는 습관이 필요하다.

### D. 검색 및 분류 — `search_filter.py`
`FileEntry` 데이터 클래스(센티넬 `_UNSET` 기반 크기·해상도·태그·`tag_set` 지연 캐싱 및 `preload()`). 조건 평가는 `entry_passes_filter`가 담당하며, 다중 `NOT` 태그(`'a | b'`)는 드 모르간 법칙(`mode in ('or', 'not')`)으로 정확히 평가하고 빈 크기/해상도 입력은 `not` 모드에서도 통과시킨다. `search_files`는 단일 패스 대소문자 무관 `_collect_entries`와 비차단 취소·선택적 `preload()`를 사용한다. `process_entries`는 빈 `dest_folder`·동일 폴더 이동을 막고 `target_type='both'` 이동/복사 시 `_reserve_paired_stem`으로 이미지와 `.txt`의 충돌 스템을 동기화한다.

### E. 중복/유사 이미지 찾기 — `duplicate_finder.py`
`DuplicateFinder` 클래스. `scan_files`로 이미지(`IMAGE_EXTENSIONS` 8종) 목록을 수집한 뒤, 크기 사전 필터(`get_file_size_worker`)로 유일 크기 파일의 불필요한 MD5 해시를 건너뛴다. `match_resolution=True`는 연속 로그 비율(`abs(log_ar_a - log_ar_b) <= log(1.02)`)로 비교하며, `compute_dhash_worker`는 투명 RGBA를 흰 배경에 합성하고 JPEG `draft()`로 디코드를 가속한다. dHash 비교는 `threshold <= 0` O(N) 버킷, `1..15`(`N >= 200`) Multi-Index Hashing(MIH), 슬라이딩 윈도우를 조합하며, 태그 비교는 역색인 기반 Jaccard 계산으로 고속화했다. 그룹핑은 비재귀 반복형 경로 압축 `UnionFind`를 사용하며, 범위 검색 모드(`range_threshold`)는 MD5 그룹을 최상위 `'md5'`로 분리하고 `'dhash'` 구간은 누적 Union-Find 단일 패스로 생성한다.

### F. 데이터셋 분석 — `dataset_analyzer.py` + `repeat_algorithms.py`
세 부분으로 구성된다.

- `DatasetAnalyzer`: `make_buckets`(면적 보존 및 경계 보정), `_best_bucket_index`(로그 비율 `abs(log(orig_ar / b_ar))` 대칭 매칭), `_is_ar_mismatch`(대칭형 1.3배 초과 기준), `analyze_folder_worker`/`scan_directories`(루트 및 비-리프 폴더 이미지 포함 스캔, `rebucketize_with_mismatches`로 스캔 없이 미스매치 재계산), `calculate_waste`(`batch_total<=0` 가드) 및 `calculate_pooled_waste`(kohya-ss 통합 버킷 기준 낭비율·스텝 계산).
- `core/repeat_algorithms.py`: 추천·최적·균등·기하평균(`geomean`)·안정형 평균 리핏 알고리즘 제공. `_solve` 상한을 `max(2.0, factor)`로 보정해 `tolerance > 2.0`에서도 정상 동작하며, 탐색 리핏 상한은 4096(안정형 평균 기본 상한 10)이다.
- `DatasetSnapshot` & `BatchMover`: `DatasetSnapshot.collect`는 루트·비-리프 폴더 이미지와 `pair_count`를 수집·비교한다. `BatchMover`는 Windows 금지 문자(`|`) 대신 `{dest_name}_{n}` 폴더명을 사용하고 자기 경로 이동을 차단하며, `dup='merge'` 시 단일 스캔과 `_allocate_shared_stem`으로 `.txt` 짝 파일까지 동반 충돌 회피한다.

### G. XY표 만들기 — `xyz_plot_engine.py`
`FolderEntry`, `XYPlotConfig`, `BuildResult`. 핵심 함수 `build_plot(config, progress_callback=None)`은 2-패스 스트리밍 빌드로 이미지를 한 번씩 순차 로드·배치해 대용량 그리드 메모리 사용량을 크게 줄이고, `@lru_cache` 폰트 로드·`_to_rgb_white_bg`(투명 `P`/`LA` 흰 배경 합성)·`METHOD_CROP`의 `math.ceil` 크롭으로 검은 1px 테두리 결함을 제거했다. `row_labels_extra` 빈 칸 인덱스 보존, 빈 그리드 `RESIZE_CUSTOM` 선검사, `FONT_FIT` 실제 렌더링 폭 기반 이진 탐색, 경계 클램핑 `_draw_grid`를 지원한다.

> v2.0.0 회귀 주의사항 (가장 자주 깨졌던 영역): 이 파일은 리팩토링 과정에서 두 차례 문제가 있었다.
> 1. 행/열 결정 로직이 임의로 재작성되어 `grid_rows`/`grid_cols` 설정이 무시되고 항상 폴더 수·이미지 수로 강제되는 회귀.
> 2. `build_preview()`에 애초에 `progress_callback` 파라미터가 없어서 `xy_plot_tab.py`의 워커가 호출하면 `TypeError`가 나던 버그.
>
> 현재는 원본 알고리즘과 계약을 보존하고 있으므로, 이 파일을 수정할 때는 반드시 위 두 항목이 깨지지 않는지 `tests/test_image_and_plot.py`를 포함해 단위 테스트로 확인해야 한다.

### H. 복잡도 태깅 — `complexity_tagger.py`
`ComplexityTagger`가 데이터셋 이미지 분석, 기준선 관리, 캡션 태깅을 담당한다. 기본 워크스페이스는 `APP_DIR/workspace/`에 고정되며 `psutil` 기반 stale `.lock` PID 복구, 비파괴 원자적 CSV 덮어쓰기(`_write_cache_atomic`)를 지원한다. UI는 `ui/tabs/complexity_tab.py`의 `ComplexityTab`/`_AttributeWorker`이다.

- **계산 지표 (`METRIC_VERSION = 'v11'`):** `ATTRS` 5개 값을 분석용 RGB(투명도 흰 배경 합성, 선택 계산 해상도 적용)에서 NumPy 벡터화로 계산하고 원본 해상도(`width`/`height`)와 함께 CSV에 저장한다.
  - **밝기 (`brightness`)** — `lum = (0.299*R + 0.587*G + 0.114*B) / 255.0`의 평균 `mean(lum)` (`[0, 1]`).
  - **채도 (`saturation`)** — `mx = max(R,G,B)/255`, `mn = min(R,G,B)/255`, `chroma = mx - mn`일 때 `clip(mean((chroma / (mx + 0.05)) * 1.05), 0, 1)`. 저명도 원색 이미지의 채도를 살리면서 순수 암부 양자화 노이즈는 억제한다.
  - **대비 (`contrast`)** — 휘도 `lum`의 표준편차 `std(lum)` (`[0, 1]`).
  - **색온도 (`color_temperature`)** — `(mean_R - mean_B) / (mean_R + mean_B + 12.75)`. 극암부에서 분모가 0에 가까워질 때 값이 튀지 않도록 분모 안정화 상수 `12.75`를 둔다(`[-1, 1]` 범위 내).
  - **복잡도 (`complexity`)** — 아래 LAB 공간 기울기/다중 스케일 알고리즘 계산(`_complexity_from_array`, `np.bincount` 방향 히스토그램 벡터화).
- **기준선, 캐시 및 태그 처리:** `calibrate()`는 O(N) 평균·표준편차 계산을 수행하고 `metric`의 알고리즘 키(`_METRIC_ALGO_KEYS`)만 비교해 불필요한 재계산을 줄인다. `split_tag()`는 캡션 맨 끝뿐 아니라 중간에 섞인 `지표=등급` 토큰까지 인식·분리하며, `remove_tags(recursive=False)`는 빠른 비재귀 스캔으로 동작한다.
- **복잡도 세부 단계 (`_complexity_from_array`, `v11`에서는 기본 지표 보정 및 벡터화 적용):**
  1. **LAB 변환과 상대 패치 격자.** 분석 RGB를 OpenCV의 8비트 CIE LAB으로 변환하고 float32로 계산한다. 이미지의 짧은 변이 16px보다 작으면 `too_small` 오류다. 긴 변을 기준으로 약 32칸이 되도록 `ny = max(1, round(h / max(h,w) × 32))`, `nx = max(1, round(w / max(h,w) × 32))`를 정한다. 따라서 패치 수는 종횡비에 따라 달라지고 고정 픽셀 크기의 타일을 반복 배치하지 않는다.
  2. **세 스케일의 픽셀 상대 단위.** 원본, 절반, 1/4 크기 영상에서 계산한다. 축소는 `INTER_AREA`를 쓴다. 각 스케일의 미분값을 `pixel_unit = 긴 변 / (768 × 2^스케일)`로 보정해 긴 변 768px인 기준 크기와 비교 가능한 단위로 맞춘다. 스케일별 패치 디테일은 `0.5 × 원본 + 0.3 × 절반 + 0.2 × 1/4`로 합친다.
  3. **2차 잔차로 노이즈 바닥 추정.** 각 LAB 채널에 `[[1,-2,1],[-2,4,-2],[1,-2,1]]` 고주파 잔차 커널을 적용하고 긴 변 `1/48` 창 평균의 10백분위수를 `sqrt(pi/2)/6`과 곱해 노이즈를 추정한다.
  4. **노이즈 억제 기울기 응답.** 3×3 Sobel 미분을 `pixel_unit`으로 정규화해 `log1p(max(m - 3 × sigma, 0) / sigma)`를 구하고 `detail = L + 0.35 × (a + b)`로 합친다.
  5. **공간 분포에 대한 디테일 점수.** 상대 패치 격자별 가중합 `d_i`로 일반화 평균 `(mean(d_i^1.5))^(1/1.5)`와 활성 패치(`d_i > 0.25`) 비율을 계산한다.
  6. **패턴 다양성 보정.** 8방향 구조 텐서 히스토그램(`np.bincount`)과 다중 스케일 descriptor 간 Hellinger 거리, 사전 수축(`6 × 0.5`)으로 `diversity`를 구한다.
  7. **스케일 지속성 보정.** `persistence = clip((0.6 × half + 0.4 × quarter) / (fine + 1e-6), 0, 1)`로 미세 노이즈성 반응을 감쇠시킨다.
  8. **최종 결합과 압축.** `core = detail_score × (0.75 + 0.25 × diversity) × (0.6 + 0.4 × persistence) × (0.8 + 0.2 × active_fraction)` → `complexity = core / (1 + core)` (`[0, 1)`).
- **테스트 실행:** `$env:QT_QPA_PLATFORM='offscreen'; python -m unittest discover -s tests -v` (`core/`·`image/` 내 `PySide6` 비의존 검증 포함).

---

## 6. UI 레이어 (`ui/`)

### 6.1 메인 윈도우 — `main_window.py`
`MainWindow(QMainWindow)`. 상단 툴바(작업 폴더 `FolderSelector(..., show_open_btn=True)` + 사용 코어 `QSpinBox` + 테마 토글 버튼), `QTabWidget`(9개 탭), 하단 `QStatusBar`(현재 탭·실제 적용 경로〔작업 폴더/독립 경로/입력 폴더/XY표 폴더〕 및 `(하위폴더포함)` 여부·코어·테마 실시간 요약)로 구성된다. 코어 수는 OS 한도에 맞춰 클램프하고 `_broadcast_folder`/`_broadcast_cores`로 탭에 전달한다. 창 크기·최대화 여부·마지막 활성 탭(`window_width`, `window_height`, `window_maximized`, `active_tab_index`)을 저장/복원(모니터 작업 영역 클램프)하며, `closeEvent`에서는 9개 탭 전체의 `stop_workers()` 호출 후 `converter_tab.save_settings_on_close()`와 앱 설정을 저장한다. 인터랙션은 오조작 방지를 위해 **보수적 원칙**(드래그 앤 드롭 및 전역 단축키 미적용)을 유지한다.

각 탭은 다음 두 메서드를 구현해 `MainWindow`와 연동된다. 이 계약은 모든 탭이 예외 없이 지켜야 하며, 새 탭을 추가할 때 가장 먼저 구현해야 할 부분이다.
```python
def get_settings(self) -> dict: ...   # 종료 시 저장할 현재 UI 상태
def load_settings(self, s: dict) -> None: ...  # 시작 시 복원
```
공통 작업 폴더·코어 수를 사용하는 탭은 추가로 `set_folder(folder: str)` / `set_num_cores(n: int)`와 종료 안전용 `stop_workers()`를 구현한다. (§2.5의 "설정 스키마를 바꿀 때" 항목도 같이 참고)

### 6.2 디자인 시스템 — `themes.py`, `constants.py`, `styles/theme.py`

색상은 **두 개의 팔레트(라이트/다크)를 실행 중에 전환**할 수 있는 동적 시스템으로 관리된다. 색상 외의 폰트·크기·간격과 스플리터 저장 헬퍼(`get_splitter_sizes`/`restore_splitter_sizes`)는 `constants.py`에 정의된다.

- **`ui/themes.py`** — `LIGHT_THEME`/`DARK_THEME` 두 딕셔너리(`Theme` TypedDict)에 색상을 정의한다. WCAG AA(4.5:1 이상) 텍스트/강조 버튼 대비를 충족하도록 명도와 채도를 조율했다. `get_theme(name)`으로 팔레트를 반환한다.
- **`ui/constants.py`** — 폰트(`FONT_*`)·크기(`BTN_MIN_*`, `INPUT_MIN_HEIGHT` 등)·간격(`SPACING_*`, `PADDING_*`) 정적 상수와 테마 전환 리스너, 스플리터 헬퍼를 제공한다.
  - `set_theme(name)` — 활성 테마를 바꾸고 등록된 모든 리스너를 호출한다(`RuntimeError`가 난 죽은 위젯 리스너는 자동 해제).
  - `get_theme_name()` / `current_colors()` — 활성 테마 이름과 현재 팔레트 반환.
  - `INITIAL_THEME_NAME` — 저장된 설정이 없을 때 최초 표시 테마 (`'light'`).
  - `get_splitter_sizes(splitter, fallback)` / `restore_splitter_sizes(splitter, value)` — 숨겨진 탭의 `[0, 0]`이 저장되지 않도록 보호하며 스플리터 비율을 저장·복원한다.
- **`ui/styles/theme.py`** — `build_qss(theme)`(QSS 문자열 생성)와 `AppProxyStyle(QProxyStyle)`(외부 아이콘 파일 없이 `QPainter`로 체크박스 ✓·트리스테이트·라디오 ●를 직접 그리는 벡터 스타일)을 제공한다. `QStyleSheetStyle` 래핑 환경에서도 중복 적용을 막기 위해 `QApplication`의 `_has_app_proxy_style` 동적 속성으로 설치 여부를 판별한다. QSS에는 `[accent="true"]:disabled`, `[danger="true"]:disabled`, `QComboBox:focus`, `QSplitter::handle:hover`, `QStatusBar` 규칙과 960px 최소 폭 대응용 `QTabBar::tab` 패딩이 포함된다.

위젯 코드에서 색상 리터럴이나 고정 px를 임의로 쓰지 않고, 색상은 `current_colors()['키']`로, 크기는 `constants.py` 상수로 참조한다. 개별 위젯 스타일 분기는 `setProperty('accent', True)`/`setProperty('danger', True)`를 우선 사용하고, 인라인 `setStyleSheet()`을 써야 할 때만 §7.6 리스너 패턴을 따른다.

### 6.3 공용 위젯 — `widgets/`

새로운 UI 패턴이 필요할 때는 먼저 이 목록에 이미 있는지 확인하십시오. 두 곳 이상에서 같은 패턴(줌/팬, 숫자 정렬 등)이 필요해졌는데 매번 새로 작성하면 한쪽만 고치고 다른 쪽을 빠뜨리는 회귀가 발생하기 쉽습니다(실제로 두 번 발생).

| 위젯/클래스 | 파일 | 역할 | 현재 사용처 |
|:---|:---|:---|:---|
| `FolderSelector` | `folder_selector.py` | `[경로 입력창][찾아보기]` (+선택적 `[열기]` 탐색기 버튼) 위젯. `path_changed`, `path()`/`set_path()`/`is_valid()`. | 메인 윈도우 툴바(`show_open_btn=True`) + 4개 탭 "독립/저장 경로" |
| `LogWidget` | `log_widget.py` | 스레드 안전 로그 뷰어. `append_line()` 단건과 배치 `lines_appended`(`setUpdatesEnabled(False)` + `beginEditBlock()`) 지원. | rename/single_file/tag/converter 탭 |
| `SafeWorker` | `worker_base.py` | `QThread` 베이스. `run()` 대신 `work()`를 오버라이드하면 예외 발생 시 자동으로 `error(str)` 시그널이 emit된다(트레이스백 포함). §7.4 참고. | 9개 탭의 워커 13개 전부 |
| `ZoomPanLabel` | `zoom_pan_label.py` | 마우스 위치 중심 줌 + 좌클릭 드래그 팬을 지원하는 `QLabel`. `QScrollArea`와 줌/맞춤 콜백을 주입받아 동작. | `image_viewer.py` 내부 전용 (직접 쓰지 않음) |
| `ImageViewerDialog` | `image_viewer.py` | 이미지 1장을 줌/팬/맞춤/1:1로 보는 다이얼로그. `QImageReader.setAutoTransform(True)` + null 가드 + `done()`/`closeEvent()` 리스너 해제 포함. | `search_filter_tab.py` (직접), `xy_plot_tab.py`의 `_XYPreviewDialog`(상속) |
| `NumericTreeItem`, `SORT_KEY_ROLE` | `numeric_tree_item.py` | `QTreeWidget` 컬럼별 숫자 정렬 키 지원. 사용법은 §2.5의 "역방향 참조" 항목 참고. | `analyzer_tab.py`, `search_filter_tab.py` |

### 6.4 탭 — `tabs/`
각 탭은 `QWidget`을 상속한 독립 클래스이며, 9개 탭 모두 최소 창 크기 `960×680` 내에서 `minimumSizeHint()`가 잘리지 않도록 설계되어 있고, 스플리터 레이아웃을 갖춘 탭들은 사용자 분할 비율을 저장·복원한다. 워커 완료 시그널은 `QThread.finished` 충돌을 막기 위해 `result_ready`(또는 `complexity_tab`의 `done`)를 사용한다.

| 탭 파일 | 클래스 | 주요 워커/다이얼로그 |
|:---|:---|:---|
| `rename_tab.py` | `RenameTab` | `_RenameWorker`, `_UndoWorker`, 진행 표시바, 주요 입력 툴팁 |
| `single_file_tab.py` | `SingleFileTab` | `_FindWorker`, 탐색 주 버튼(`accent="true"`), 진행 표시바, 툴팁 |
| `tag_tab.py` | `TagTab` | `_TagWorker`, 좌측 스크롤 옵션 패널, 진행 표시바, 툴팁 |
| `converter_tab.py` | `ConverterTab` | `_ConvertWorker`, 좌측 스크롤 패널, 단일/전체 확장자 동기화, `RateLimiter` |
| `duplicate_tab.py` | `DuplicateTab` | `_SearchWorker`, 트리/캐시된 미리보기 리사이즈, 스플리터 비율 저장, 툴팁 |
| `analyzer_tab.py` | `AnalyzerTab` | `_ScanWorker`, `_BatchMoveDialog`+`_BatchMoveWorker`, `_SnapshotDialog`, 기하평균 버튼, 통합 버킷 요약 |
| `search_filter_tab.py` | `SearchFilterTab` | `_SearchWorker`, `_ActionWorker`, `_ResultLogDialog`, `RateLimiter`, `eventFilter` 미리보기 클릭 |
| `xy_plot_tab.py` | `XYPlotTab` | `_PreviewWorker`, `_SaveWorker`, `_XYPreviewDialog`, `_FolderRow`, 스플리터 비율 저장, §7.2 사양 |
| `complexity_tab.py` | `ComplexityTab` | `_AttributeWorker`, 상단 스크롤 + 수직/수평/세부 3중 스플리터, `RateLimiter`, 캐시된 미리보기 |

---

## 7. 까다로운 부분 상세 설명

### 7.1 analyzer_tab / search_filter_tab — 숫자 컬럼 정렬

`QTreeWidget`의 기본 정렬은 모든 컬럼을 문자열로 비교하므로, `"9개"`와 `"10개"`를 비교하면 `"10개" < "9개"`로 잘못 정렬된다(낭비율 `%`, 용량 KB, 해상도 등도 동일 문제). 해결책은 `ui/widgets/numeric_tree_item.py`의 `NumericTreeItem`이다. 실제 표시 텍스트와 별개로 `SORT_KEY_ROLE` 위치에 `float` 정렬 키를 저장해두고, 그 키로 비교한다. 키가 없는 컬럼(폴더 이름)은 자동으로 텍스트 비교로 폴백한다.

새로운 숫자 컬럼을 추가할 때 체크리스트:
1. 그 트리에 행을 추가할 때 `QTreeWidgetItem` 대신 `NumericTreeItem` 사용
2. 해당 컬럼에 `item.setData(컬럼인덱스, SORT_KEY_ROLE, float(값))` 호출
3. `tree.setSortingEnabled(True)`를 호출했는지 반드시 확인 — 이게 빠지면 헤더에 정렬 화살표만 보이고 클릭해도 아무 일도 안 일어나는, 겉보기엔 정상인데 실제로는 죽은 버튼이 된다(실제로 `search_filter_tab.py`에서 이 한 줄이 빠져 있던 적이 있다).

### 7.2 xy_plot_tab — UI 구조는 원본 사양을 그대로 따른다

이 탭은 좌측 11개 설정 그룹과 우측 "라벨 입력 격자"로 구성되며, 완성본 미리보기는 메인 탭 화면에 없고 항상 별도 팝업(`_XYPreviewDialog`, `ImageViewerDialog`를 상속)으로 열린다. 이는 의도적 사양이며, 우측 패널을 미리보기 캔버스로 오해하고 변경하면 안 된다. 이 사양을 잘못 이해하고 전체를 다시 구현해버린 회귀가 실제로 있었다.

주요 사양:
- 이미지 배치 방향 그룹에는 행/열 라디오와 행↔열 스왑 버튼만 있다. 행수·열수 입력은 우측 패널의 컨트롤바(`grid_rows_edit`/`grid_cols_edit`)에 있다.
- 이미지 셀 크기(바짝붙이기/최장변 정사각형)와 혼합 해상도 처리(최대/최소/직접 기준 + 스케일/크롭 처리 방식)는 서로 다른 그룹이다. 합치지 않는다.
- 정렬 순서는 드롭다운이 아니라 "기준(이름/날짜/크기)" 라디오 한 줄 + "방향(오름/내림)" 라디오 한 줄이다.
- 격자 입력칸(`_label_entries`)의 첫 행은 열 라벨, 첫 열은 행 라벨이며 기본값이 `열{c}`/`행{r}` 텍스트로 채워져 있다. `_collect_config`는 이 칸에 값이 있으면(기본값이라도) 항상 대응하는 `FolderEntry.label`을 덮어쓴다 — 즉 셀프 선택에서 입력한 라벨보다 격자 행 라벨이 최종 우선이다. 이는 원본 사양이므로, "폴더에 입력한 라벨이 사라진다"는 보고가 있어도 임의로 격자 기본값을 비워서는 안 된다(한 번 비웠다가 사양 위반으로 되돌린 적이 있다).
- `GRID_MAX`(현재 50, `xy_plot_tab.py` 최상단)는 격자 입력칸 위젯이 너무 많이 생성되어 GUI가 느려지는 것을 막기 위한 안전장치다. 더 큰 표가 필요하면 이 상수만 올리면 된다. (원본 v1.x의 값은 12였는데, 너무 작아 50으로 상향했다.)
- 미리보기/저장 버튼, 줌·팬 동작은 `_XYPreviewDialog`가 `ImageViewerDialog`(§6.3)를 상속해 구현하며, 이 다이얼로그 고유 로직은 `_save_preview`/`_save_final` 두 메서드뿐이다. 줌/팬 자체를 고치고 싶다면 이 탭이 아니라 `ui/widgets/image_viewer.py`를 고쳐야 하며, 그 경우 `search_filter_tab.py`의 이미지 뷰어도 함께 영향을 받는다(§2.5 역방향 참조 참고).

`build_plot`/`build_preview`의 행·열 결정 로직 회귀에 대해서는 §5-G를 반드시 함께 참고한다.

### 7.3 exe 패키징 시 경로 동작

`utils/settings.py`의 `_resolve_app_dir()`이 `sys.frozen` 여부로 분기한다. PyInstaller로 패키징할 때는 `--onefile` 모드에서도 `sys.executable`이 실제 exe 경로를 가리키므로 별도 처리가 필요 없다. 다만 `.spec` 파일에 리소스(폰트 등)를 추가할 경우, 그 리소스의 경로는 `sys._MEIPASS`(코드/리소스 임시 폴더) 기준이어야 하고, 런타임 생성 데이터(`data/`)는 절대 그 안에 쓰면 안 된다 — `_MEIPASS`는 읽기 전용이며 프로세스 종료 시 삭제된다. 현재 이 프로젝트는 외부 리소스 파일(이미지, 아이콘, `.qss` 등)이 전혀 없으므로(QSS는 Python 코드로 생성, 폰트는 OS 시스템 폰트 경로를 직접 탐색) `auto-py-to-exe` 등에서 Additional Files를 추가할 필요가 없다.

### 7.4 워커 안전망 (SafeWorker) — "버튼을 눌렀는데 멈췄다"의 가장 흔한 원인

`QThread.run()` 내부에서 예외가 발생하면 Qt는 예외를 콘솔에만 출력하고 삼켜버린다. `run()` 끝에서 emit하기로 되어 있던 "완료" 시그널이 발행되지 않으므로, 그 시그널을 기다리며 비활성화해둔 버튼은 영원히 눌리지 않는 상태로 남는다. 권한 없는 폴더, 손상된 이미지 파일, 디스크 공간 부족 등 실제 사용 환경에서 충분히 발생하는 상황이다.

`ui/widgets/worker_base.py`의 `SafeWorker`가 이를 해결한다 — `run()`이 아니라 `work()`를 오버라이드하게 하고, `run()` 안에서 `work()`를 `try/except`로 감싼다. 새 워커를 만들 때 체크리스트:

1. `class _MyWorker(SafeWorker):` 로 선언 (`QThread` 직접 상속 금지)
2. `run()` 대신 `def work(self) -> None:` 구현
3. 호출부에서 `worker.error.connect(self._on_worker_error)` 연결 — 이 연결을 빠뜨리면 예외가 조용히 무시되는 것과 똑같은 결과가 된다
4. 완료 시그널은 `QThread.finished` 내장 시그널과 충돌하지 않도록 `result_ready`(또는 `done`) 이름으로 정의한다
5. `_on_worker_error(self, traceback_text: str)` 슬롯에서 최소한 `_set_busy(False)`로 UI 잠금을 풀고 `QMessageBox.critical`로 알릴 것

> 과거에 8개 워커 중 6개가 이 패턴 없이 `QThread.run()`을 직접 구현하고 있었고, `duplicate_tab.py`의 검색 워커는 한술 더 떠 예외를 빈 결과(`{}`)로 바꿔 반환해 사용자가 실패 사실조차 알 수 없게 되어 있었다. 현재는 9개 탭의 13개 워커 전부 `SafeWorker`로 통일되어 있으며 `MainWindow.closeEvent`에서 전 탭 `stop_workers()`로 안전 종료한다. 새 워커를 추가하면서 이 패턴을 따르지 않으면 회귀다.

### 7.5 UI/로직 분리 위반 사례 — analyzer_tab의 BatchMover

`ui/tabs/analyzer_tab.py`에 `_fmt_size_generic`, `_folder_size`, `_count_files`, `_resolve_file_conflict`, `_process_one_folder` 5개 함수가 PySide6와 전혀 무관한 순수 파일시스템 로직임에도 탭 파일에 직접 작성되어 있던 적이 있다. §1에서 명시한 "core/image는 UI 비의존" 원칙과 정면으로 충돌하는 사례였다. 지금은 `core/dataset_analyzer.py`의 `BatchMover` 클래스(+모듈 함수 `format_size_generic`)로 이동했고, 탭 파일은 `BatchMover.process_one_folder(...)`처럼 호출만 한다.

판별 기준: 새로 작성하는 함수/메서드에 `QWidget`, `QMessageBox`, `Signal`, `self.xxx_btn` 같은 PySide6 관련 식별자가 한 번도 등장하지 않는다면, 그 코드는 `ui/tabs/`가 아니라 `core/` 또는 `image/`에 있어야 한다. 탭 파일에 `import shutil`이나 `import os`가 늘어나면서 파일 조작 로직이 같이 따라 들어오고 있다면 경고 신호로 보고 점검한다.

### 7.6 테마 리스너 패턴 — "테마를 바꿔도 이 영역만 색이 안 바뀐다"

전역 QSS(`build_qss(theme)`)는 `QPushButton`, `QLabel` 같은 위젯 **타입**에 스타일을 적용하므로, `app.setStyleSheet()`을 다시 호출하면 거의 모든 위젯이 자동으로 새 색을 받는다. 그런데 위젯에 직접 `widget.setStyleSheet("background-color: #1e1e1e;")`처럼 **인라인 스타일**을 한 번 줘버리면, 그 위젯은 이후 전역 QSS가 다시 적용되어도 자신의 인라인 스타일을 그대로 유지한다(인라인이 항상 우선순위가 더 높기 때문). 결과적으로 `set_theme()`을 호출해도 그 위젯만 색이 바뀌지 않는 것처럼 보인다.

이런 일이 실제로 있었던 위치: `xy_plot_tab.py`의 라벨 입력 격자(`grid_scroll`/`grid_inner`와 그 안의 셀들), `duplicate_tab.py`의 안내 힌트 라벨, `image_viewer.py`의 안내 힌트와 캔버스 배경. 공통점은 모두 **QSS 선택자로 표현하기 애매한 동적 배경**(스크롤 영역, 동적으로 생성되는 셀, 캔버스)이라 인라인 스타일을 피할 수 없었다는 것이다.

해결책은 `ui/constants.py`의 리스너 시스템이다.

```python
# 위젯 쪽 — 보통 __init__ 끝에서 1회 등록
def _apply_theme_colors(self) -> None:
    colors = current_colors()
    self.some_widget.setStyleSheet(f"background-color: {colors['bg_input']};")

register_theme_listener(self._apply_theme_colors)

# 다이얼로그처럼 열고 닫는 일시적 위젯이면 닫을 때 해제
def closeEvent(self, event) -> None:
    unregister_theme_listener(self._apply_theme_colors)
    super().closeEvent(event)
```

`set_theme(name)`이 호출되면 등록된 모든 콜백이 순서대로 실행된다. 콜백 안에서 이미 삭제된 C++ 위젯을 건드려 `RuntimeError`가 발생하면 `set_theme()`이 해당 리스너를 목록에서 자동 해제하므로 누수나 테마 전환 중단을 방지할 수 있다 — 다만 다이얼로그 등 일시적 위젯은 `done()`/`closeEvent`에서 직접 `unregister_theme_listener`로 해제하는 것을 원칙으로 한다.

새로 인라인 색상이 필요한 위젯을 만들 때 체크리스트:
1. 정말 QSS 전역 선택자(`QWidget[objectName="..."]` 등)로 처리할 수 없는지 먼저 검토한다 — 대부분의 경우는 가능하다.
2. 정말 인라인이 필요하면, 그 위젯을 `self.xxx`로 인스턴스 속성화한다(나중에 콜백에서 다시 칠하려면 참조가 필요하다).
3. `_apply_theme_colors()` 메서드를 만들어 그 안에서 `current_colors()`로 색을 다시 가져와 칠한다.
4. `__init__`에서 `register_theme_listener(self._apply_theme_colors)`로 등록한다.
5. 일시적 위젯(다이얼로그)이면 `done()`/`closeEvent`에서 `unregister_theme_listener`로 해제한다.

---

## 8. 버전 기록 (Changelog)

### v2.2.0 (2026-12-14)

#### 버그 수정 및 안정성 강화
- **공통 유틸/설정/로거 (`utils/`):** `IMAGE_EXTENSIONS` 8종 통일, 단일 패스 대소문자 무관 `get_paired_files()`, `format_file_size()` 음수·대용량 가드, `estimate_remaining_time()` `total<=0` 가드, `time.monotonic()` `RateLimiter` 전환. `settings.py`에 `_atomic_write_json`·`_deep_merge`·JSON dict 타입 검증 적용. `logger.py` `propagate=False`·핸들러 정리/`close()`·`_stats_lock` 스레드 안전 통계 복사본 반환.
- **이미지·메타데이터 (`image/`):** `file_utils.py` 경로 치환/예약·`validate_file_access('w')`·비덮어쓰기 백업 수정. `converter_engine.py` `orient_image()` 회전 후 Orientation 초기화, `CMYK`/`PA`/`LA`/`I;16` 변환, `JPG`→`JPEG` 및 `save_all=True`, 원자적 저장, 청크 풀 일시정지/중지, 동일 파일 덮어쓰기 `original_paths` 보호, WEBP 변환 시 선택적 투명 배경 흰색 합성(`webp_white_bg`) 옵션 지원. `metadata.py` `prepare_save_options()` `preserve_enabled=False` 반영 및 EXIF `41729` 비-bytes 태그 안전 제거.
- **비즈니스 로직 (`core/`):** `rename_processor.py` 2단계 임시 파일 리네임으로 순방향 이동·스왑·Windows 대소문자 전용 변경 및 2단계 롤백/공유 `.txt` 차단. `file_manager.py` `.bmp`/`.tiff` 오탐 수정 및 빈 `dest_folder` 가드. `tag_processor.py` BOM/원본 개행·이중 백슬래시 패리티·`PERSON_COUNT_TAGS` 정확 일치·부분 실패 시 undo 보존·`'오류'` 파일명 안전 처리. `search_filter.py` `NOT` 드 모르간 법칙 수정, 빈 크기/해상도 `not` 모드 통과, `both` 이동/복사 시 페어 스템 동기화. `xyz_plot_engine.py` `METHOD_CROP` `math.ceil` 검은 1px 테두리 제거, 투명 `P`/`LA` 흰 배경 합성, `row_labels_extra` 빈 인덱스 유지, 빈 그리드 `RESIZE_CUSTOM` 가드.
- **UI & 스레드 (`ui/`):** 워커 완료 시그널 `QThread.finished` 충돌 → `result_ready`로 분리, `search_filter_tab.py` 비동기 `_ActionWorker`·`eventFilter`·`RateLimiter.is_allowed()` 수정, 전 탭 재진입 가드 및 `MainWindow.closeEvent` 전 탭 `stop_workers()` 적용, `ConverterTab` 단일 확장자 해제/`JPG` 그룹 매핑/`_on_undo` 덮어쓰기 보호, `ComplexityTab._remove` 비재귀 인자 수정, `XYPlotTab` `+ 폴더 추가` bool 무시 및 테마 전환 시 커스텀 격자 라벨 보존, `ImageViewerDialog` 스크롤 줌·null `QImage`·`done()` 리스너 해제 수정.

#### 성능 최적화
- NumPy 벡터화 LSB 패킹 및 헤더 조기 슬라이싱(`image/metadata.py`)으로 비스테가노 이미지 즉시 판별.
- `ComplexityTagger.calibrate()` O(N²) → O(N) 표준편차 호이스팅, `np.bincount` 방향 히스토그램 벡터화, 단일 항목 `Pool` 우회, 비재귀 `remove_tags()` 최적화.
- `DuplicateFinder` 파일 크기 사전 필터(MD5), JPEG `draft()` 디코드, MIH(Multi-Index Hashing) dHash 가속, 역색인 태그 Jaccard, 누적 Union-Find 범위 모드 단일 패스, 반복형 경로 압축 `UnionFind`.
- `FileEntry` 지연 캐시/프리로드(`search_filter.py`), `@lru_cache` 폰트 및 2-패스 스트리밍 `build_plot` (`xyz_plot_engine.py`), UI `setUpdatesEnabled` 일괄 갱신·`QImageReader.setScaledSize`·캐시된 미리보기 픽스맵 재사용·배치 `LogWidget.lines_appended`.

#### 알고리즘 고도화
- **스테가노 PNGInfo (`metadata.py`):** 표준 column-major 15바이트 시그니처 임베딩·추출 구현 및 레거시 row-major 16바이트 NUL-패딩 읽기 폴백 유지.
- **데이터셋 분석 (`dataset_analyzer.py`, `repeat_algorithms.py`):** 로그 비율 대칭 버킷 매칭, 대칭 1.3배 종횡비 미스매치, `calculate_pooled_waste`(kohya-ss 통합 버킷 낭비율), `geomean` 기하평균 알고리즘 및 UI 버튼, `_solve` 상한 `max(2.0, factor)` 수정, 비-리프 폴더 스캔·스냅샷 `pair_count`·Windows 안전 `BatchMover` 합치기 구현.
- **복잡도 태깅 `METRIC_VERSION='v11'` (`complexity_tagger.py`):** 저명도 채도 보정 및 암부 색온도(`+12.75`) 안정화, 캡션 중간 복잡도 태그 `split_tag()`, `_METRIC_ALGO_KEYS` 캐시 매칭, `psutil` PID 기반 stale `.lock` 복구, `APP_DIR/workspace/` 고정.
- **중복 탐색 (`duplicate_finder.py`):** 연속 로그 종횡비(`<= log(1.02)`) 비교 및 투명 RGBA 흰 배경 합성 dHash.

#### UI/UX 및 디자인 시스템 개선
- **WCAG AA 대비 & QSS 마감 (`themes.py`, `theme.py`):** 라이트/다크 팔레트 가독성 상향, `[accent="true"]:disabled`·`[danger="true"]:disabled` 규칙 추가, 보조 버튼 hover 위계 정리, `QComboBox:focus`·4px `QSplitter::handle:hover`·`QStatusBar` 스타일 보완.
- **벡터 인디케이터 (`AppProxyStyle`):** 외부 에셋 없이 `QPainter`로 체크박스(✓)·트리스테이트·라디오(●)를 렌더링(`_has_app_proxy_style` 속성으로 재설정 방지).
- **반응형 레이아웃 & 상태 영속화:** 9개 탭 바 패딩 조정 및 `ComplexityTab`/`ConverterTab` 스크롤·분할로 최소 창 `960×680` 내 완전 수용, `MainWindow` 상단 `FolderSelector` 탐색기 열기 버튼·하단 `QStatusBar`(탭별 독립 경로/입력 폴더/XY표 폴더 및 `(하위폴더포함)` 실시간 반영)·창 크기/최대화/`active_tab_index` 저장·복원, 5개 스플리터 탭 비율 저장, `RenameTab`/`SingleFileTab`/`TagTab` 진행 표시바 및 주요 옵션 툴팁 추가(드래그 앤 드롭·전역 단축키는 보수적 원칙상 미적용).

#### 자동화 테스트 스위트 구축 (`tests/`)
- stdlib `unittest` 기반 테스트 5종(`test_utils.py`, `test_core_ops.py`, `test_algorithms.py`, `test_image_and_plot.py`, `test_ui_smoke.py`) 총 40개 테스트를 구축해 오프스크린 Qt 환경까지 회귀 검증을 자동화했다.

### v2.1.1 (2026-10-18)

#### 데이터셋 분석 리핏 알고리즘 개선
- `core/repeat_algorithms.py`를 추가하고 추천·최적·균등 계산을 버킷별 실제 스텝과 낭비 슬롯 기준으로 재구성했다. `DatasetAnalyzer.calculate_recommend_repeats`도 새 추천 계산으로 위임한다.
- 추천은 리핏 1 기준 스텝 중앙값의 약 ±15% 범위에서 낭비 슬롯을 줄인다. 최적은 목표 스텝의 0.5~2배 범위에서 낭비 슬롯을 줄이는 절충안으로 변경했다. 균등은 리핏 1 기준 평균 스텝에 가장 가까운 실제 스텝을 선택한다.
- 이상치 영향을 완화하는 안정형 평균 알고리즘과 UI 버튼을 추가했다. 비어 있지 않은 폴더의 이미지 수에 Tukey 상한 절단 평균을 적용하고 리핏을 기본 1~10으로 제한한다.

#### 데이터셋 분석 결과표 개선
- 낭비율 오른쪽에 기본비율과 리핏비율 열을 추가했다. 비율은 각각 원본 이미지 수와 리핏 적용 이미지 수의 전체 대비 비중을 뜻하며 CSV 내보내기에도 포함한다.
- 모든 결과표 헤더를 가운데 정렬하고 주요 열 폭을 줄여 가로 스크롤 부담을 낮췄다. 추천 리핏과 설정 리핏 폭, 세 비율 열 폭은 각각 동일하게 맞췄다.

### v2.1.0 (2026-10-14)

#### 신규 기능 — 복잡도 태깅 탭
- `ui/tabs/complexity_tab.py`와 `core/complexity_tagger.py`를 추가하고 메인 윈도우의 9번째 탭으로 등록했다. 공통 경로/사용 코어 변경을 전달하고 탭 설정도 통합 저장·복원한다.
- 밝기·채도·대비·색온도·복잡도 지표를 계산하고, 전체 데이터셋 성공 행의 백분위 기준선으로 각 값을 5단계 등급에 매핑한다. 샘플 비율 입력은 제거했으며 기준선은 항상 전체 이미지 집합을 사용한다.
- 복잡도는 NumPy/OpenCV 기반의 다중 스케일 LAB 디테일 점수다. 노이즈 억제, 방향 분포, 스케일 간 디테일 지속성, 색차 및 활성 패치 비율을 조합하며, 패치·노이즈 창은 이미지 크기에 따라 상대적으로 정한다. 핵심 호환성 버전은 `METRIC_VERSION='v9'`이다.
- 원본 해상도, 10~100% 비율 축소, 가로·세로 컷오프 설정을 제공한다. 해상도 설정은 기준선의 `metric` 메타데이터에 기록되고 캐시 호환성 검사에 쓰이며, 태그 적용 시 기준선과 설정이 다른 경우 차단한다. 원본 이미지의 해상도는 결과 CSV에 보존한다.
- 기준선 JSON과 이미지별 값 CSV를 분리 보관하며, 기존 `calibration.json`/`image_data.csv` 불러오기, 캐시 재사용, 덮어쓰기·다른 위치·숫자 추가 저장, 직접 입력·현재 시각 기준선 이름을 지원한다.
- 이미지 계산은 `SafeWorker`와 사용자 지정 프로세스 수로 수행한다. 결과 화면은 폴더/이미지 계층, 이미지 수, 폴더 평균, 미리보기, 이미지별 지표·등급·원본 해상도·상태·캡션 태깅 여부를 표시한다.
- 캡션 생성 및 완전 태깅 건너뛰기를 제공한다. 태그 삭제 기능은 `split_tag()`가 인식한 5개 복잡도 지표 태그만 제거하고 나머지 캡션을 보존한다. 기준선 계산 완료 시 처리 시간도 표시한다.
- 복잡도 계산 의존성으로 `numpy>=1.24`, `opencv-python-headless>=4.8`을 `requirements.txt`에 추가했다.

#### 태그 처리 옵션 확장
- `TagTab`에 태그 문자 정리 옵션 2종을 추가했다: 괄호 앞 백슬래시 이스케이프, 예외 문자를 포함한 태그를 건너뛰는 언더바→공백 치환.
- 줄바꿈 처리 3종(줄바꿈만 제거, `, `로 치환, 첫 줄만 유지)을 추가했다. 이 처리는 태그 파싱 전에 수행하며, 문자 정리는 기본 태그 이동/치환/추가 처리 뒤에 적용한다.
- 새 옵션은 `get_settings()`/`load_settings()`로 저장·복원하고 미리보기·실행 확인에도 포함했다. 실제 문자열 변환은 UI와 분리된 `TagProcessor.process_tags_logic()`에서 수행한다.

#### 기준선 분석 및 결과 UI 정리
- 기준선 샘플 비율을 제거하고 전체 데이터셋 기준으로 고정했다. 전체 이미지의 값을 결과 표시와 태깅에도 사용하며, 이미 유효한 캐시 행은 크기와 `mtime_ns`가 일치할 때 재사용한다.
- 경로 설정에서 하위 폴더 포함을 독립 경로 사용 앞에 배치하고, 계산 해상도 선택을 저장 경로와 태그 옵션 사이에 둔다. 선택 항목 정보 패널의 기본 높이를 늘려 세부 항목이 보이도록 조정했다.

### v2.0.0 (2026-06-20) - Major Rewrite

#### 1차 리팩토링 — Tkinter → PySide6 전환 및 구조 분리
- UI 프레임워크 전환: Tkinter → PySide6(Qt6)
  - 모든 탭을 PySide6 위젯으로 전면 재작성. 무거운 작업은 `QThread` + Signal/Slot 패턴으로 분리해 UI 블로킹을 원천 차단.
  - 모던 다크 테마와 색상·폰트·크기 상수를 `ui/constants.py`로 단일화하고 `ui/styles/theme.py`에서 QSS로 일괄 적용.
  - 버튼/입력창 크기와 폰트를 전반적으로 축소해 더 조밀하고 정보 밀도 높은 레이아웃으로 개선.
- 구조 개선: 평탄 구조 → 역할별 패키지 분리
  - `core/`(비즈니스 로직), `image/`(이미지 처리), `ui/`(화면), `utils/`(공용)로 재배치.
  - `metadata_utils.py` + `stego_utils.py` → `image/metadata.py`로 통합. `image_utils.py`는 `utils/common.py`에 흡수. `image_settings.py`는 `utils/settings.py`로 통합.
  - 최상위 폴더에는 `main.py`와 라이선스·문서 파일만 남도록 정리.
- exe 패키징 완전 대응
  - `utils/settings.py`의 `APP_DIR`이 소스 실행과 exe 실행에서 동일한 기준 경로를 계산하도록 통일.
  - 설정(`data/config/`), 로그(`data/logs/`), 실행취소(`data/undo/`), 스냅샷(`data/snapshots/`)이 모두 `data/` 한 폴더 아래로 정리되었고, 앱 시작 시 없으면 자동 생성.

#### 2차 점검 — UI 레이아웃 및 정렬 버그 수정
- 검색 및 분류 / XY표 만들기 탭 — 좌우 패널 리사이즈 가능화: 기존 `setMaximumWidth` 고정으로 스플리터 드래그가 막혀 있던 문제 해결. 중복/유사 이미지 탭도 동일하게 개선.
- 데이터셋 분석 탭 — 숫자 컬럼 정렬 버그 수정: 원본 수·버킷 종류 수·낭비율 등이 문자열 비교로 뒤섞이던 문제를 해결(이후 `NumericTreeItem`으로 공용화됨, §7.1).
- 메인 윈도우 — 상단 툴바 레이아웃 수정: 작업 폴더 입력창이 늘어날 때 "사용 코어" 설정이 잘리던 문제를 `SizePolicy.Fixed` 적용으로 해결.
- XY표 만들기 탭 — `build_preview()` 호출 오류 수정: `progress_callback` 파라미터 부재로 인한 `TypeError` 수정.

#### 3차 점검 — XY표 만들기 사양 전면 복원
- 1차 리팩토링에서 좌측 11개 설정 그룹과 우측 패널의 역할을 임의로 재구성한 회귀를 발견, 원본 v1.x 사양과 1:1로 재정렬(정렬 기준/방향 분리, 배치방향과 격자크기 분리, 셀크기와 혼합해상도 처리 분리, 제목·라벨 글자 옵션 세분화 등). §7.2 참고.
- `build_plot`의 행/열 결정 로직을 원본 알고리즘으로 복원(`grid_rows`/`grid_cols`가 폴더·이미지 개수와 무관하게 그대로 적용). §5-G 참고.
- 마우스 위치 중심 줌, 좌클릭 드래그 패닝을 미리보기 팝업에 추가(원본에 있었으나 1차 포팅 시 누락).
- 격자 입력 가능 범위(`GRID_MAX`)를 12 → 50으로 상향.

#### 4차 점검 — 원본 대비 기능 정밀 감사 (회귀 6건 발견 및 수정)
- `tag_processor.py`: CSV 기반 특수 처리(추가/치환/삭제) 로직이 완전히 빠져 있던 것을 복원(§5-C).
- `analyzer_tab.py` — 데이터셋 일괄이동: `shutil.move` 한 줄로 단순화되어 있던 것을, 이동/복사 선택·중복 처리 3종(건너뛰기/숫자추가/합치기)·리핏 적용·미리보기·진행률·캡션 동반처리를 갖춘 `_BatchMoveDialog`로 복원.
- `analyzer_tab.py` — 데이터셋 스냅샷: 비교 결과가 메시지박스 요약 한 줄로 축소되어 있던 것을, [기본]/[비교]/[차이점 분석(4서브탭)] 구조의 `_SnapshotDialog`로 복원.
- `search_filter_tab.py`: 결과 테이블 헤더 클릭 정렬이 인디케이터만 있고 실제로 동작하지 않던 버그 수정(`setSortingEnabled` 누락, §7.1).
- `search_filter_tab.py`: 독립 이미지 뷰어(줌/팬/맞춤), 처리결과 상세 로그창이 빠져 있던 것을 복원.
- `converter_tab.py`: 엔진이 참조하지 않는 메타데이터 세부 체크박스(EXIF/PNG텍스트/스테가노그래피 개별 토글)가 추가되어 있던 것을 원본 사양인 단일 체크박스로 환원.

#### 5차 점검 — 구조 개선 및 DRY 위반 정리
- `SafeWorker` 도입: 8개 탭 11개 워커 중 6개가 예외 처리 없이 `QThread.run()`을 직접 구현하고 있던 것(예외 시 UI 영구 정지 위험), `duplicate_tab.py`는 예외를 무음으로 삼키던 것을 `ui/widgets/worker_base.py`의 `SafeWorker`로 전체 통일. §7.4 참고.
- `ZoomPanLabel` / `ImageViewerDialog` 공용화: `xy_plot_tab.py`와 `search_filter_tab.py`에 거의 동일한 줌/팬 로직이 중복 구현되어 있던 것을 `ui/widgets/zoom_pan_label.py`, `ui/widgets/image_viewer.py`로 통합. `xy_plot_tab.py`의 `_XYPreviewDialog`는 이제 `ImageViewerDialog`를 상속해 저장 버튼만 추가하는 형태로 단순화.
- `NumericTreeItem` 공용화: `analyzer_tab.py`와 `search_filter_tab.py`에 중복 정의되어 있던 것을 `ui/widgets/numeric_tree_item.py`로 통합.
- UI/로직 분리 원칙 복구: `analyzer_tab.py`에 있던 순수 파일시스템 함수 5개를 `core/dataset_analyzer.py`의 `BatchMover` 클래스로 이동. §7.5 참고.
- 결과적으로 `xy_plot_tab.py` 1404→1216줄, `search_filter_tab.py` 863→654줄로 중복 제거를 통한 감소.

#### 6차 점검 — 라이트/다크 듀얼 테마 도입
- **`ui/themes.py` 신설**: 색상을 정적 상수에서 분리해 `LIGHT_THEME`/`DARK_THEME` 두 팔레트(dict)로 정의. 라이트는 눈부심을 낮춘 부드러운 크림+테라코타 톤, 다크는 차콜(그래파이트)+블루 톤으로 구성.
- **동적 색상 시스템**: `ui/constants.py`의 `COLOR_*` 정적 상수를 전부 제거하고 `current_colors()`(현재 팔레트 호출), `set_theme(name)`(전환), `get_theme_name()`으로 대체. `ui/styles/theme.py`의 `build_qss()` → `build_qss(theme)`로 변경.
- **메인 윈도우 테마 토글 버튼**: 상단 툴바에 버튼을 추가해 클릭 한 번으로 라이트/다크를 전환. 선택한 테마는 `data/config/app_settings.json`의 `theme` 키로 저장되어 재시작 후에도 유지된다. 저장된 설정이 없는 최초 실행 시 기본값은 라이트(`INITIAL_THEME_NAME`).
- **테마 전환 알림(리스너) 시스템 도입**: 인라인 `setStyleSheet()`으로 색을 직접 칠한 위젯(QScrollArea 배경, 동적 생성 셀, 캔버스 등)은 전역 QSS 재적용만으로는 갱신되지 않는 구조적 문제가 있었다(`xy_plot_tab.py`의 라벨 입력 격자에서 실제로 발견됨 — 배경색이 전혀 안 바뀌는 버그). `register_theme_listener()`/`unregister_theme_listener()`로 위젯이 자신의 갱신 콜백을 등록해두면 `set_theme()` 호출 시 자동으로 실행되도록 구조적으로 해결. `xy_plot_tab.py`, `duplicate_tab.py`, `ui/widgets/image_viewer.py` 3곳에 적용. §7.6 참고.

### v1.1.8 이전 (Tkinter 시대)
v1.1.8까지의 변경 이력은 v1.x 계열의 `DEVELOPER_GUIDE.md`(tkinter 기반, 평탄 파일 구조)를 참고하십시오. 주요 마일스톤은 다음과 같습니다.
- v1.1.8: XY표 만들기 탭 최초 추가.
- v1.1.7: 이미지 변환 — 입력 폴더에 출력, 변환 후 원본 삭제 기능 추가.
- v1.1.6: 검색 및 분류 탭 최초 추가.
- v1.1.0 ~ v1.1.5: 데이터셋 분석 탭 추가 및 버킷팅·리핏 추천·스냅샷 기능 고도화.
- v1.0.0: 최초 릴리스 (이름변경, 단일파일찾기, 태그처리, 이미지변환, 중복찾기).
