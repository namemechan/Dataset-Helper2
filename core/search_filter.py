"""
core/search_filter.py

검색 및 분류 모듈 — 데이터셋 파일을 조건별로 검색하고 처리하는 로직.
"""

from __future__ import annotations

import concurrent.futures
import os
import shutil
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image

from utils.common import IMAGE_EXTENSIONS, TEXT_EXTENSION


_UNSET = object()


# ---------------------------------------------------------------------------
# 데이터 구조
# ---------------------------------------------------------------------------

class FileEntry:
    """검색 결과의 단일 항목 (이미지 + 텍스트 쌍 또는 한쪽만). 모든 파일 속성은 지연 캐싱된다."""

    __slots__ = (
        'image_path', 'txt_path',
        '_size_bytes', '_resolution', '_tag_content', '_tag_set',
    )

    def __init__(
        self,
        image_path: Optional[Path],
        txt_path: Optional[Path],
        size_bytes: Any = _UNSET,
    ) -> None:
        self.image_path   = image_path
        self.txt_path     = txt_path
        self._size_bytes  = size_bytes
        self._resolution  = _UNSET
        self._tag_content = _UNSET
        self._tag_set     = _UNSET

    @property
    def display_name(self) -> str:
        base = self.image_path or self.txt_path
        return base.name if base else ''

    @property
    def stem(self) -> str:
        base = self.image_path or self.txt_path
        return base.stem if base else ''

    @property
    def folder(self) -> str:
        base = self.image_path or self.txt_path
        return str(base.parent) if base else ''

    @property
    def image_ext(self) -> str:
        return self.image_path.suffix.lower() if self.image_path else ''

    @property
    def file_size_bytes(self) -> int:
        if self._size_bytes is _UNSET:
            target = self.image_path or self.txt_path
            try:
                self._size_bytes = target.stat().st_size if target and target.exists() else 0
            except Exception:
                self._size_bytes = 0
        return self._size_bytes

    @property
    def file_size_kb(self) -> float:
        return round(self.file_size_bytes / 1024, 1)

    @property
    def resolution(self) -> Optional[Tuple[int, int]]:
        if self._resolution is _UNSET:
            if not self.image_path or not self.image_path.exists():
                self._resolution = None
            else:
                try:
                    with Image.open(self.image_path) as img:
                        self._resolution = img.size
                except Exception:
                    self._resolution = None
        return self._resolution

    @property
    def tag_content(self) -> str:
        if self._tag_content is _UNSET:
            if not self.txt_path or not self.txt_path.exists():
                self._tag_content = ''
            else:
                try:
                    self._tag_content = self.txt_path.read_text(encoding='utf-8-sig', errors='ignore')
                except Exception:
                    self._tag_content = ''
        return self._tag_content

    @property
    def tag_set(self) -> frozenset[str]:
        if self._tag_set is _UNSET:
            content = self.tag_content
            if not content.strip():
                self._tag_set = frozenset()
            else:
                self._tag_set = frozenset(t.strip().lower() for t in content.split(',') if t.strip())
        return self._tag_set

    @property
    def tags(self) -> List[str]:
        content = self.tag_content
        if not content.strip():
            return []
        return [t.strip().lower() for t in content.split(',') if t.strip()]

    def preload(self, load_resolution: bool = True, load_tags: bool = True) -> None:
        """필요한 메타데이터를 백그라운드에서 미리 읽어 캐싱한다."""
        _ = self.file_size_bytes
        if load_resolution:
            _ = self.resolution
        if load_tags:
            _ = self.tag_set

    def has_image(self) -> bool:
        return self.image_path is not None and self.image_path.exists()

    def has_txt(self) -> bool:
        return self.txt_path is not None and self.txt_path.exists()


# ---------------------------------------------------------------------------
# 검색 조건 매칭 함수
# ---------------------------------------------------------------------------

def _parse_tag_query(query_str: str) -> List[str]:
    return [t.strip().lower() for t in query_str.split('|') if t.strip()]


def _match_filename(entry: FileEntry, pattern: str) -> bool:
    return pattern.lower() in entry.stem.lower()


