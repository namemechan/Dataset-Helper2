"""
core/duplicate_finder.py

이미지 중복 탐지 모듈.

지원 탐지 방식:
  - MD5 해시  : 완전 동일 파일
  - dHash     : 시각적 유사도 (퍼셉추얼 해시)
  - 태그 유사도: Jaccard Similarity 기반 태그 집합 비교
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import math
import os
import threading
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from PIL import Image

from utils.common import IMAGE_EXTENSIONS as _COMMON_IMAGE_EXTENSIONS


# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------

IMAGE_EXTENSIONS: frozenset[str] = _COMMON_IMAGE_EXTENSIONS
_LOG_AR_TOLERANCE: float = math.log(1.02)  # 연속 종횡비 비교 허용 오차 (~2%)


# ---------------------------------------------------------------------------
# 데이터 구조
# ---------------------------------------------------------------------------

class ImageInfo:
    """이미지 파일 메타데이터 컨테이너."""

    __slots__ = ('path', 'size', 'resolution', 'md5_val', 'dhash_val', 'tag_set')

    def __init__(self, path: str, size: int = 0) -> None:
        self.path:       str                = path
        self.size:       int                = size
        self.resolution: Tuple[int, int]    = (0, 0)
        self.md5_val:    Optional[str]      = None
        self.dhash_val:  Optional[int]      = None
        self.tag_set:    Optional[Set[str]] = None


class UnionFind:
    """반복적 경로 반감 + 크기 기반 합집합을 사용하는 Union-Find 자료구조."""

    def __init__(self, elements) -> None:
        self.parent = {e: e for e in elements}
        self.size   = {e: 1 for e in elements}

    def find(self, k):
        parent = self.parent
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def union(self, a, b) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.size[ra] < self.size[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.size[ra] += self.size[rb]


# ---------------------------------------------------------------------------
# 병렬 처리 워커 함수 (모듈 최상위 정의 — pickle 가능)
# ---------------------------------------------------------------------------

def get_file_size_worker(path: str) -> Tuple[str, int]:
    """파일 크기만 빠르게 읽는 워커 (MD5 전용 고속 경로)."""
    try:
        return path, os.path.getsize(path)
    except OSError:
        return path, -1


def process_image_meta(path: str) -> Tuple[str, Tuple[int, int], int]:
    """해상도와 파일 크기를 함께 읽는 워커."""
    try:
        size = os.path.getsize(path)
        with Image.open(path) as img:
            return path, img.size, size
    except Exception:
        return path, (0, 0), 0


def read_tags_worker(path: str) -> Tuple[str, Set[str]]:
    """이미지 경로에 대응하는 .txt 파일의 태그 집합을 읽는 워커."""
    try:
        txt_path = os.path.splitext(path)[0] + '.txt'
        if os.path.exists(txt_path):
            with open(txt_path, 'r', encoding='utf-8-sig', errors='ignore') as f:
                content = f.read().strip()
            tags = {t.strip().lower() for t in content.split(',') if t.strip()}
            return path, tags
    except Exception:
        pass
    return path, set()


def compute_md5_worker(path: str) -> Tuple[str, str]:
    """MD5 해시를 계산하는 워커."""
    hasher = hashlib.md5()
    try:
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(65536), b''):
                hasher.update(chunk)
        return path, hasher.hexdigest()
    except Exception:
        return path, ''


def compute_dhash_worker(path: str, hash_size: int = 8) -> Tuple[str, Optional[int]]:
    """
    dHash(차분 해시)를 정수형으로 계산하는 워커.
    투명 영역이 있는 이미지는 흰 배경으로 합성해 투명 픽셀 아래 노이즈를 제거한다.
    """
    try:
        with Image.open(path) as img:
            has_alpha = (
                img.mode in ('RGBA', 'LA', 'PA')
                or (img.mode == 'P' and 'transparency' in img.info)
            )
            if has_alpha:
                rgba = img.convert('RGBA')
                bg = Image.new('RGB', rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.getchannel('A'))
                gray = bg.convert('L')
            else:
                if (img.format or '').upper() == 'JPEG':
                    img.draft('L', (hash_size + 1, hash_size))
                gray = img.convert('L')
            gray   = gray.resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
            pixels = list(gray.getdata())

        diff      = 0
        width     = hash_size + 1
        bit_index = 0

        for row in range(hash_size):
            for col in range(hash_size):
                if pixels[row * width + col] > pixels[row * width + col + 1]:
                    diff |= (1 << bit_index)
                bit_index += 1

        return path, diff
    except Exception:
        return path, None


# ---------------------------------------------------------------------------
# 메인 클래스
# ---------------------------------------------------------------------------

class DuplicateFinder:
    """이미지 중복/유사 파일 탐색기."""

    def __init__(self) -> None:
        self.stop_event  = threading.Event()
        # I/O 바운드 + PIL/hashlib은 GIL 해제 → 스레드 풀이 효과적
        self.max_workers = min(32, (os.cpu_count() or 1) * 4)

    # ------------------------------------------------------------------
    # 파일 스캔
    # ------------------------------------------------------------------

    def scan_files(self, folder_path: str, recursive: bool = True) -> List[str]:
        """지정 폴더에서 이미지 파일 경로 목록을 수집한다."""
        if not folder_path or not os.path.isdir(folder_path):
            return []

        image_files: List[str] = []

        if recursive:
            for root, _, files in os.walk(folder_path):
                if self.stop_event.is_set():
                    break
                for f in files:
                    if os.path.splitext(f)[1].lower() in IMAGE_EXTENSIONS:
                        image_files.append(os.path.join(root, f))
        else:
            with os.scandir(folder_path) as it:
                for entry in it:
                    if self.stop_event.is_set():
                        break
                    try:
                        if entry.is_file() and os.path.splitext(entry.name)[1].lower() in IMAGE_EXTENSIONS:
                            image_files.append(entry.path)
                    except OSError:
                        continue

        return image_files

    def _run_pool(
        self,
        workers: int,
        fn: Callable[[str], Any],
        items: List[str],
        on_result: Callable[[Any], None],
        progress_callback=None,
        status_msg: str = '',
    ) -> bool:
        """스레드 풀을 실행하되 stop() 호출 시 대기 중인 작업을 즉시 취소한다. 완료 시 True."""
        total = len(items)
        if total == 0:
            return True
        if progress_callback and status_msg:
            progress_callback(0, total, status_msg)

        def _guarded(p: str):
            if self.stop_event.is_set():
                return None
            return fn(p)

        ex = concurrent.futures.ThreadPoolExecutor(max_workers=min(max(1, workers), total))
        stopped = False
        try:
            futs = [ex.submit(_guarded, p) for p in items]
            done = 0
            for fut in concurrent.futures.as_completed(futs):
                if self.stop_event.is_set():
                    stopped = True
                    return False
                res = fut.result()
                if res is not None:
                    on_result(res)
                done += 1
                if progress_callback and done % 50 == 0:
                    progress_callback(done, total, status_msg)
            return True
        finally:
            if self.stop_event.is_set():
                stopped = True
            ex.shutdown(wait=not stopped, cancel_futures=stopped)

    # ------------------------------------------------------------------
    # 중복 탐지
    # ------------------------------------------------------------------

    def find_duplicates(
        self,
        folder_path: str,
        check_md5:                bool                      = False,
        check_dhash:              bool                      = False,
        check_tag:                bool                      = False,
        match_resolution:         bool                      = True,
        similarity_threshold:     int                       = 5,
        tag_similarity_threshold: int                       = 100,
        progress_callback=None,
        max_workers:              Optional[int]             = None,
        range_threshold:          Optional[Tuple[int, int]] = None,
    ) -> Dict[str, Any]:
        """
        이미지 중복/유사 파일을 탐지한다.
        """
        self.stop_event.clear()
        workers = max(1, max_workers or self.max_workers)
        decode_workers = min(workers, 8)

        # ── 1. 파일 스캔 ──────────────────────────────────────
        files = self.scan_files(folder_path, recursive=True)
        if not files or self.stop_event.is_set():
            return {}

        infos_map: Dict[str, ImageInfo] = {}

        # ── 2. 메타데이터 로드 (MD5 전용 고속 경로 분기) ───────
        md5_only_fast = check_md5 and not check_dhash and not check_tag and not match_resolution
        if md5_only_fast:
            def _on_size(res) -> None:
                path, size = res
                if size >= 0:
                    infos_map[path] = ImageInfo(path, size=size)

            if not self._run_pool(
                workers, get_file_size_worker, files, _on_size,
                progress_callback, '파일 크기 읽는 중...',
            ):
                return {}
        else:
            def _on_meta(res) -> None:
                path, dims, size = res
                if dims != (0, 0) and dims[0] > 0 and dims[1] > 0:
                    info            = ImageInfo(path, size=size)
                    info.resolution = dims
                    infos_map[path] = info

            if not self._run_pool(
                decode_workers, process_image_meta, files, _on_meta,
                progress_callback, '파일 정보 읽는 중...',
            ):
                return {}

        if self.stop_event.is_set():
            return {}

        image_infos = list(infos_map.values())
        if len(image_infos) < 2:
            return {}

        # ── 3. MD5 계산 (크기 충돌 파일만 해싱) ───────────────
        if check_md5 and not self.stop_event.is_set():
            size_buckets: Dict[Any, List[ImageInfo]] = defaultdict(list)
            for info in image_infos:
                key = (info.resolution, info.size) if match_resolution else info.size
                size_buckets[key].append(info)
            md5_targets = [
                info.path
                for grp in size_buckets.values()
                if len(grp) >= 2
                for info in grp
            ]
            if md5_targets:
                def _on_md5(res) -> None:
                    path, md5 = res
                    if path in infos_map:
                        infos_map[path].md5_val = md5

                if not self._run_pool(
                    workers, compute_md5_worker, md5_targets, _on_md5,
                    progress_callback, '완전 중복(MD5) 계산 중...',
                ):
                    return {}

        # ── 4. 태그 읽기 & dHash 계산 대상 결정 ────────────────
        # 연속 종횡비 비교(match_resolution)를 위해 log_ar 기준으로 정렬한다.
        sim_infos = [
            info for info in image_infos
            if info.resolution[0] > 0 and info.resolution[1] > 0
        ]
        if match_resolution:
            sim_infos.sort(key=lambda x: math.log(x.resolution[0] / x.resolution[1]))
        log_ars = [
            math.log(info.resolution[0] / info.resolution[1]) if match_resolution else 0.0
            for info in sim_infos
        ]

        # 연속 윈도우 상 단독(인접 항목 모두 허용 오차 밖)인 이미지는 dHash/Tag 비교 불필요
        if match_resolution and len(sim_infos) >= 2:
            has_neighbor = [False] * len(sim_infos)
            for i in range(len(sim_infos) - 1):
                if abs(log_ars[i + 1] - log_ars[i]) <= _LOG_AR_TOLERANCE:
                    has_neighbor[i] = True
                    has_neighbor[i + 1] = True
            candidate_sim_paths = [
                sim_infos[i].path for i, flag in enumerate(has_neighbor) if flag
            ]
        else:
            candidate_sim_paths = [info.path for info in sim_infos]

        if check_tag and candidate_sim_paths and not self.stop_event.is_set():
            def _on_tag(res) -> None:
                path, tags = res
                if path in infos_map:
                    infos_map[path].tag_set = tags

            if not self._run_pool(
                workers, read_tags_worker, candidate_sim_paths, _on_tag,
                progress_callback, '태그 정보 읽는 중...',
            ):
                return {}

        if check_dhash and candidate_sim_paths and not self.stop_event.is_set():
            def _on_dhash(res) -> None:
                path, dhash = res
                if path in infos_map:
                    infos_map[path].dhash_val = dhash

            if not self._run_pool(
                decode_workers, compute_dhash_worker, candidate_sim_paths, _on_dhash,
                progress_callback, '유사도(dHash) 계산 중...',
            ):
                return {}

        if self.stop_event.is_set():
            return {}

        # ── 5. 간선 수집 ──────────────────────────────────────
        if progress_callback:
            progress_callback(0, 0, '비교 분석 중...')

        md5_edges:   List[Tuple]                = []
        tag_edges:   List[Tuple]                = []
        dhash_edges: List[Tuple[Any, Any, int]] = []  # (u, v, dist)

        if check_md5:
            md5_map: Dict[str, List[ImageInfo]] = defaultdict(list)
            for info in image_infos:
                if info.md5_val:
                    md5_map[info.md5_val].append(info)
            for items in md5_map.values():
                for i in range(len(items) - 1):
                    md5_edges.append((items[i], items[i + 1]))

        def _ar_ok(idx_a: int, idx_b: int, ar_list: List[float]) -> bool:
            return (not match_resolution) or abs(ar_list[idx_a] - ar_list[idx_b]) <= _LOG_AR_TOLERANCE

        # 5-1. dHash 비교 (정확 O(N) / MIH / 슬라이딩 윈도우)
        if check_dhash and len(sim_infos) >= 2:
            limit = range_threshold[1] if range_threshold else similarity_threshold
            dhash_items: List[Tuple[ImageInfo, int, float]] = [
                (sim_infos[i], sim_infos[i].dhash_val, log_ars[i])
                for i in range(len(sim_infos))
                if sim_infos[i].dhash_val is not None
            ]
            dn = len(dhash_items)
            d_ars = [x[2] for x in dhash_items]

            if limit <= 0:
                exact_buckets: Dict[int, List[int]] = defaultdict(list)
                for idx, (_, hval, _) in enumerate(dhash_items):
                    exact_buckets[hval].append(idx)
                for idxs in exact_buckets.values():
                    if len(idxs) < 2:
                        continue
                    for a in range(len(idxs)):
                        ia = idxs[a]
                        for b in range(a + 1, len(idxs)):
                            ib = idxs[b]
                            if _ar_ok(ia, ib, d_ars):
                                dhash_edges.append((dhash_items[ia][0], dhash_items[ib][0], 0))
            elif limit <= 15 and dn >= 200:
                # Multi-Index Hashing (비둘기집 원리): 해밍 거리 <= limit 인 쌍은
                # limit+1 개 disjoint 비트 대역 중 최소 1개 이상이 반드시 일치한다.
                num_bands = limit + 1
                total_bits = 64
                band_specs: List[Tuple[int, int]] = []
                offset = 0
                for b_idx in range(num_bands):
                    bw = total_bits // num_bands + (1 if b_idx < total_bits % num_bands else 0)
                    band_specs.append((offset, (1 << bw) - 1))
                    offset += bw

                band_tables: List[Dict[int, List[int]]] = [defaultdict(list) for _ in range(num_bands)]
                for idx, (_, hval, _) in enumerate(dhash_items):
                    for b_idx, (shift, mask) in enumerate(band_specs):
                        band_tables[b_idx][(hval >> shift) & mask].append(idx)

                for i in range(dn):
                    if (i & 255) == 0 and self.stop_event.is_set():
                        return {}
                    u_info, u_hash, _ = dhash_items[i]
                    candidates: Set[int] = set()
                    for b_idx, (shift, mask) in enumerate(band_specs):
                        for j in band_tables[b_idx][(u_hash >> shift) & mask]:
                            if j > i:
                                candidates.add(j)
                    for j in candidates:
                        if not _ar_ok(i, j, d_ars):
                            continue
                        dist = (u_hash ^ dhash_items[j][1]).bit_count()
                        if dist <= limit:
                            dhash_edges.append((u_info, dhash_items[j][0], dist))
            else:
                for i in range(dn):
                    if (i & 255) == 0 and self.stop_event.is_set():
                        return {}
                    u_info, u_hash, u_ar = dhash_items[i]
                    for j in range(i + 1, dn):
                        if match_resolution and (d_ars[j] - u_ar) > _LOG_AR_TOLERANCE:
                            break
                        dist = (u_hash ^ dhash_items[j][1]).bit_count()
                        if dist <= limit:
                            dhash_edges.append((u_info, dhash_items[j][0], dist))

        if self.stop_event.is_set():
            return {}

        # 5-2. 태그 Jaccard 유사도 (역인덱스 + 크기 상한 가지치기)
        if check_tag and len(sim_infos) >= 2:
            tag_items: List[Tuple[ImageInfo, Set[str], float]] = [
                (sim_infos[i], sim_infos[i].tag_set, log_ars[i])
                for i in range(len(sim_infos))
                if sim_infos[i].tag_set
            ]
            tn = len(tag_items)
            t_ars = [x[2] for x in tag_items]

            if tag_similarity_threshold <= 0:
                for i in range(tn):
                    if (i & 255) == 0 and self.stop_event.is_set():
                        return {}
                    for j in range(i + 1, tn):
                        if match_resolution and (t_ars[j] - t_ars[i]) > _LOG_AR_TOLERANCE:
                            break
                        tag_edges.append((tag_items[i][0], tag_items[j][0]))
            else:
                inverted: Dict[str, List[int]] = defaultdict(list)
                for idx, (_, tset, _) in enumerate(tag_items):
                    for t in tset:
                        inverted[t].append(idx)

                for i in range(tn):
                    if (i & 255) == 0 and self.stop_event.is_set():
                        return {}
                    u_info, u_tags, _ = tag_items[i]
                    len_u = len(u_tags)
                    counts: Dict[int, int] = {}
                    for t in u_tags:
                        for j in inverted[t]:
                            if j > i:
                                counts[j] = counts.get(j, 0) + 1
                    for j, inter in counts.items():
                        if not _ar_ok(i, j, t_ars):
                            continue
                        len_v = len(tag_items[j][1])
                        min_len = len_u if len_u < len_v else len_v
                        max_len = len_v if len_u < len_v else len_u
                        if min_len * 100 < tag_similarity_threshold * max_len:
                            continue
                        union = len_u + len_v - inter
                        if union > 0 and (inter / union) * 100 >= tag_similarity_threshold:
                            tag_edges.append((u_info, tag_items[j][0]))

        if self.stop_event.is_set():
            return {}

        # ── 6. Union-Find 그룹핑 헬퍼 ────────────────────────
        all_nodes = set(image_infos)

        def snapshot_groups(uf: UnionFind, gtype: str = 'similar') -> Dict:
            groups: Dict = defaultdict(list)
            for node in all_nodes:
                groups[uf.find(node)].append(node)
            result, counter = {}, 0
            for items in groups.values():
                if len(items) > 1:
                    result[f'group_{counter}'] = {'type': gtype, 'items': items}
                    counter += 1
            return result

        def build_groups(edges, gtype: str = 'similar') -> Dict:
            if not edges:
                return {}
            uf = UnionFind(all_nodes)
            for u, v in edges:
                uf.union(u, v)
            return snapshot_groups(uf, gtype=gtype)

        # ── 7. 결과 반환 ──────────────────────────────────────

        # 일반 모드
        if not range_threshold:
            active_edges = (
                md5_edges
                + tag_edges
                + [(u, v) for u, v, _ in dhash_edges]
            )
            result_type = 'exact' if (check_md5 and not check_dhash and not check_tag) else 'similar'
            return build_groups(active_edges, gtype=result_type)

        # 범위 검색 모드: MD5는 최상위 'md5'에만 두고, dHash 구간은 누적 Union-Find로 1회 처리
        start_th, end_th = range_threshold
        md5_only = build_groups(md5_edges, gtype='exact')

        edges_by_dist: Dict[int, List[Tuple]] = defaultdict(list)
        for u, v, dist in dhash_edges:
            edges_by_dist[dist].append((u, v))

        uf = UnionFind(all_nodes)
        for u, v in tag_edges:
            uf.union(u, v)

        has_active_edges = bool(tag_edges)
        range_results: Dict[int, Dict] = {}
        for th in range(0, end_th + 1):
            for u, v in edges_by_dist.get(th, ()):
                uf.union(u, v)
                has_active_edges = True
            if th >= start_th and has_active_edges:
                th_groups = snapshot_groups(uf, gtype='similar')
                if th_groups:
                    range_results[th] = th_groups

        return {'mode': 'range', 'md5': md5_only, 'dhash': range_results}

    # ------------------------------------------------------------------
    # 중단
    # ------------------------------------------------------------------

    def stop(self) -> None:
        """진행 중인 탐색을 중단한다."""
        self.stop_event.set()
