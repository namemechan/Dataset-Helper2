"""
core/rename_processor.py

이미지-텍스트 파일 쌍 일괄 이름 변경 및 실행 취소 모듈.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from utils.common import get_paired_files, format_number
from utils.settings import UNDO_DIR


_INVALID_NAME_CHARS = '<>:"/\\|?*'


def _fold(path) -> str:
    """경로 비교용 키 (대소문자/구분자 정규화)."""
    return os.path.normcase(str(path)).casefold()


def _two_phase_rollback(
    phase1: List[Tuple[Path, Path]],
    phase2: List[Tuple[Path, Path]],
    logs: List[str],
) -> None:
    """
    2단계 이동의 롤백.

    phase1: 완료된 (원본 → 임시) 이동 목록
    phase2: 완료된 (임시 → 최종) 이동 목록

    A단계: 최종 위치로 옮겨진 파일을 모두 임시 이름으로 되돌린다.
    B단계: 임시 이름의 파일을 모두 원래 위치로 되돌린다 (대상이 비어 있을 때만).
    """
    for tmp, final in reversed(phase2):
        try:
            if final.exists() and not tmp.exists():
                final.rename(tmp)
        except Exception as e:
            logs.append(f'복구 실패 {final.name}: {e}')

    for src, tmp in reversed(phase1):
        try:
            if tmp.exists() and not src.exists():
                tmp.rename(src)
        except Exception as e:
            logs.append(f'복구 실패 {tmp.name}: {e}')


class RenameProcessor:

    # ------------------------------------------------------------------
    # 검증
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_base_name(base_name: str) -> Optional[str]:
        """유효하면 공백 제거된 이름을, 유효하지 않으면 None 을 반환한다."""
        if base_name is None:
            return None
        name = str(base_name).strip()
        if not name:
            return None
        if any(ch in _INVALID_NAME_CHARS for ch in name):
            return None
        if any(ord(ch) < 32 for ch in name):
            return None
        if name.endswith(('.', ' ')):
            return None
        return name

    # ------------------------------------------------------------------
    # 실행 취소 저장 / 복구
    # ------------------------------------------------------------------

    @staticmethod
    def save_undo_info(
        folder_path: str,
        rename_history: List[Tuple[str, str, str, str]],
    ) -> None:
        """
        이름 변경 실행 취소 정보를 JSON 파일로 저장한다.

        Args:
            folder_path:    처리한 폴더 경로
            rename_history: [(원본_이미지명, 원본_텍스트명, 새_이미지명, 새_텍스트명), ...]
        """
        try:
            UNDO_DIR.mkdir(parents=True, exist_ok=True)

            now       = datetime.now()
            timestamp = now.strftime('%Y%m%d_%H%M%S_%f')

            undo_data = {
                'type':        'rename',
                'folder_path': str(Path(folder_path).resolve()),
                'timestamp':   now.isoformat(),
                'history':     rename_history,
            }

            counter   = 0
            while True:
                suffix    = '' if counter == 0 else f'_{counter}'
                undo_path = UNDO_DIR / f"undo_rename_{timestamp}{suffix}.json"
                try:
                    with undo_path.open('x', encoding='utf-8') as f:
                        json.dump(undo_data, f, ensure_ascii=False, indent=2)
                    break
                except FileExistsError:
                    counter += 1
        except Exception as e:
            print(f"실행 취소 파일 저장 실패: {e}")

    @staticmethod
    def get_latest_undo_file(
        folder_path: str,
    ) -> Optional[Tuple[Path, Dict]]:
        """
        해당 폴더에 대한 가장 최근 이름 변경 실행 취소 파일을 반환한다.

        Returns:
            (파일 경로, 데이터 딕셔너리) 또는 None
        """
        if not UNDO_DIR.exists():
            return None

        files        = sorted(UNDO_DIR.glob('undo_rename_*.json'), reverse=True)
        current_path = Path(folder_path).resolve()

        for file_path in files:
            try:
                with file_path.open('r', encoding='utf-8') as f:
                    data = json.load(f)
                recorded = data.get('folder_path', '')
                if recorded and Path(recorded).resolve() == current_path:
                    return file_path, data
            except Exception:
                continue

        return None

    @staticmethod
    def undo_rename(folder_path: str) -> Tuple[int, int, List[str]]:
        """
        이름 변경을 실행 취소한다 (2단계: 임시 이름 경유).

        Returns:
            (성공 수, 실패 수, 로그 메시지 리스트)
        """
        undo_info = RenameProcessor.get_latest_undo_file(folder_path)
        if not undo_info:
            return 0, 0, ["현재 폴더에 대한 실행 취소 내역이 없습니다."]

        undo_file_path, data = undo_info
        history = data.get('history', [])
        folder  = Path(folder_path).resolve()
        logs: List[str] = []
        total   = len(history)

        plans = []
        token = uuid.uuid4().hex
        for index, item in enumerate(history):
            orig_img, orig_txt, new_img, new_txt = item
            plans.append({
                'orig_img': folder / orig_img, 'orig_txt': folder / orig_txt,
                'new_img':  folder / new_img,  'new_txt':  folder / new_txt,
                'temp_img': folder / f'.dataset_helper_undo_{token}_{index}{Path(new_img).suffix}',
                'temp_txt': folder / f'.dataset_helper_undo_{token}_{index}{Path(new_txt).suffix}',
                'label':    new_img,
            })

        # ── 사전 검증 ───────────────────────────────────────────
        try:
            for p in plans:
                if not p['new_img'].exists() or not p['new_txt'].exists():
                    raise FileNotFoundError(f"복구할 이미지 또는 텍스트 파일이 없습니다: {p['label']}")

            source_set = {_fold(p[k]) for p in plans for k in ('new_img', 'new_txt')}
            for p in plans:
                for key in ('orig_img', 'orig_txt'):
                    target = p[key]
                    if target.exists() and _fold(target) not in source_set:
                        raise FileExistsError(f'원래 파일명이 이미 존재합니다: {target.name}')
        except Exception as e:
            logs.append(f'복구 실패: {e}')
            logs.append('복구 실패 항목이 있어 실행 취소 내역을 유지합니다.')
            return 0, total, logs

        phase1: List[Tuple[Path, Path]] = []
        phase2: List[Tuple[Path, Path]] = []
        try:
            # 1단계: 모든 현재 파일을 고유 임시 이름으로 이동
            for p in plans:
                for src_key, tmp_key in (('new_img', 'temp_img'), ('new_txt', 'temp_txt')):
                    p[src_key].rename(p[tmp_key])
                    phase1.append((p[src_key], p[tmp_key]))

            # 2단계: 임시 이름 → 원래 이름
            for p in plans:
                for tmp_key, dst_key in (('temp_img', 'orig_img'), ('temp_txt', 'orig_txt')):
                    if p[dst_key].exists():
                        raise FileExistsError(f'원래 파일명이 이미 존재합니다: {p[dst_key].name}')
                    p[tmp_key].rename(p[dst_key])
                    phase2.append((p[tmp_key], p[dst_key]))
        except Exception as e:
            _two_phase_rollback(phase1, phase2, logs)
            logs.append(f'복구 실패: {e}')
            logs.append('복구 실패 항목이 있어 실행 취소 내역을 유지합니다.')
            return 0, total, logs

        for p in plans:
            logs.append(f"복구 완료: {p['label']} → {p['orig_img'].name}")

        try:
            undo_file_path.unlink()
            logs.append(f"실행 취소 파일 삭제됨: {undo_file_path.name}")
        except Exception as e:
            logs.append(f"실행 취소 파일 삭제 실패: {e}")

        return total, 0, logs

    # ------------------------------------------------------------------
    # 이름 변경
    # ------------------------------------------------------------------

    @staticmethod
    def rename_file_pairs(
        folder_path: str,
        base_name: str,
        start_number: int,
        digit_count: int,
    ) -> Tuple[int, int, List[str]]:
        """
        폴더 내 이미지-텍스트 파일 쌍을 일괄 이름 변경한다.

        2단계 전략 (충돌 방지):
          1단계: 모든 쌍을 임시 이름로 변경
          2단계: 임시 이름을 최종 이름으로 변경

        Args:
            folder_path:  처리할 폴더 경로
            base_name:    새 파일명 기본 접두사
            start_number: 시작 번호
            digit_count:  번호 자릿수 (제로패딩)

        Returns:
            (성공 수, 실패 수, 로그 메시지 리스트)
        """
        folder = Path(folder_path)
        if not folder.exists():
            return 0, 0, ["폴더가 존재하지 않습니다."]

        base_name = RenameProcessor._validate_base_name(base_name)
        if base_name is None:
            return 0, 0, ["기본 이름에 사용할 수 없는 문자가 포함되어 있습니다."]

        paired_files = get_paired_files(folder)
        if not paired_files:
            return 0, 0, ["이름을 변경할 파일 쌍이 없습니다."]

        # 하나의 txt 를 여러 이미지가 공유하면 안전하게 이름을 바꿀 수 없다.
        seen_txt: Dict[str, Path] = {}
        for img_path, txt_path in paired_files:
            key = _fold(txt_path)
            if key in seen_txt:
                return 0, len(paired_files), [
                    f'하나의 텍스트 파일을 여러 이미지가 공유하고 있어 중단합니다: '
                    f'{txt_path.name} ({seen_txt[key].name}, {img_path.name})'
                ]
            seen_txt[key] = img_path

        plans = []
        token = uuid.uuid4().hex
        for index, (img_path, txt_path) in enumerate(paired_files):
            num_str = format_number(start_number + index, digit_count)
            new_base = f"{base_name}_{num_str}"
            plans.append({
                'orig_img': img_path, 'orig_txt': txt_path,
                'temp_img': img_path.parent / f'.dataset_helper_tmp_{token}_{index}{img_path.suffix}',
                'temp_txt': txt_path.parent / f'.dataset_helper_tmp_{token}_{index}{txt_path.suffix}',
                'final_img': img_path.parent / f'{new_base}{img_path.suffix}',
                'final_txt': txt_path.parent / f'{new_base}{txt_path.suffix}',
            })

        # 충돌 검사: 디렉터리별로 기존 파일명을 한 번만 스캔한다.
        source_keys = {_fold(p['orig_img']) for p in plans} | {_fold(p['orig_txt']) for p in plans}
        existing_by_dir: Dict[str, set] = {}

        def _existing_names(directory: Path) -> set:
            dkey = os.path.normcase(str(directory))
            if dkey not in existing_by_dir:
                try:
                    with os.scandir(directory) as it:
                        existing_by_dir[dkey] = {e.name.casefold() for e in it}
                except OSError:
                    existing_by_dir[dkey] = set()
            return existing_by_dir[dkey]

        seen_finals: set = set()
        for p in plans:
            for target in (p['final_img'], p['final_txt']):
                fkey = _fold(target)
                if fkey in seen_finals:
                    return 0, len(plans), [f'대상 파일명이 중복됩니다: {target.name}']
                seen_finals.add(fkey)
                if target.name.casefold() in _existing_names(target.parent) and fkey not in source_keys:
                    return 0, len(plans), [f'대상 파일이 이미 존재합니다: {target.name}']

        logs: List[str] = []
        phase1: List[Tuple[Path, Path]] = []
        phase2: List[Tuple[Path, Path]] = []

        try:
            # 1단계: 충돌 가능성이 거의 없는 고유 임시명으로 모든 파일을 이동한다.
            for p in plans:
                for src_key, tmp_key in (('orig_img', 'temp_img'), ('orig_txt', 'temp_txt')):
                    p[src_key].rename(p[tmp_key])
                    phase1.append((p[src_key], p[tmp_key]))

            # 2단계: 사전 검증된 최종명으로 이동한다.
            for p in plans:
                for tmp_key, dst_key in (('temp_img', 'final_img'), ('temp_txt', 'final_txt')):
                    p[tmp_key].rename(p[dst_key])
                    phase2.append((p[tmp_key], p[dst_key]))
        except Exception as e:
            _two_phase_rollback(phase1, phase2, logs)
            logs.append(f'이름 변경 실패 — 모든 가능한 파일을 원래 이름으로 복구했습니다: {e}')
            return 0, len(plans), logs

        rename_history: List[Tuple[str, str, str, str]] = []
        for p in plans:
            rename_history.append((
                p['orig_img'].name, p['orig_txt'].name,
                p['final_img'].name, p['final_txt'].name,
            ))
            logs.append(f"변경 완료: {p['orig_img'].name} → {p['final_img'].name}")

        if rename_history:
            RenameProcessor.save_undo_info(folder_path, rename_history)

        return len(plans), 0, logs

    # ------------------------------------------------------------------
    # 미리보기
    # ------------------------------------------------------------------

    @staticmethod
    def preview_rename(
        folder_path: str,
        base_name: str,
        start_number: int,
        digit_count: int,
        preview_count: int = 10,
    ) -> List[str]:
        """이름 변경 결과를 실제로 저장하지 않고 미리보기 텍스트를 생성한다."""
        folder = Path(folder_path)
        if not folder.exists():
            return ["폴더가 존재하지 않습니다."]

        base_name = RenameProcessor._validate_base_name(base_name)
        if base_name is None:
            return ["기본 이름에 사용할 수 없는 문자가 포함되어 있습니다."]

        paired_files = get_paired_files(folder)
        if not paired_files:
            return ["이름을 변경할 파일 쌍이 없습니다."]

        preview: List[str] = [
            f"총 {len(paired_files)}개의 파일 쌍이 변경됩니다.\n",
            f"미리보기 (처음 {min(preview_count, len(paired_files))}개):",
        ]

        for i, (img_path, txt_path) in enumerate(paired_files[:preview_count]):
            num_str  = format_number(start_number + i, digit_count)
            new_base = f"{base_name}_{num_str}"
            preview.append(f"\n[{i + 1}]")
            preview.append(f"  {img_path.name} → {new_base}{img_path.suffix}")
            preview.append(f"  {txt_path.name} → {new_base}{txt_path.suffix}")

        if len(paired_files) > preview_count:
            preview.append(f"\n... 외 {len(paired_files) - preview_count}개")

        return preview