def _match_size(
    entry: FileEntry,
    min_kb: Optional[float],
    max_kb: Optional[float],
) -> bool:
    size = entry.file_size_kb
    if min_kb is not None and size < min_kb:
        return False
    if max_kb is not None and size > max_kb:
        return False
    return True


def _match_resolution(
    entry: FileEntry,
    min_w: Optional[int], max_w: Optional[int],
    min_h: Optional[int], max_h: Optional[int],
) -> bool:
    res = entry.resolution
    if res is None:
        return not any(x is not None for x in (min_w, max_w, min_h, max_h))
    w, h = res
    if min_w is not None and w < min_w: return False
    if max_w is not None and w > max_w: return False
    if min_h is not None and h < min_h: return False
    if max_h is not None and h > max_h: return False
    return True


def _match_tags(entry: FileEntry, query_tags: List[str]) -> bool:
    """OR 방식 — query_tags 중 하나라도 포함되면 True."""
    if not query_tags:
        return True
    entry_tags = entry.tag_set
    return any(qt in entry_tags for qt in query_tags)


def _match_tags_all(entry: FileEntry, query_tags: List[str]) -> bool:
    """AND 방식 — query_tags 모두 포함되면 True."""
    if not query_tags:
        return True
    entry_tags = entry.tag_set
    return all(qt in entry_tags for qt in query_tags)


# ---------------------------------------------------------------------------
# 조건 평가
# ---------------------------------------------------------------------------

def _evaluate_condition(entry: FileEntry, condition: Dict) -> bool:
    """
    단일 조건을 평가한다.
    """
    mode = condition.get('mode', 'unused')
    if mode == 'unused':
        return True

    ctype = condition.get('type')

    if ctype == 'filename':
        pattern = condition.get('pattern', '')
        if not pattern:
            return True
        matched = _match_filename(entry, pattern)

    elif ctype == 'size':
        min_kb = condition.get('min_kb')
        max_kb = condition.get('max_kb')
        if min_kb is None and max_kb is None:
            return True
        matched = _match_size(entry, min_kb, max_kb)

    elif ctype == 'resolution':
        min_w, max_w = condition.get('min_w'), condition.get('max_w')
        min_h, max_h = condition.get('min_h'), condition.get('max_h')
        if min_w is None and max_w is None and min_h is None and max_h is None:
            return True
        matched = _match_resolution(entry, min_w, max_w, min_h, max_h)

    elif ctype == 'tag':
        query_tags = _parse_tag_query(condition.get('query', ''))
        if not query_tags:
            return True
        # NOT('a | b')는 De Morgan 법칙상 'a도 b도 포함하지 않음' 즉 NOT(a OR b)여야 한다.
        matched = _match_tags(entry, query_tags) if mode in ('or', 'not') else _match_tags_all(entry, query_tags)

    else:
        return True

    return not matched if mode == 'not' else matched


def _all_conditions_unused(conditions: List[Dict]) -> bool:
    """모든 조건이 미사용 상태인지 확인한다. (참고용 헬퍼 — entry_passes_filter는 자체적으로 동일 검사를 인라인 수행한다)"""
    return all(c.get('mode', 'unused') == 'unused' for c in conditions)


def entry_passes_filter(entry: FileEntry, conditions: List[Dict]) -> bool:
    """
    조건 리스트를 평가해 항목이 필터를 통과하는지 반환한다.

    로직:
      - unused 조건은 제외.
      - AND/NOT 조건 중 하나라도 실패 → False.
      - OR 조건이 있으면 AND/NOT 모두 통과 AND OR 중 하나 이상 통과 → True.
      - 활성 조건이 OR만 있으면 OR 중 하나라도 통과 → True.
    """
    active     = [c for c in conditions if c.get('mode', 'unused') != 'unused']
    if not active:
        return True

    and_not = [c for c in active if c.get('mode') in ('and', 'not')]
    or_cond = [c for c in active if c.get('mode') == 'or']

    for cond in and_not:
        if not _evaluate_condition(entry, cond):
            return False

    if or_cond:
        return any(_evaluate_condition(entry, c) for c in or_cond)

    return True


