"""
image/file_utils.py

이미지 변환기에서 사용하는 파일 I/O 유틸리티.

담당:
  - 디렉터리 스캔 (특정 확장자 필터)
  - 파일 접근 권한 확인
  - 출력 파일 경로 생성 (일반 모드 / 입력폴더 출력 모드)
  - 파일 충돌 처리 (skip / overwrite / rename), 배치 내 중복 예약
  - 파일 상세 정보 조회
  - 파일 백업 생성
"""

from __future__ import annotations

import os
import re
import shutil
from typing import Any, Dict, List, Optional, Set


# ---------------------------------------------------------------------------
# 디렉터리 스캔
# ---------------------------------------------------------------------------

def scan_directory(
    directory_path: str,
    extensions: List[str],
    include_subdirs: bool = True,
) -> List[str]:
    """
    지정 디렉터리에서 특정 확장자 파일 목록을 반환한다.

    Args:
        directory_path: 검색할 루트 디렉터리
        extensions:     허용 확장자 목록 (예: ['.jpg', 'png'])
        include_subdirs: True 이면 하위 폴더도 재귀 탐색

    Returns:
        조건에 맞는 파일 경로 목록 (입력 경로 기준)
    """
    allowed = {
        f'.{str(ext).lower().lstrip(".")}'
        for ext in extensions
        if str(ext).strip()
    }
    found: List[str] = []

    try:
        if include_subdirs:
            for root, _, files in os.walk(directory_path):
                for name in files:
                    if os.path.splitext(name)[1].lower() in allowed:
                        found.append(os.path.join(root, name))
        else:
            with os.scandir(directory_path) as it:
                for entry in it:
                    try:
                        if (os.path.splitext(entry.name)[1].lower() in allowed
                                and entry.is_file()):
                            found.append(entry.path)
                    except OSError:
                        continue
    except FileNotFoundError:
        pass
    except PermissionError:
        pass

    return found


# ---------------------------------------------------------------------------
# 파일 접근 권한
# ---------------------------------------------------------------------------

def validate_file_access(file_path: str, mode: str = 'r') -> bool:
    """
    파일(또는 디렉터리)의 읽기/쓰기 권한을 확인한다.

    Args:
        file_path: 확인할 경로
        mode:      'r' (읽기) | 'w' (쓰기)

    Returns:
        권한이 있으면 True, 없거나 오류 시 False
    """
    try:
        if mode == 'r':
            return os.access(file_path, os.R_OK)
        if mode == 'w':
            if os.path.isdir(file_path):
                return os.access(file_path, os.W_OK)
            # 아직 없는 경로: 가장 가까운 기존 상위 디렉터리를 확인한다.
            current = os.path.dirname(os.path.abspath(file_path))
            while current and not os.path.exists(current):
                parent = os.path.dirname(current)
                if parent == current:
                    break
                current = parent
            return bool(current) and os.access(current, os.W_OK)
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# 파일명 정리
# ---------------------------------------------------------------------------

_ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _sanitize_filename(name: str, fallback: str) -> str:
    """
    파일명으로 쓸 수 없는 문자를 '_' 로 치환하고 경로 요소를 제거한다.
    결과가 비면 fallback 을 반환한다.
    """
    base = os.path.basename(str(name).replace('\\', '/').rstrip('/'))
    base = _ILLEGAL_CHARS.sub('_', base)
    base = base.rstrip('. ')
    return base if base else fallback


# ---------------------------------------------------------------------------
# 출력 경로 생성
# ---------------------------------------------------------------------------

def generate_output_filename(
    input_path: str,
    output_dir: str,
    target_format: str,
    naming_pattern: str = '{original_name}_converted',
) -> str:
    """
    출력 폴더가 입력 폴더와 다른 일반 모드에서 출력 파일 경로를 생성한다.

    Args:
        input_path:     원본 파일 경로
        output_dir:     출력 디렉터리
        target_format:  대상 포맷 (예: 'png', 'webp')
        naming_pattern: 파일명 패턴. {original_name} / {ext} 치환 지원.

    Returns:
        최종 출력 파일 경로 문자열
    """
    original_name = os.path.splitext(os.path.basename(input_path))[0]
    ext = target_format.lower().lstrip('.')
    fallback = f"{original_name}_converted"
    try:
        new_name = naming_pattern.format(original_name=original_name, ext=ext)
    except (KeyError, ValueError, IndexError, AttributeError):
        new_name = fallback

    safe_name = _sanitize_filename(new_name, fallback)
    return os.path.join(output_dir, f"{safe_name}.{ext}")


