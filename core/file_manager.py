"""
core/file_manager.py

파일 관리 모듈 — 짝 없는 단일 파일 탐색, 삭제, 이동 기능.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import List, Tuple

from utils.common import (
    IMAGE_EXTENSIONS,
    TEXT_EXTENSION,
    is_image_file,
    is_text_file,
)


class FileManager:

    @staticmethod
    def _natural_path_key(path: Path) -> tuple:
        parts = re.split(r'(\d+)', path.name.casefold())
        return tuple(int(part) if part.isdigit() else part for part in parts) + (str(path).casefold(),)

    def __init__(self, folder_path: str) -> None:
        self.folder = Path(folder_path)

    def _scan_stems(self, recursive: bool) -> Tuple[List[Path], List[Path], set, set]:
        """단일 순회로 이미지·텍스트 파일 목록과 (부모, 소문자 stem) 키 집합을 수집한다."""
        images: List[Path] = []
        texts:  List[Path] = []
        image_keys: set = set()
        text_keys:  set = set()

        def _visit(directory: str, names: List[str]) -> None:
            dir_key = os.path.normcase(directory)
            for name in names:
                ext = os.path.splitext(name)[1].lower()
                if ext in IMAGE_EXTENSIONS:
                    p = Path(directory) / name
                    images.append(p)
                    image_keys.add((dir_key, os.path.splitext(name)[0].casefold()))
                elif ext == TEXT_EXTENSION:
                    p = Path(directory) / name
                    texts.append(p)
                    text_keys.add((dir_key, os.path.splitext(name)[0].casefold()))

        if recursive:
            for dirpath, _dirs, filenames in os.walk(self.folder):
                _visit(dirpath, filenames)
        else:
            with os.scandir(self.folder) as it:
                _visit(str(self.folder), [e.name for e in it if e.is_file()])

        return images, texts, image_keys, text_keys

    # ------------------------------------------------------------------
    # 탐색
    # ------------------------------------------------------------------

    def find_single_images(self, recursive: bool = False) -> List[Path]:
        """
        짝이 없는 이미지 파일 목록을 반환한다 (대응하는 .txt 파일 없음).
        """
        if not self.folder.is_dir():
            return []

        images, _texts, _img_keys, text_keys = self._scan_stems(recursive)
        single = [
            img for img in images
            if (os.path.normcase(str(img.parent)), img.stem.casefold()) not in text_keys
        ]
        return sorted(single, key=self._natural_path_key)

    def find_single_texts(self, recursive: bool = False) -> List[Path]:
        """
        짝이 없는 텍스트 파일 목록을 반환한다 (대응하는 이미지 파일 없음).
        """
        if not self.folder.is_dir():
            return []

        _images, texts, image_keys, _txt_keys = self._scan_stems(recursive)
        single = [
            txt for txt in texts
            if (os.path.normcase(str(txt.parent)), txt.stem.casefold()) not in image_keys
        ]
        return sorted(single, key=self._natural_path_key)

    # ------------------------------------------------------------------
    # 삭제 / 이동
    # ------------------------------------------------------------------

    def delete_files(self, files: List[Path]) -> Tuple[int, int]:
        """
        파일 목록을 삭제한다.

        Returns:
            (성공 수, 실패 수)
        """
        success = fail = 0
        for f in files:
            try:
                if f.exists():
                    f.unlink()
                    success += 1
                else:
                    fail += 1
            except Exception as e:
                print(f"삭제 실패 {f.name}: {e}")
                fail += 1
        return success, fail

    def move_files(self, files: List[Path], dest_folder: str) -> Tuple[int, int]:
        """
        파일 목록을 지정 폴더로 이동한다. 대상 폴더가 없으면 생성한다.

        Returns:
            (성공 수, 실패 수)
        """
        if not dest_folder or not str(dest_folder).strip():
            return 0, len(files)

        dest = Path(dest_folder)
        try:
            dest.mkdir(parents=True, exist_ok=True)
            dest_resolved = dest.resolve()
            with os.scandir(dest) as it:
                used_names = {e.name.casefold() for e in it}
        except Exception as e:
            print(f"폴더 생성 실패: {e}")
            return 0, len(files)

        success = fail = 0
        for f in files:
            try:
                if f.exists():
                    if f.parent.resolve() == dest_resolved:
                        fail += 1
                        continue
                    candidate_name = f.name
                    counter = 1
                    while candidate_name.casefold() in used_names:
                        candidate_name = f'{f.stem}_{counter}{f.suffix}'
                        counter += 1
                    target = dest / candidate_name
                    shutil.move(str(f), str(target))
                    used_names.add(candidate_name.casefold())
                    success += 1
                else:
                    fail += 1
            except Exception as e:
                print(f"이동 실패 {f.name}: {e}")
                fail += 1
        return success, fail

    # ------------------------------------------------------------------
    # 유틸
    # ------------------------------------------------------------------

    def get_file_list_text(self, files: List[Path]) -> str:
        """파일 목록을 개행 구분 문자열로 반환한다."""
        if not files:
            return "파일이 없습니다."
        lines: List[str] = []
        base = self.folder.resolve() if self.folder.exists() else self.folder
        for f in files:
            try:
                lines.append(str(f.resolve().relative_to(base)))
            except ValueError:
                lines.append(f.name)
        return '\n'.join(lines)