# ---------------------------------------------------------------------------
# 스캔 및 검색
# ---------------------------------------------------------------------------

def _collect_entries(folder: Path, recursive: bool) -> List[FileEntry]:
    """단일 순회 + 대소문자 무관 매칭으로 폴더 내 FileEntry 목록을 수집한다."""
    entries: List[FileEntry] = []
    images: List[Tuple[Path, str, str, Any]] = []  # (path, dir_norm, stem_fold, size)
    txt_map: Dict[Tuple[str, str], Tuple[Path, Any]] = {}

    def _visit_dir(dirpath: str, iter_entries) -> None:
        dir_key = os.path.normcase(dirpath)
        for name, path_obj, size in iter_entries:
            ext = os.path.splitext(name)[1].lower()
            stem_fold = os.path.splitext(name)[0].casefold()
            if ext in IMAGE_EXTENSIONS:
                images.append((path_obj, dir_key, stem_fold, size))
            elif ext == TEXT_EXTENSION:
                txt_map[(dir_key, stem_fold)] = (path_obj, size)

    if recursive:
        for dirpath, _dirs, _files in os.walk(folder):
            dir_items = []
            try:
                with os.scandir(dirpath) as it:
                    for e in it:
                        try:
                            if e.is_file():
                                dir_items.append((e.name, Path(e.path), e.stat().st_size))
                        except OSError:
                            continue
            except OSError:
                continue
            _visit_dir(dirpath, dir_items)
    else:
        dir_items = []
        try:
            with os.scandir(folder) as it:
                for e in it:
                    try:
                        if e.is_file():
                            dir_items.append((e.name, Path(e.path), e.stat().st_size))
                    except OSError:
                        continue
        except OSError:
            pass
        _visit_dir(str(folder), dir_items)

    paired_txt_keys: set = set()
    for img_path, dir_key, stem_fold, size in images:
        key = (dir_key, stem_fold)
        txt_info = txt_map.get(key)
        txt_path = txt_info[0] if txt_info is not None else None
        if txt_info is not None:
            paired_txt_keys.add(key)
        entries.append(FileEntry(image_path=img_path, txt_path=txt_path, size_bytes=size))

    for key, (txt_path, size) in txt_map.items():
        if key not in paired_txt_keys:
            entries.append(FileEntry(image_path=None, txt_path=txt_path, size_bytes=size))

    return entries


def _preload_batch(
    entries: List[FileEntry],
    load_resolution: bool,
    load_tags: bool,
    num_cores: int,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    stop_event: Optional[threading.Event] = None,
) -> bool:
    """엔트리 메타데이터를 백그라운드에서 선행 로드한다. 중단 시 False 반환."""
    total = len(entries)
    if total == 0:
        return True

    if num_cores > 1 and total > 1:
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=min(num_cores, 8, total))
        cancelled = False
        try:
            futures = [ex.submit(e.preload, load_resolution, load_tags) for e in entries]
            done = 0
            for fut in concurrent.futures.as_completed(futures):
                if stop_event and stop_event.is_set():
                    cancelled = True
                    return False
                fut.result()
                done += 1
                if progress_callback:
                    progress_callback(done, total)
        finally:
            ex.shutdown(wait=not cancelled, cancel_futures=cancelled)
    else:
        for i, e in enumerate(entries):
            if stop_event and stop_event.is_set():
                return False
            e.preload(load_resolution, load_tags)
            if progress_callback:
                progress_callback(i + 1, total)

    return True


