"""
image/converter_engine.py

이미지 변환 핵심 엔진.

담당:
  - 단일 이미지 변환 (convert_image)
  - 배치 변환 (batch_convert_images) — 순차 / 멀티프로세싱 지원
  - EXIF 방향 보정 (orient_image)
  - 품질·리사이즈 설정 적용
"""

from __future__ import annotations

import multiprocessing
import os
import tempfile
import time
from typing import Callable, Dict, List, Optional

import numpy as np
import piexif
from PIL import Image, ImageSequence

import image.file_utils as file_utils
import image.metadata as metadata_handler
from utils.logger import logger


# ---------------------------------------------------------------------------
# 멀티프로세싱 워커 (모듈 최상위에 정의해야 pickle 가능)
# ---------------------------------------------------------------------------

_WORKER_SETTINGS: dict = {}


def _init_worker(settings: dict) -> None:
    """워커 프로세스 초기화 시 설정을 1회만 전달받아 저장한다."""
    global _WORKER_SETTINGS
    _WORKER_SETTINGS = settings


def _convert_image_worker(task: tuple[str, str]) -> dict:
    """multiprocessing.Pool 용 워커 함수."""
    input_path, preassigned_output = task
    return convert_image(input_path, _WORKER_SETTINGS, preassigned_output=preassigned_output)


# ---------------------------------------------------------------------------
# 이미지 전처리
# ---------------------------------------------------------------------------

_ORI_TRANSPOSE_MAP: dict[int, Image.Transpose] = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


def orient_image(image: Image.Image) -> Image.Image:
    """
    EXIF Orientation 태그에 따라 이미지를 회전/반전 보정한다.
    Image.Transpose 를 사용해 빠르게 변환하고 Orientation=1 로 리셋한다.
    """
    exif_bytes = image.info.get('exif')
    if not exif_bytes:
        return image

    try:
        exif_dict = piexif.load(exif_bytes)
    except Exception as e:
        logger.warning(f"EXIF 방향 보정 중 파싱 오류: {e}", module='converter_engine')
        return image

    orientation = exif_dict.get('0th', {}).get(piexif.ImageIFD.Orientation)
    transpose_op = _ORI_TRANSPOSE_MAP.get(orientation)
    if transpose_op is None:
        return image

    orig_info = dict(image.info)
    image = image.transpose(transpose_op)
    image.info.update(orig_info)

    exif_dict.setdefault('0th', {})[piexif.ImageIFD.Orientation] = 1
    if 'Exif' in exif_dict and 41729 in exif_dict['Exif']:
        if not isinstance(exif_dict['Exif'][41729], bytes):
            del exif_dict['Exif'][41729]

    try:
        image.info['exif'] = piexif.dump(exif_dict)
    except Exception as e:
        # 이미 픽셀은 회전되었으므로 오래된 Orientation EXIF가 남지 않도록 제거한다.
        image.info.pop('exif', None)
        logger.warning(f"EXIF 방향 보정 후 dump 오류: {e}", module='converter_engine')

    return image


def apply_quality_settings(
    image: Image.Image,
    fmt: str,
    quality: int,
    optimize: bool,
    quality_enabled: bool = True,
) -> dict:
    """
    PIL Image.save() 에 전달할 품질·최적화 관련 kwargs 를 반환한다.
    """
    del image
    opts: dict = {}
    fmt_upper = fmt.upper().replace('JPG', 'JPEG')
    if quality_enabled:
        if fmt_upper in ('JPEG', 'WEBP'):
            opts['quality'] = quality
        if fmt_upper == 'WEBP':
            opts['lossless'] = (quality == 100)
    if fmt_upper in ('PNG', 'JPEG'):
        opts['optimize'] = optimize
    return opts


def apply_resize_settings(image: Image.Image, scale_factor: float) -> Image.Image:
    """
    scale_factor 비율로 이미지를 리사이즈한다.
    1.0 이면 원본을 그대로 반환한다.
    """
    if scale_factor == 1.0:
        return image
    # 아주 작은 이미지에 0.1 같은 축소 비율을 적용해도 0px이 되지 않게 한다.
    new_w = max(1, int(image.width  * scale_factor))
    new_h = max(1, int(image.height * scale_factor))
    return image.resize((new_w, new_h), Image.Resampling.LANCZOS)


