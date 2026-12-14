"""
core/dataset_analyzer.py

데이터셋 분석 및 스냅샷 모듈.

담당:
  DatasetAnalyzer  — 버킷 계산, 폴더 분석, 리핏 추천, 낭비율 계산
  DatasetSnapshot  — 데이터셋 현황 수집·저장·불러오기·비교
"""

from __future__ import annotations

import datetime
import json
import math
import os
import re
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PIL import Image

from utils.common import (
    IMAGE_EXTENSIONS,
    TEXT_EXTENSION,
    is_image_file,
    process_with_multicore,
)
from utils.settings import DATA_DIR

# 대용량 이미지 처리 시 경고 방지
Image.MAX_IMAGE_PIXELS = None


# ---------------------------------------------------------------------------
# DatasetAnalyzer
# ---------------------------------------------------------------------------

class DatasetAnalyzer:
    """버킷 생성, 폴더 분석, 리핏 추천, 낭비율 계산 담당."""

    # 버킷 설정 기본값 (UI에서 변경 가능)
    DEFAULT_STEPS: int = 64
    DEFAULT_MIN:   int = 256
    DEFAULT_MAX:   int = 2048

    # ------------------------------------------------------------------
    # 버킷 계산
    # ------------------------------------------------------------------

    @staticmethod
    def _best_bucket_index(orig_ar: float, bucket_ars: List[float]) -> int:
        """kohya-ss 기준: 로그 종횡비 차이 |log(orig_ar / b_ar)| 를 최소화하는 버킷 인덱스."""
        best_idx = 0
        best_err = float('inf')
        for idx, b_ar in enumerate(bucket_ars):
            err = abs(math.log(orig_ar / b_ar))
            if err < best_err:
                best_err = err
                best_idx = idx
        return best_idx

    @staticmethod
    def _is_ar_mismatch(orig_ar: float, b_ar: float, threshold: float = 1.3) -> bool:
        """가로/세로 대칭 비율 오차가 threshold(기본 1.3배)를 넘는지 확인한다."""
        return max(orig_ar / b_ar, b_ar / orig_ar) > threshold

    @staticmethod
    def make_buckets(
        target_res: int,
        min_res:    int,
        max_res:    int,
        steps:      int,
    ) -> List[Tuple[int, int]]:
        """
        kohya-ss (sd-scripts) 스타일 정밀 버킷 목록 생성.

        target_res² 면적을 유지할 수 있는 유효한 해상도 조합만 생성한다.
        """
        steps = max(1, int(steps))
        min_res = max(1, int(min_res))
        max_res = max(min_res, int(max_res))
        target_res = max(1, int(target_res))

        target_area = target_res * target_res
        buckets: set = {(target_res, target_res)}

        for w in range(min_res, max_res + 1, steps):
            h = (target_area // w // steps) * steps
            if min_res <= h <= max_res:
                buckets.add((w, h))
                buckets.add((h, w))

        return sorted(buckets, key=lambda x: x[0] / x[1])

    @staticmethod
    def get_bucket_size(
        width:      int,
        height:     int,
        steps:      int = 64,
        min_res:    int = 256,
        max_res:    int = 2048,
        target_res: int = 1024,
    ) -> Tuple[int, int]:
        """이미지 해상도에 가장 가까운 로그 비율의 버킷을 반환한다."""
        if width <= 0 or height <= 0:
            return (max(1, int(target_res)), max(1, int(target_res)))
        buckets    = DatasetAnalyzer.make_buckets(target_res, min_res, max_res, steps)
        bucket_ars = [bw / bh for bw, bh in buckets]
        idx        = DatasetAnalyzer._best_bucket_index(width / height, bucket_ars)
        return buckets[idx]

    @staticmethod
    def rebucketize_with_mismatches(
        dims:        List[Tuple[int, int]],
        steps:       int,
        min_res:     int,
        max_res:     int,
        target_res:  int = 1024,
        folder_path: str = '',
        image_names: Optional[List[str]] = None,
    ) -> Tuple[Dict[str, int], List[Dict]]:
        """이미지 해상도 리스트로 버킷 분포와 종횡비 미스매치 목록을 함께 계산한다."""
        new_buckets: Dict[str, int] = defaultdict(int)
        mismatches: List[Dict]      = []
        bucket_list = DatasetAnalyzer.make_buckets(target_res, min_res, max_res, steps)
        bucket_ars  = [bw / bh for bw, bh in bucket_list]

        for i, (w, h) in enumerate(dims):
            if w <= 0 or h <= 0:
                continue
            orig_ar  = w / h
            best_idx = DatasetAnalyzer._best_bucket_index(orig_ar, bucket_ars)
            bw, bh   = bucket_list[best_idx]
            b_ar     = bucket_ars[best_idx]
            new_buckets[f"{bw}x{bh}"] += 1
            if DatasetAnalyzer._is_ar_mismatch(orig_ar, b_ar):
                fname = image_names[i] if (image_names and i < len(image_names)) else '(계산 갱신됨)'
                mismatches.append({
                    'file_name':   fname,
                    'resolution':  f"{w}x{h}",
                    'orig_ar':     round(orig_ar, 3),
                    'bucket_ar':   round(b_ar, 3),
                    'bucket_res':  f"{bw}x{bh}",
                    'folder_path': folder_path,
                })

        return dict(new_buckets), mismatches

    @staticmethod
    def rebucketize(
        dims:       List[Tuple[int, int]],
        steps:      int,
        min_res:    int,
        max_res:    int,
        target_res: int = 1024,
    ) -> Dict[str, int]:
        """이미지 해상도 리스트를 새로운 설정으로 버킷 분포를 다시 계산한다."""
        buckets, _ = DatasetAnalyzer.rebucketize_with_mismatches(
            dims, steps, min_res, max_res, target_res,
        )
        return buckets

    # ------------------------------------------------------------------
    # 폴더 분석 워커
    # ------------------------------------------------------------------

    @staticmethod
    def analyze_folder_worker(folder_info: Dict) -> Dict:
        """단일 폴더를 분석하는 멀티코어 워커 함수."""
        path             = folder_info['path']
        include_untagged = folder_info['include_untagged']
        steps            = folder_info.get('bucket_steps',  64)
        min_res          = folder_info.get('bucket_min',   256)
        max_res          = folder_info.get('bucket_max',  2048)
        target_res       = folder_info.get('target_res',  1024)

        bucket_list = DatasetAnalyzer.make_buckets(target_res, min_res, max_res, steps)
        bucket_ars  = [bw / bh for bw, bh in bucket_list]

        images_in_folder: List[Path]            = []
        image_names:      List[str]             = []
        buckets:          Dict[str, int]        = defaultdict(int)
        image_dims:       List[Tuple[int, int]] = []
        mismatches:       List[Dict]            = []

        try:
            for entry in os.scandir(path):
                if not entry.is_file():
                    continue
                file_path = Path(entry.path)
                if not is_image_file(file_path):
                    continue
                if not include_untagged and not file_path.with_suffix(TEXT_EXTENSION).exists():
                    continue
                try:
                    with Image.open(file_path) as img:
                        w, h = img.size
                    if w <= 0 or h <= 0:
                        continue

                    image_dims.append((w, h))
                    image_names.append(file_path.name)
                    orig_ar  = w / h
                    best_idx = DatasetAnalyzer._best_bucket_index(orig_ar, bucket_ars)
                    bw, bh   = bucket_list[best_idx]
                    b_ar     = bucket_ars[best_idx]

                    # 종횡비 미스매치 감지 (대칭 비율 1.3배 초과)
                    if DatasetAnalyzer._is_ar_mismatch(orig_ar, b_ar):
                        mismatches.append({
                            'file_name':   file_path.name,
                            'resolution':  f"{w}x{h}",
                            'orig_ar':     round(orig_ar, 3),
                            'bucket_ar':   round(b_ar, 3),
                            'bucket_res':  f"{bw}x{bh}",
                            'folder_path': str(path),
                        })

                    buckets[f"{bw}x{bh}"] += 1
                    images_in_folder.append(file_path)
                except Exception:
                    continue
        except Exception as e:
            print(f"폴더 분석 오류 ({path}): {e}")

        return {
            'folder_name': path.name,
            'folder_path': str(path),
            'count':       len(images_in_folder),
            'buckets':     dict(buckets),
            'image_dims':  image_dims,
            'image_names': image_names,
            'mismatches':  mismatches,
        }

    @staticmethod
    def scan_directories(
        root_path:        str,
        recursive:        bool,
        include_empty:    bool,
        include_untagged: bool,
        num_cores:        int        = 1,
        bucket_settings:  Optional[Dict] = None,
    ) -> List[Dict]:
        """루트 경로 아래의 폴더들을 분석해 결과 목록을 반환한다."""
        root = Path(root_path)
        if not root.is_dir():
            return []

        def is_leaf_dir(p: Path) -> bool:
            try:
                return not any(e.is_dir() for e in os.scandir(p))
            except Exception:
                return True

        target_folders: List[Path] = [root]
        if recursive:
            for p in root.rglob('*'):
                if p.is_dir():
                    target_folders.append(p)
        elif include_empty:
            for p in root.iterdir():
                if p.is_dir() and is_leaf_dir(p):
                    target_folders.append(p)

        target_folders = sorted(set(target_folders))

        worker_input = [
            {'path': p, 'include_untagged': include_untagged, **(bucket_settings or {})}
            for p in target_folders
        ]

        results = process_with_multicore(
            DatasetAnalyzer.analyze_folder_worker,
            worker_input,
            num_cores,
        )

        if include_empty:
            results = [
                r for r in results
                if r['count'] > 0 or is_leaf_dir(Path(r['folder_path']))
            ]
        else:
            results = [r for r in results if r['count'] > 0]

        return results

    # ------------------------------------------------------------------
    # 리핏 추천 / 낭비율 계산
    # ------------------------------------------------------------------

    @staticmethod
    def calculate_recommend_repeats(
        folders:     List[Dict],
        batch_total: int,
    ) -> List[int]:
        """Delegate to the analyzer's current step-balanced repeat recommendation."""
        from core.repeat_algorithms import calculate_recommend_repeats

        return calculate_recommend_repeats(folders, batch_total)

    @staticmethod
    def calculate_waste(
        count_per_bucket: Dict[str, int],
        repeat:           int,
        batch_total:      int,
    ) -> Tuple[int, float, int]:
        """
        낭비 슬롯 수, 낭비율(%), 총 스텝 수를 계산한다.

        Returns:
            (waste_slots, waste_rate, total_steps)
        """
        if batch_total <= 0:
            return 0, 0.0, 0

        total_slots = 0
        waste_slots = 0
        total_steps = 0

        for count in count_per_bucket.values():
            if count <= 0:
                continue
            bucket_total = count * repeat
            remainder    = bucket_total % batch_total
            steps        = (bucket_total + batch_total - 1) // batch_total
            total_steps += steps
            if remainder > 0:
                waste_slots += batch_total - remainder
            total_slots += steps * batch_total

        waste_rate = (waste_slots / total_slots * 100) if total_slots > 0 else 0.0
        return waste_slots, waste_rate, total_steps

    @staticmethod
    def calculate_pooled_waste(
        folders:     List[Dict],
        batch_total: int,
    ) -> Tuple[int, float, int]:
        """
        실제 kohya-ss 학습기와 같이 모든 폴더의 버킷을 통합(pool)했을 때의
        총 낭비 슬롯 수, 낭비율(%), 총 스텝 수를 계산한다.
        """
        if batch_total <= 0 or not folders:
            return 0, 0.0, 0

        pooled: Dict[str, int] = defaultdict(int)
        for folder in folders:
            rep = max(0, int(folder.get('repeat', 1)))
            if rep == 0:
                continue
            for bucket_key, count in folder.get('buckets', {}).items():
                if count > 0:
                    pooled[bucket_key] += count * rep

        return DatasetAnalyzer.calculate_waste(pooled, 1, batch_total)

    @staticmethod
    def calculate_theoretical_steps(
        count:       int,
        repeat:      int,
        batch_total: int,
    ) -> float:
        """단순 공식: (데이터 수 × 리핏) / 배치."""
        if batch_total == 0:
            return 0.0
        return (count * repeat) / batch_total


# ---------------------------------------------------------------------------
# DatasetSnapshot
# ---------------------------------------------------------------------------

class DatasetSnapshot:
    """데이터셋 스냅샷 수집·저장·불러오기·비교 기능을 담당하는 정적 유틸리티 클래스."""

    FORMAT_VERSION: str = '1.0'

    # 지원 이미지 확장자 (공용 상수와 통일)
    _IMAGE_EXTS: frozenset[str] = IMAGE_EXTENSIONS

    # ------------------------------------------------------------------
    # 경로 헬퍼
    # ------------------------------------------------------------------

    @staticmethod
    def get_snapshot_dir() -> Path:
        """
        스냅샷 저장 폴더 경로를 반환한다.
        utils.settings.DATA_DIR 기준으로 통일 (exe 패키징 자동 대응).
        """
        return DATA_DIR / 'snapshots'

    # ------------------------------------------------------------------
    # 포맷 유틸
    # ------------------------------------------------------------------

    @staticmethod
    def format_size(size_bytes: int) -> str:
        """바이트 수를 사람이 읽기 쉬운 단위로 변환한다."""
        if size_bytes == 0:
            return '0 B'
        val = float(size_bytes)
        for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
            if val < 1024.0:
                return f"{val:.1f} {unit}"
            val /= 1024.0
        return f"{val:.1f} PB"

    @staticmethod
    def _is_image(path: Path) -> bool:
        return path.suffix.lower() in DatasetSnapshot._IMAGE_EXTS

    @staticmethod
    def _is_leaf(p: Path) -> bool:
        try:
            return not any(x.is_dir() for x in p.iterdir())
        except Exception:
            return True

    # ------------------------------------------------------------------
    # 데이터 수집
    # ------------------------------------------------------------------

    @staticmethod
    def collect(root_path: str) -> Optional[dict]:
        """
        지정된 루트 폴더의 구조와 데이터셋 현황을 수집한다.

        Returns:
            메타데이터 딕셔너리 (save() 에 바로 전달 가능). 경로 오류 시 None.
        """
        root = Path(root_path)
        if not root.exists():
            return None

        leaf_folders: List[dict] = []

        def scan_dir(p: Path) -> None:
            images: List[str] = []
            txt_stems: Set[str] = set()
            size    = 0
            subdirs: List[Path] = []
            try:
                for f in sorted(p.iterdir()):
                    if f.is_dir():
                        subdirs.append(f)
                    elif f.is_file():
                        try:
                            size += f.stat().st_size
                        except OSError:
                            pass
                        if DatasetSnapshot._is_image(f):
                            images.append(f.stem.casefold())
                        elif f.suffix.lower() == TEXT_EXTENSION:
                            txt_stems.add(f.stem.casefold())
            except Exception:
                pass

            pairs = sum(1 for stem in images if stem in txt_stems)
            is_leaf = not subdirs
            if is_leaf or images or size > 0:
                try:
                    rel = str(p.relative_to(root))
                except ValueError:
                    rel = p.name
                display_path = root.name if rel == '.' else rel

                leaf_folders.append({
                    'rel_path':    display_path,
                    'name':        p.name,
                    'image_count': len(images),
                    'pair_count':  pairs,
                    'unpaired':    len(images) - pairs,
                    'size_bytes':  size,
                })

            for child in subdirs:
                scan_dir(child)

        scan_dir(root)

        def build_tree(p: Path) -> dict:
            node: dict = {'name': p.name, 'children': []}
            try:
                for child in sorted(p.iterdir()):
                    if child.is_dir():
                        node['children'].append(build_tree(child))
            except Exception:
                pass
            return node

        total_images = sum(f['image_count'] for f in leaf_folders)
        total_pairs  = sum(f['pair_count']  for f in leaf_folders)
        total_size   = sum(f['size_bytes']  for f in leaf_folders)

        return {
            'format_version':    DatasetSnapshot.FORMAT_VERSION,
            'name':              '',
            'created_at':        datetime.datetime.now().isoformat(),
            'root_path':         str(root),
            'root_name':         root.name,
            'memo':              '',
            'total_images':      total_images,
            'total_pairs':       total_pairs,
            'total_unpaired':    total_images - total_pairs,
            'total_size_bytes':  total_size,
            'leaf_folder_count': len(leaf_folders),
            'leaf_folders':      leaf_folders,
            'folder_tree':       build_tree(root),
        }

    # ------------------------------------------------------------------
    # 저장 / 불러오기
    # ------------------------------------------------------------------

    @staticmethod
    def save(data: dict, name: str, memo: str = '') -> Path:
        """
        스냅샷 데이터를 JSON 파일로 저장한다.

        Returns:
            저장된 파일의 Path
        """
        snapshot_dir = DatasetSnapshot.get_snapshot_dir()
        snapshot_dir.mkdir(parents=True, exist_ok=True)

        data         = {**data, 'name': name, 'memo': memo}
        safe_name    = ''.join(
            c if (c.isalnum() or c in ('-', '_', ' ')) else '_'
            for c in name
        ).strip().replace(' ', '_') or 'snapshot'

        ts       = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        filepath = snapshot_dir / f"{safe_name}_{ts}.json"

        counter = 1
        while filepath.exists():
            filepath = snapshot_dir / f"{safe_name}_{ts}_{counter}.json"
            counter += 1

        with filepath.open('w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        return filepath

    @staticmethod
    def load(filepath: str) -> dict:
        """JSON 스냅샷 파일을 딕셔너리로 불러온다."""
        with open(filepath, 'r', encoding='utf-8') as f:
            return json.load(f)

    @staticmethod
    def list_snapshots() -> List[Tuple[str, str]]:
        """
        저장된 스냅샷 목록을 최신순으로 반환한다.

        Returns:
            [(표시 이름, 절대 파일 경로), ...]
        """
        snapshot_dir = DatasetSnapshot.get_snapshot_dir()
        if not snapshot_dir.exists():
            return []

        result: List[Tuple[str, str]] = []
        for f in sorted(snapshot_dir.glob('*.json'), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                with f.open('r', encoding='utf-8') as fp:
                    meta    = json.load(fp)
                dt_str  = meta.get('created_at', '')[:16].replace('T', ' ')
                display = f"[{dt_str}]  {meta.get('name', f.stem)}"
                result.append((display, str(f)))
            except Exception:
                result.append((f.stem, str(f)))

        return result

    # ------------------------------------------------------------------
    # 비교
    # ------------------------------------------------------------------

    @staticmethod
    def compare(base: dict, comp: dict) -> dict:
        """
        두 스냅샷을 비교해 차이점 딕셔너리를 반환한다.

        비교 전략:
          1. rel_path 완전 일치 → 정확 매칭
          2. 폴더 이름 일치 → 퍼지 매칭 (경로 변경 감지)
          3. 나머지 → 추가/삭제 처리

        Returns:
            {'added', 'removed', 'changed', 'fuzzy_matched', 'unchanged_count', 'summary'}
        """
        base_map: Dict[str, dict] = {f['rel_path']: f for f in base.get('leaf_folders', [])}
        comp_map: Dict[str, dict] = {f['rel_path']: f for f in comp.get('leaf_folders', [])}

        base_keys    = set(base_map)
        comp_keys    = set(comp_map)
        exact_common = base_keys & comp_keys
        base_only    = base_keys - comp_keys
        comp_only    = comp_keys - base_keys

        # 퍼지 매칭 (폴더 이름 기준)
        comp_name_map: Dict[str, List[str]] = defaultdict(list)
        for ck in comp_only:
            comp_name_map[comp_map[ck]['name']].append(ck)

        fuzzy_matched: List[dict] = []
        matched_base:  Set[str]   = set()
        matched_comp:  Set[str]   = set()

        for bk in sorted(base_only):
            bname      = base_map[bk]['name']
            candidates = [ck for ck in comp_name_map.get(bname, []) if ck not in matched_comp]
            if candidates:
                ck = candidates[0]
                b, c = base_map[bk], comp_map[ck]
                fuzzy_matched.append({
                    'base_path':    bk,
                    'comp_path':    ck,
                    'base':         b,
                    'comp':         c,
                    'delta_images': c['image_count'] - b['image_count'],
                    'delta_pairs':  c['pair_count']  - b['pair_count'],
                    'delta_size':   c['size_bytes']  - b['size_bytes'],
                })
                matched_base.add(bk)
                matched_comp.add(ck)

        removed = [{'path': k, **base_map[k]} for k in base_only if k not in matched_base]
        added   = [{'path': k, **comp_map[k]} for k in comp_only if k not in matched_comp]

        changed:         List[dict] = []
        unchanged_count: int        = 0
        for k in exact_common:
            b, c = base_map[k], comp_map[k]
            if (b['image_count'] != c['image_count']
                    or b['pair_count'] != c['pair_count']
                    or b['size_bytes'] != c['size_bytes']):
                changed.append({
                    'path':         k,
                    'base':         b,
                    'comp':         c,
                    'delta_images': c['image_count'] - b['image_count'],
                    'delta_pairs':  c['pair_count']  - b['pair_count'],
                    'delta_size':   c['size_bytes']  - b['size_bytes'],
                })
            else:
                unchanged_count += 1

        b_img  = base.get('total_images',     0)
        c_img  = comp.get('total_images',     0)
        b_pair = base.get('total_pairs',      0)
        c_pair = comp.get('total_pairs',      0)
        b_sz   = base.get('total_size_bytes', 0)
        c_sz   = comp.get('total_size_bytes', 0)

        d_img  = c_img  - b_img
        d_pair = c_pair - b_pair
        d_sz   = c_sz   - b_sz

        return {
            'added':           added,
            'removed':         removed,
            'changed':         changed,
            'fuzzy_matched':   fuzzy_matched,
            'unchanged_count': unchanged_count,
            'summary': {
                'delta_images':    d_img,
                'delta_pairs':     d_pair,
                'delta_size':      d_sz,
                'rate_images':     (d_img / b_img * 100) if b_img > 0 else 0.0,
                'rate_size':       (d_sz  / b_sz  * 100) if b_sz  > 0 else 0.0,
                'added_count':     len(added),
                'removed_count':   len(removed),
                'changed_count':   len(changed),
                'fuzzy_count':     len(fuzzy_matched),
                'unchanged_count': unchanged_count,
            },
        }


# ---------------------------------------------------------------------------
# BatchMover — 데이터셋 폴더 일괄 이동/복사
# ---------------------------------------------------------------------------

def format_size_generic(n: float) -> str:
    """범용 바이트 수 → 사람이 읽기 쉬운 단위 변환. (DatasetSnapshot.format_size와 별개로,
    소수점 표시 자릿수가 다른 호출부(BatchMover)를 위해 별도 함수로 둔다.)"""
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


class BatchMover:
    """
    데이터셋 폴더를 다른 위치로 일괄 이동/복사하는 로직.

    UI(ui/tabs/analyzer_tab.py의 _BatchMoveDialog)는 이 클래스의 정적 메서드를
    호출하기만 하고, 실제 파일시스템 조작은 여기서 전담한다.
    """

    @staticmethod
    def folder_size(path: str) -> int:
        """폴더 내 전체 파일 용량(bytes)을 합산한다."""
        total = 0
        for dirpath, _, filenames in os.walk(path):
            for f in filenames:
                fp = os.path.join(dirpath, f)
                try:
                    total += os.path.getsize(fp)
                except OSError:
                    pass
        return total

    @staticmethod
    def count_files(path: str) -> int:
        """폴더 내 전체 파일 수를 센다."""
        total = 0
        for _, _, files in os.walk(path):
            total += len(files)
        return total

    @staticmethod
    def _allocate_shared_stem(
        base_stem: str,
        ext: str,
        has_txt: bool,
        used_names: Set[str],
    ) -> str:
        """
        충돌 시 _000001 스타일의 고유 stem 을 메모리 내 used_names 에서 계산해 예약한다.
        이미지와 .txt 캡션 쌍이 모두 겹치지 않는 번호를 반환한다.
        """
        m = re.match(r'^(.+?)(_\d{6})$', base_stem)
        stem_root = m.group(1) if m else base_stem

        max_existing = 0
        for name_fold in used_names:
            fn, _fe = os.path.splitext(name_fold)
            mm = re.match(r'^(.+?)(_\d{6})$', fn)
            if mm and mm.group(1) == stem_root.casefold():
                num = int(mm.group(2)[1:])
                if num > max_existing:
                    max_existing = num

        num = max_existing + 1
        while True:
            cand = f"{stem_root}_{num:06d}"
            img_name = f"{cand}{ext}".casefold()
            txt_name = f"{cand}.txt".casefold()
            if img_name not in used_names and (not has_txt or txt_name not in used_names):
                used_names.add(img_name)
                if has_txt:
                    used_names.add(txt_name)
                return cand
            num += 1

    @staticmethod
    def _resolve_file_conflict(
        src_file: str,
        dest_file: str,
        tgt_dir: str,
        op: str,
        used_names: Optional[Set[str]] = None,
    ) -> tuple[str, str]:
        """
        이름이 겹치는 파일을 _000001 스타일 번호로 증가시켜 배치한다.
        같은 stem의 .txt 캡션 파일도 함께 처리한다.
        """
        del dest_file
        if used_names is None:
            used_names = {e.name.casefold() for e in os.scandir(tgt_dir)}

        stem, ext = os.path.splitext(os.path.basename(src_file))
        src_dir = os.path.dirname(src_file)
        src_txt = os.path.join(src_dir, f"{stem}.txt")
        if not os.path.isfile(src_txt):
            # 대소문자 다른 .TXT 확인 (Windows 외/일관성)
            src_txt = ''
            for f in os.listdir(src_dir):
                fn, fe = os.path.splitext(f)
                if fn.casefold() == stem.casefold() and fe.lower() == '.txt':
                    cand_txt = os.path.join(src_dir, f)
                    if os.path.isfile(cand_txt):
                        src_txt = cand_txt
                        break

        has_txt = bool(src_txt) and os.path.normcase(src_txt) != os.path.normcase(src_file)
        new_stem = BatchMover._allocate_shared_stem(stem, ext, has_txt, used_names)
        new_dest = os.path.join(tgt_dir, f"{new_stem}{ext}")
        new_dest_txt = os.path.join(tgt_dir, f"{new_stem}.txt") if has_txt else ''

        if op == 'copy':
            shutil.copy2(src_file, new_dest)
            if has_txt:
                shutil.copy2(src_txt, new_dest_txt)
        else:
            shutil.move(src_file, new_dest)
            if has_txt:
                shutil.move(src_txt, new_dest_txt)

        return new_dest, new_dest_txt

    @staticmethod
    def process_one_folder(
        src_path: str,
        dest_path: str,
        dest_name: str,
        dest_root: str,
        op: str,
        dup: str,
    ) -> None:
        """
        폴더 하나에 대해 이동/복사 및 중복 처리(건너뛰기/숫자추가/합치기)를 수행한다.
        """
        if os.path.normcase(os.path.abspath(src_path)) == os.path.normcase(os.path.abspath(dest_path)):
            return

        if not os.path.exists(dest_path):
            if op == 'copy':
                shutil.copytree(src_path, dest_path)
            else:
                shutil.move(src_path, dest_path)
            return

        # ── 중복 처리 ─────────────────────────────────────────
        if dup == 'skip':
            return

        if dup == 'number':
            # Windows 파일시스템 호환을 위해 '_' 구분자 사용 ('|' 금지 문자 회피)
            n = 1
            while True:
                candidate = os.path.join(dest_root, f"{dest_name}_{n}")
                if not os.path.exists(candidate):
                    if op == 'copy':
                        shutil.copytree(src_path, candidate)
                    else:
                        shutil.move(src_path, candidate)
                    return
                n += 1

        if dup == 'merge':
            for dirpath, _dirnames, filenames in os.walk(src_path):
                rel     = os.path.relpath(dirpath, src_path)
                tgt_dir = os.path.join(dest_path, rel) if rel != '.' else dest_path
                os.makedirs(tgt_dir, exist_ok=True)

                used_names: Set[str] = {e.name.casefold() for e in os.scandir(tgt_dir)}
                txt_by_stem: Dict[str, str] = {}
                non_txt_files: List[str] = []
                txt_files: List[str] = []

                for fname in sorted(filenames):
                    if fname.lower().endswith('.txt'):
                        txt_files.append(fname)
                        txt_by_stem.setdefault(os.path.splitext(fname)[0].casefold(), fname)
                    else:
                        non_txt_files.append(fname)

                handled: Set[str] = set()

                def _transfer(src_f: str, dst_f: str) -> None:
                    if op == 'copy':
                        shutil.copy2(src_f, dst_f)
                    else:
                        shutil.move(src_f, dst_f)

                # 1) 이미지 등 비-txt 파일 먼저 처리 (짝 .txt 동반)
                for fname in non_txt_files:
                    if fname.casefold() in handled:
                        continue
                    stem, ext = os.path.splitext(fname)
                    src_file = os.path.join(dirpath, fname)
                    txt_name = txt_by_stem.get(stem.casefold())
                    if txt_name and txt_name.casefold() in handled:
                        txt_name = None

                    img_clash = fname.casefold() in used_names
                    txt_clash = txt_name is not None and txt_name.casefold() in used_names

                    if not img_clash and not txt_clash:
                        _transfer(src_file, os.path.join(tgt_dir, fname))
                        used_names.add(fname.casefold())
                        handled.add(fname.casefold())
                        if txt_name:
                            _transfer(os.path.join(dirpath, txt_name), os.path.join(tgt_dir, txt_name))
                            used_names.add(txt_name.casefold())
                            handled.add(txt_name.casefold())
                    else:
                        new_stem = BatchMover._allocate_shared_stem(
                            stem, ext, bool(txt_name), used_names,
                        )
                        _transfer(src_file, os.path.join(tgt_dir, f"{new_stem}{ext}"))
                        handled.add(fname.casefold())
                        if txt_name:
                            _transfer(
                                os.path.join(dirpath, txt_name),
                                os.path.join(tgt_dir, f"{new_stem}.txt"),
                            )
                            handled.add(txt_name.casefold())

                # 2) 남은 고아 .txt 파일 처리
                for fname in txt_files:
                    if fname.casefold() in handled:
                        continue
                    stem, ext = os.path.splitext(fname)
                    src_file = os.path.join(dirpath, fname)
                    if fname.casefold() not in used_names:
                        _transfer(src_file, os.path.join(tgt_dir, fname))
                        used_names.add(fname.casefold())
                    else:
                        new_stem = BatchMover._allocate_shared_stem(stem, ext, False, used_names)
                        _transfer(src_file, os.path.join(tgt_dir, f"{new_stem}{ext}"))
                    handled.add(fname.casefold())

            # 이동 모드에서 예외 없이 완료된 경우에만 원본 폴더 정리
            if op == 'move':
                try:
                    shutil.rmtree(src_path)
                except Exception:
                    pass