def search_files(
    folder_path: str,
    recursive: bool,
    conditions: List[Dict],
    num_cores: int = 1,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    stop_event: Optional[threading.Event] = None,
) -> List[FileEntry]:
    """
    조건에 맞는 FileEntry 목록을 반환한다.
    반환 전 UI 표시용 메타데이터까지 모두 선행 로드하여 GUI 스레드 I/O를 제거한다.
    """
    folder = Path(folder_path)
    if not folder.is_dir():
        return []

    entries = _collect_entries(folder, recursive)
    total   = len(entries)
    if total == 0:
        return []

    needs_resolution = any(
        c.get('type') == 'resolution' and c.get('mode', 'unused') != 'unused'
        for c in conditions
    )
    needs_tags = any(
        c.get('type') == 'tag' and c.get('mode', 'unused') != 'unused'
        for c in conditions
    )

    if needs_resolution or needs_tags:
        if not _preload_batch(
            entries, needs_resolution, needs_tags, num_cores,
            progress_callback=progress_callback, stop_event=stop_event,
        ):
            return []

    results: List[FileEntry] = []
    for i, entry in enumerate(entries):
        if stop_event and stop_event.is_set():
            return []
        if entry_passes_filter(entry, conditions):
            results.append(entry)
        if progress_callback and not (needs_resolution or needs_tags):
            progress_callback(i + 1, total)

    # UI 테이블 채우기가 디스크 I/O 없이 동작하도록 결과 엔트리의 표시 정보도 선행 로드
    if not _preload_batch(results, True, True, num_cores, stop_event=stop_event):
        return []

    return results


# ---------------------------------------------------------------------------
# 파일 처리 (삭제 / 이동 / 복사)
# ---------------------------------------------------------------------------

def _reserve_unique_name(filename: str, used_names: set) -> str:
    """단일 파일에 대해 used_names 와 겹치지 않는 이름을 예약하고 반환한다."""
    if filename.casefold() not in used_names:
        used_names.add(filename.casefold())
        return filename
    stem, suffix = os.path.splitext(filename)
    counter = 1
    while True:
        candidate = f"{stem}_{counter}{suffix}"
        if candidate.casefold() not in used_names:
            used_names.add(candidate.casefold())
            return candidate
        counter += 1


def _reserve_paired_stem(img_path: Path, txt_path: Optional[Path], used_names: set) -> str:
    """이미지+캡션 쌍이 동일한 새 stem 을 함께 확보하도록 예약한다."""
    orig_stem = img_path.stem
    img_ext = img_path.suffix
    candidate_stem = orig_stem
    counter = 0
    while True:
        img_name = f"{candidate_stem}{img_ext}"
        txt_name = f"{candidate_stem}{TEXT_EXTENSION}" if txt_path else None
        img_clash = img_name.casefold() in used_names
        txt_clash = txt_name is not None and txt_name.casefold() in used_names
        if not img_clash and not txt_clash:
            used_names.add(img_name.casefold())
            if txt_name is not None:
                used_names.add(txt_name.casefold())
            return candidate_stem
        counter += 1
        candidate_stem = f"{orig_stem}_{counter}"


def _resolve_conflict_path(dest_path: Path) -> Path:
    """대상 경로가 이미 존재하면 _{n} 접미사를 붙여 고유한 경로를 반환한다."""
    if not dest_path.exists():
        return dest_path
    stem, suffix, parent = dest_path.stem, dest_path.suffix, dest_path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def _get_target_files(entry: FileEntry, target_type: str) -> List[Path]:
    """target_type 에 따라 처리할 파일 경로 목록을 반환한다."""
    files: List[Path] = []
    if target_type in ('both', 'image') and entry.has_image():
        files.append(entry.image_path)
    if target_type in ('both', 'txt') and entry.has_txt():
        files.append(entry.txt_path)
    return files