def _scale_int_mode_to_8bit(image: Image.Image) -> Image.Image:
    """16/32비트 정수 그레이스케일 이미지를 8비트 'L' 모드로 정규화한다."""
    arr = np.asarray(image)
    if image.mode.startswith('I;16'):
        u8 = (arr.astype(np.uint16) >> 8).astype(np.uint8)
    else:
        max_val = int(arr.max()) if arr.size else 0
        if max_val > 255:
            shift = max(0, max_val.bit_length() - 8)
            u8 = np.clip(arr >> shift, 0, 255).astype(np.uint8)
        else:
            u8 = np.clip(arr, 0, 255).astype(np.uint8)
    res = Image.fromarray(u8, mode='L')
    res.info.update(image.info)
    return res


def _composite_white_background(image: Image.Image) -> Image.Image:
    """투명 채널 또는 투명 색상 키가 있는 이미지를 흰색 배경 RGB로 합성한다."""
    orig_info = image.info
    if image.mode in ('P', 'RGB', 'L', '1') and 'transparency' in orig_info:
        image = image.convert('RGBA')
    if image.mode in ('RGBA', 'LA', 'PA', 'RGBa', 'La'):
        rgba = image.convert('RGBA')
        alpha = rgba.getchannel('A')
        if alpha.getextrema() == (255, 255):
            res = rgba.convert('RGB')
        else:
            res = Image.new('RGB', rgba.size, (255, 255, 255))
            res.paste(rgba, mask=alpha)
        for k in ('icc_profile', 'dpi'):
            if k in orig_info:
                res.info[k] = orig_info[k]
        return res
    return image


def prepare_image_for_format(
    image: Image.Image,
    target_format: str,
    webp_white_bg: bool = False,
) -> Image.Image:
    """저장 포맷이 지원하지 않는 색상 모드를 안전하게 변환한다."""
    fmt = target_format.upper().replace('JPG', 'JPEG')

    if image.mode in ('I;16', 'I;16B', 'I;16L', 'I;16N', 'I') and fmt in ('JPEG', 'GIF', 'WEBP'):
        image = _scale_int_mode_to_8bit(image)

    if fmt == 'JPEG':
        image = _composite_white_background(image)
        if image.mode in ('RGB', 'L'):
            return image
        return image.convert('RGB')

    if fmt == 'WEBP':
        if webp_white_bg:
            return _composite_white_background(image)
        return image

    if fmt == 'PNG':
        if image.mode == 'CMYK':
            return image.convert('RGB')
        return image

    if fmt == 'GIF':
        if image.mode in ('CMYK', 'YCbCr', 'LAB'):
            return image.convert('RGB')
        return image

    return image


# ---------------------------------------------------------------------------
# 단일 이미지 변환
# ---------------------------------------------------------------------------

def _resolved_output_path(input_path: str, settings: dict) -> Optional[str]:
    output_settings = settings['output_settings']
    if output_settings.get('output_to_input', False):
        output_path = file_utils.generate_output_filename_to_input(
            input_path,
            output_settings['target_format'],
            output_settings['naming_pattern'],
        )
        return file_utils.handle_file_conflicts_for_input(
            output_path,
            output_settings.get('input_conflict_mode', 'rename'),
        )
    output_path = file_utils.generate_output_filename(
        input_path,
        output_settings['target_folder'],
        output_settings['target_format'],
        output_settings['naming_pattern'],
    )
    return file_utils.handle_file_conflicts(
        output_path,
        output_settings['overwrite_policy'],
    )


def _detected_metadata_labels(source_metadata: dict) -> list[str]:
    detected: list[str] = []
    std = source_metadata.get('standard_metadata', {})
    if std.get('exif'):
        detected.append('exif')
    if std.get('png_text'):
        detected.append('png_text')
    if std.get('jpeg_comment'):
        detected.append('jpeg_comment')
    if source_metadata.get('steganography_data'):
        detected.append('steganography')
    tool = source_metadata.get('ai_generation_info', {}).get('detected_tool')
    if tool and tool != 'unknown':
        detected.append(f'ai:{tool}')
    return detected