def generate_output_filename_to_input(
    input_path: str,
    target_format: str,
    naming_pattern: str = '{original_name}',
) -> str:
    """
    출력 폴더 = 입력 파일 폴더 모드에서 출력 파일 경로를 생성한다.
    """
    parent = os.path.dirname(input_path)
    original_name = os.path.splitext(os.path.basename(input_path))[0]
    ext = target_format.lower().lstrip('.')
    try:
        new_name = naming_pattern.format(original_name=original_name, ext=ext)
    except (KeyError, ValueError, IndexError, AttributeError):
        new_name = original_name

    safe_name = _sanitize_filename(new_name, original_name)
    return os.path.join(parent, f"{safe_name}.{ext}")


# ---------------------------------------------------------------------------
# 파일 충돌 처리
# ---------------------------------------------------------------------------

def _first_free_path(output_path: str, reserved: Optional[Set[str]] = None) -> str:
    """base_1, base_2 ... 중 디스크/예약 집합 어디에도 없는 첫 경로를 반환한다."""
    base, ext = os.path.splitext(output_path)
    counter = 1
    while True:
        candidate = f"{base}_{counter}{ext}"
        if not os.path.exists(candidate) and (
            reserved is None
            or os.path.normcase(os.path.abspath(candidate)) not in reserved
        ):
            return candidate
        counter += 1


def handle_file_conflicts(
    output_path: str,
    policy: str = 'rename',
) -> Optional[str]:
    """
    단일 파일 충돌 처리.

    Args:
        output_path: 원하는 출력 파일 경로
        policy:      'skip' | 'overwrite' | 'rename'

    Returns:
        사용할 최종 경로. policy='skip' 이고 파일이 이미 존재하면 None.
    """
    if not os.path.exists(output_path) or policy == 'overwrite':
        return output_path
    if policy == 'skip':
        return None
    return _first_free_path(output_path)


def handle_file_conflicts_for_input(
    output_path: str,
    policy: str = 'rename',
) -> Optional[str]:
    """
    출력 폴더 = 입력 폴더 모드의 충돌 처리. (handle_file_conflicts 와 동일 로직)
    """
    if not os.path.exists(output_path) or policy == 'overwrite':
        return output_path
    if policy == 'skip':
        return None
    return _first_free_path(output_path)


def reserve_output_path(
    output_path: str,
    policy: str,
    reserved: Set[str],
) -> Optional[str]:
    """
    배치 변환용 출력 경로 예약. 한 배치 안에서 두 입력이 같은 출력으로
    향하지 않도록 reserved 집합(normcase(abspath) 키)을 갱신한다.

    Args:
        output_path: 원하는 출력 경로
        policy:      'skip' | 'overwrite' | 'rename'
        reserved:    이미 예약된 경로 키 집합 (in-place 갱신)

    Returns:
        예약된 최종 경로, skip 정책으로 건너뛰어야 하면 None.
    """
    key = os.path.normcase(os.path.abspath(output_path))
    exists = os.path.exists(output_path)

    if key not in reserved and (not exists or policy == 'overwrite'):
        reserved.add(key)
        return output_path

    if policy == 'skip':
        return None

    # rename (또는 이미 예약된 경로에 대한 overwrite): 번호 붙이기
    candidate = _first_free_path(output_path, reserved)
    reserved.add(os.path.normcase(os.path.abspath(candidate)))
    return candidate


# ---------------------------------------------------------------------------
# 파일 정보 / 백업
# ---------------------------------------------------------------------------

def get_file_info(file_path: str) -> Optional[Dict[str, Any]]:
    """
    파일의 상세 정보를 딕셔너리로 반환한다.

    Returns:
        파일 정보 딕셔너리. 파일이 없으면 None.
    """
    try:
        stat = os.stat(file_path)
        return {
            'path':          file_path,
            'size':          stat.st_size,
            'created_time':  stat.st_ctime,
            'modified_time': stat.st_mtime,
            'is_readable':   os.access(file_path, os.R_OK),
            'is_writable':   os.access(file_path, os.W_OK),
        }
    except FileNotFoundError:
        return None


def create_backup(
    file_path: str,
    backup_dir: Optional[str] = None,
) -> Optional[str]:
    """
    파일 백업을 생성한다. 기존 백업은 절대 덮어쓰지 않는다
    (_1, _2 ... 번호를 붙인다).

    Args:
        file_path:  백업할 원본 파일
        backup_dir: 백업 저장 디렉터리. None 이면 원본 옆에 .bak 확장자로 저장.

    Returns:
        백업 파일 경로. 실패 시 None.
    """
    if not os.path.exists(file_path):
        return None

    try:
        if backup_dir:
            os.makedirs(backup_dir, exist_ok=True)
            backup_path = os.path.join(backup_dir, os.path.basename(file_path))
            base, ext = os.path.splitext(backup_path)
        else:
            backup_path = file_path + '.bak'
            base, ext = backup_path, ''

        counter = 0
        candidate = backup_path
        while os.path.exists(candidate):
            counter += 1
            candidate = f"{base}_{counter}{ext}"

        shutil.copy2(file_path, candidate)
        return candidate
    except Exception:
        return None