def process_entries(
    entries: List[FileEntry],
    action: str,
    target_type: str,
    dest_folder: str = '',
) -> Tuple[int, int, List[str]]:
    """
    선택된 항목들에 지정한 액션을 수행한다.
    """
    success = fail = 0
    logs: List[str] = []

    if action in ('move', 'copy') and (not dest_folder or not str(dest_folder).strip()):
        return 0, len(entries), ['[실패] 대상 폴더가 지정되지 않았습니다.']

    dest_dir: Optional[Path] = None
    dest_resolved: Optional[Path] = None
    used_names: set = set()
    if action in ('move', 'copy'):
        dest_dir = Path(dest_folder)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_resolved = dest_dir.resolve()
        with os.scandir(dest_dir) as it:
            used_names = {e.name.casefold() for e in it}

    handled_sources: set = set()

    def _source_key(p: Path) -> str:
        return os.path.normcase(str(p.resolve()))

    for entry in entries:
        files = _get_target_files(entry, target_type)
        if not files:
            logs.append(f"[건너뜀] 처리 대상 없음: {entry.display_name}")
            continue

        # both + 쌍이 모두 있으면 하나의 공통 stem으로 충돌을 해소해 페어 분리를 막는다.
        if (
            action in ('move', 'copy')
            and target_type == 'both'
            and len(files) == 2
            and entry.image_path is not None
            and entry.txt_path is not None
        ):
            img_p, txt_p = entry.image_path, entry.txt_path
            img_key, txt_key = _source_key(img_p), _source_key(txt_p)
            if img_key in handled_sources:
                logs.append(f"[건너뜀] 이미 처리됨: {img_p.name}")
                continue
            if action == 'move' and img_p.parent.resolve() == dest_resolved:
                logs.append(f"[건너뜀] 같은 폴더: {img_p.name}")
                continue

            txt_already_handled = txt_key in handled_sources
            active_txt = None if txt_already_handled else txt_p
            shared_stem = _reserve_paired_stem(img_p, active_txt, used_names)

            targets = [(img_p, dest_dir / f"{shared_stem}{img_p.suffix}")]
            if active_txt is not None:
                targets.append((active_txt, dest_dir / f"{shared_stem}{TEXT_EXTENSION}"))
            else:
                logs.append(f"[건너뜀] 이미 처리됨: {txt_p.name}")

            for src_p, dst_p in targets:
                try:
                    if action == 'move':
                        shutil.move(str(src_p), str(dst_p))
                        label = '[이동]'
                    else:
                        shutil.copy2(str(src_p), str(dst_p))
                        label = '[복사]'
                    handled_sources.add(_source_key(src_p))
                    suffix = f" → {dst_p.name}" if dst_p.name != src_p.name else ''
                    logs.append(f"{label} {src_p.name}{suffix}")
                    success += 1
                except Exception as e:
                    logs.append(f"[실패] {src_p.name}: {e}")
                    fail += 1
            continue

        for fpath in files:
            fkey = _source_key(fpath)
            if fkey in handled_sources:
                logs.append(f"[건너뜀] 이미 처리됨: {fpath.name}")
                continue
            try:
                if action == 'delete':
                    fpath.unlink()
                    handled_sources.add(fkey)
                    logs.append(f"[삭제] {fpath.name}")
                    success += 1

                elif action in ('move', 'copy'):
                    if action == 'move' and fpath.parent.resolve() == dest_resolved:
                        logs.append(f"[건너뜀] 같은 폴더: {fpath.name}")
                        continue
                    unique_name = _reserve_unique_name(fpath.name, used_names)
                    dest = dest_dir / unique_name
                    if action == 'move':
                        shutil.move(str(fpath), str(dest))
                        label = '[이동]'
                    else:
                        shutil.copy2(str(fpath), str(dest))
                        label = '[복사]'
                    handled_sources.add(fkey)
                    suffix = f" → {dest.name}" if dest.name != fpath.name else ''
                    logs.append(f"{label} {fpath.name}{suffix}")
                    success += 1

            except Exception as e:
                logs.append(f"[실패] {fpath.name}: {e}")
                fail += 1

    return success, fail, logs


def get_orphan_warning(entries: List[FileEntry], target_type: str) -> List[str]:
    """
    처리 후 짝을 잃게 될 파일 경로 목록을 반환한다 (사용자 경고용).
    target_type == 'both' 이면 항상 빈 리스트.
    """
    if target_type == 'both':
        return []
    orphans: List[str] = []
    for entry in entries:
        if target_type == 'image' and entry.has_image() and entry.has_txt():
            orphans.append(str(entry.txt_path))
        elif target_type == 'txt' and entry.has_txt() and entry.has_image():
            orphans.append(str(entry.image_path))
    return orphans