def convert_image(
    input_path: str,
    settings: dict,
    preassigned_output: Optional[str] = None,
) -> dict:
    """
    단일 이미지를 변환하고 결과 딕셔너리를 반환한다.

    Returns:
        {'status': 'success'|'skipped'|'error', ...}
    """
    start_time      = time.time()
    output_settings = settings['output_settings']
    conv_settings   = settings['conversion_settings']
    meta_settings   = settings['metadata_settings']

    # ── 출력 경로 결정 ────────────────────────────────────────────
    if preassigned_output is not None:
        final_path = preassigned_output
    else:
        final_path = _resolved_output_path(input_path, settings)

    if final_path is None:
        return {
            'status': 'skipped',
            'path':   input_path,
            'reason': 'File exists and overwrite policy is skip',
        }

    # ── 변환 실행 ─────────────────────────────────────────────────
    tmp_path: Optional[str] = None
    try:
        logger.log_conversion_start(input_path, output_settings['target_format'])
        save_fmt = output_settings['target_format'].upper().replace('JPG', 'JPEG')

        with Image.open(input_path) as img:
            source_metadata = None
            if meta_settings.get('preserve_enabled'):
                source_metadata = metadata_handler.extract_all_metadata_from_image(img, input_path)
                detected = _detected_metadata_labels(source_metadata)
                if detected:
                    logger.log_metadata_detection(detected, input_path)

            is_animated = bool(getattr(img, 'is_animated', False) and getattr(img, 'n_frames', 1) > 1)
            resize_enabled = bool(conv_settings.get('resize_enabled') and conv_settings.get('resize_scale', 1.0) != 1.0)
            webp_white_bg = bool(conv_settings.get('webp_white_bg', False))

            save_opts: dict = apply_quality_settings(
                img,
                save_fmt,
                conv_settings.get('quality_value', 95),
                conv_settings.get('optimize', False),
                quality_enabled=conv_settings.get('quality_enabled', False),
            )

            if is_animated and save_fmt in ('GIF', 'WEBP'):
                frames: list[Image.Image] = []
                durations: list[int] = []
                for frame in ImageSequence.Iterator(img):
                    durations.append(frame.info.get('duration', img.info.get('duration', 100)))
                    fr = frame.copy()
                    if resize_enabled:
                        fr = apply_resize_settings(fr, conv_settings['resize_scale'])
                    fr = prepare_image_for_format(fr, save_fmt, webp_white_bg=webp_white_bg)
                    frames.append(fr)
                save_target = frames[0]
                save_opts['save_all'] = True
                if len(frames) > 1:
                    save_opts['append_images'] = frames[1:]
                save_opts['duration'] = durations
                if 'loop' in img.info:
                    save_opts['loop'] = img.info['loop']
            else:
                img = orient_image(img)
                if source_metadata is not None:
                    # orient_image 이후 Orientation=1 로 갱신된 EXIF를 반영해 이중 회전을 방지한다.
                    source_metadata['standard_metadata']['exif'] = metadata_handler.extract_exif_data(img)
                if resize_enabled:
                    img = apply_resize_settings(img, conv_settings['resize_scale'])
                img = prepare_image_for_format(img, save_fmt, webp_white_bg=webp_white_bg)
                save_target = img

            if source_metadata:
                meta_opts = metadata_handler.prepare_save_options(
                    source_metadata,
                    save_fmt,
                    meta_settings,
                )
                save_opts.update(meta_opts)

            parent_dir = os.path.dirname(final_path)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            ext = os.path.splitext(final_path)[1] or f'.{save_fmt.lower()}'
            fd, tmp_path = tempfile.mkstemp(prefix='.conv_', suffix=ext, dir=parent_dir or '.')
            os.close(fd)
            save_target.save(tmp_path, format=save_fmt, **save_opts)
            os.replace(tmp_path, final_path)
            tmp_path = None

        elapsed = time.time() - start_time
        log_msg = f"변환 완료: {final_path} ({elapsed:.2f}초)"
        logger.info(log_msg, module='converter_engine')
        return {
            'status':  'success',
            'input':   input_path,
            'output':  final_path,
            'time':    elapsed,
            'log_msg': log_msg,
        }

    except Exception as e:
        logger.error(f"변환 실패: {input_path} — {e}", module='converter_engine', exc_info=True)
        return {'status': 'error', 'path': input_path, 'reason': str(e)}
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# 배치 변환
# ---------------------------------------------------------------------------

def _same_path(p1: str, p2: str) -> bool:
    return os.path.normcase(os.path.abspath(p1)) == os.path.normcase(os.path.abspath(p2))


def batch_convert_images(
    file_list: List[str],
    settings: Dict,
    progress_callback: Optional[Callable] = None,
    control_callbacks: Optional[Dict[str, Callable]] = None,
) -> Dict:
    """
    이미지 파일 목록을 배치 변환한다.

    Args:
        file_list:          변환할 파일 경로 목록
        settings:           변환 설정 딕셔너리
        progress_callback:  (current, total, current_file) 시그니처 콜백
        control_callbacks:  {'check_stop': callable, 'check_pause': callable}

    Returns:
        {'success': [...], 'error': [...], 'skipped': [...], 'original_paths': [...]}
    """
    results: Dict = {'success': [], 'error': [], 'skipped': [], 'original_paths': []}
    total = len(file_list)

    use_mp      = settings.get('processing_settings', {}).get('multiprocessing_enabled', False)
    max_workers = int(settings.get('processing_settings', {}).get('max_workers', 1) or 1)

    logger.info(
        f'{total}개 파일 일괄 변환 시작 (멀티코어: {use_mp})',
        module='converter_engine',
    )

    # ── 메인 프로세스에서 출력 경로 사전 예약 (TOCTOU / O(N²) 충돌 탐지 제거) ──
    output_settings = settings['output_settings']
    out_to_in = bool(output_settings.get('output_to_input', False))
    policy = (
        output_settings.get('input_conflict_mode', 'rename')
        if out_to_in
        else output_settings.get('overwrite_policy', 'rename')
    )
    target_fmt = output_settings['target_format']
    pattern = output_settings['naming_pattern']
    target_dir = output_settings.get('target_folder', '')

    reserved: set[str] = set()
    tasks: list[tuple[str, str]] = []
    done_count = 0

    for input_path in file_list:
        if out_to_in:
            desired = file_utils.generate_output_filename_to_input(input_path, target_fmt, pattern)
        else:
            desired = file_utils.generate_output_filename(input_path, target_dir, target_fmt, pattern)
        assigned = file_utils.reserve_output_path(desired, policy, reserved)
        if assigned is None:
            results['skipped'].append({
                'status': 'skipped',
                'path':   input_path,
                'reason': 'File exists and overwrite policy is skip',
            })
            done_count += 1
            if progress_callback:
                progress_callback(done_count, total, input_path)
        else:
            tasks.append((input_path, assigned))

    def _is_stop() -> bool:
        return bool(
            control_callbacks
            and control_callbacks.get('check_stop')
            and control_callbacks['check_stop']()
        )

    def _wait_if_paused() -> bool:
        """일시정지 동안 대기. 정지 신호가 오면 True 반환."""
        if not (control_callbacks and control_callbacks.get('check_pause')):
            return False
        while control_callbacks['check_pause']():
            time.sleep(0.2)
            if _is_stop():
                return True
        return False

    def _record(result: dict, from_mp: bool = False) -> None:
        nonlocal done_count
        status = result['status']
        results[status].append(result)
        if status == 'success':
            if not _same_path(result['input'], result['output']):
                results['original_paths'].append(result['input'])
            if from_mp and result.get('log_msg'):
                logger.info(result['log_msg'], module='converter_engine')
        elif status == 'error' and from_mp:
            logger.error(
                f"변환 실패: {result.get('path', '')} — {result.get('reason', '')}",
                module='converter_engine',
            )
        done_count += 1
        if progress_callback:
            path_arg = result.get('input') or result.get('path', '')
            progress_callback(done_count, total, path_arg)

    if not tasks:
        logger.info("일괄 변환 완료", module='converter_engine')
        return results

    # ── 멀티프로세싱 (작은 청크 단위로 제출해 실제 일시정지/중지 반응 보장) ──
    if use_mp and max_workers > 1 and len(tasks) > 1:
        workers = min(max_workers, len(tasks))
        batch_size = max(workers * 2, 8)
        pool = multiprocessing.Pool(
            processes=workers,
            initializer=_init_worker,
            initargs=(settings,),
        )
        terminated = False
        try:
            for start_idx in range(0, len(tasks), batch_size):
                if _is_stop() or _wait_if_paused():
                    logger.info("사용자 요청으로 변환 중지 (워커 종료 중...)", module='converter_engine')
                    pool.terminate()
                    pool.join()
                    terminated = True
                    break

                chunk = tasks[start_idx:start_idx + batch_size]
                for result in pool.imap_unordered(_convert_image_worker, chunk):
                    _record(result, from_mp=True)
                    if _is_stop():
                        logger.info("사용자 요청으로 변환 중지 (워커 종료 중...)", module='converter_engine')
                        pool.terminate()
                        pool.join()
                        terminated = True
                        break
                if terminated:
                    break
        finally:
            if not terminated:
                pool.close()
                pool.join()

    # ── 순차 처리 ─────────────────────────────────────────────────
    else:
        for input_path, assigned in tasks:
            if _is_stop() or _wait_if_paused():
                logger.info("사용자 요청으로 변환 중지", module='converter_engine')
                break
            _record(convert_image(input_path, settings, preassigned_output=assigned), from_mp=False)

    logger.info("일괄 변환 완료", module='converter_engine')
    return results


# ---------------------------------------------------------------------------
# 플레이스홀더 (향후 구현 예정)
# ---------------------------------------------------------------------------

def estimate_processing_time(file_list: list, settings: dict) -> float:
    """파일 수 × 0.5 초로 단순 추정한다. (향후 정교화 예정)"""
    return len(file_list) * 0.5


def validate_conversion_settings(settings: dict) -> tuple[bool, list]:
    """변환 설정 유효성 검사. (향후 구현 예정)"""
    return True, []
