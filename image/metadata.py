"""
image/metadata.py

이미지 메타데이터 추출·보존과 LSB 스테가노그래피를 하나로 통합한 모듈.

원본 파일:
  metadata_utils.py  — EXIF / PNG텍스트 추출, AI 생성 도구 감지, 저장 옵션 준비
  stego_utils.py     — LSB 스테가노그래피 임베딩 / 추출 (stealth_pnginfo 방식)

두 파일이 항상 함께 쓰이고, stego_utils 는 metadata_utils 에서만 호출되므로 통합한다.
"""

from __future__ import annotations

import copy
import gzip
import struct
from typing import Dict, List, Optional, Tuple

import numpy as np
import piexif
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from utils.logger import logger


# ---------------------------------------------------------------------------
# 스테가노그래피 — 시그니처 정의
# ---------------------------------------------------------------------------

#: 지원하는 stealth 시그니처 → 모드/압축 여부 매핑 (표준 15바이트 ASCII)
STEALTH_SIGNATURES: dict[str, dict] = {
    'stealth_pnginfo': {'mode': 'alpha', 'compressed': False},
    'stealth_pngcomp': {'mode': 'alpha', 'compressed': True},
    'stealth_rgbinfo': {'mode': 'rgb',   'compressed': False},
    'stealth_rgbcomp': {'mode': 'rgb',   'compressed': True},
}

_MODE_SIG_BYTES: dict[str, dict[bytes, str]] = {
    'alpha': {
        b'stealth_pnginfo': 'stealth_pnginfo',
        b'stealth_pngcomp': 'stealth_pngcomp',
    },
    'rgb': {
        b'stealth_rgbinfo': 'stealth_rgbinfo',
        b'stealth_rgbcomp': 'stealth_rgbcomp',
    },
}


# ---------------------------------------------------------------------------
# 스테가노그래피 — 내부 헬퍼 (NumPy 벡터화 + 표준/레거시 호환)
# ---------------------------------------------------------------------------

def _compress(data: str) -> bytes:
    return gzip.compress(data.encode('utf-8'))


def _decompress(data: bytes) -> str:
    return gzip.decompress(data).decode('utf-8')


def _prepare_embed_bits(data: str, signature: str) -> np.ndarray:
    """임베딩할 표준 stealth 페이로드(15B 시그니처 + 32비트 길이 + 데이터)를 비트 배열로 변환한다."""
    is_compressed = STEALTH_SIGNATURES[signature]['compressed']
    payload = _compress(data) if is_compressed else data.encode('utf-8')
    sig_bytes = signature.encode('ascii')  # 정확히 15바이트 (표준 규격, NUL 패딩 없음)
    len_bytes = struct.pack('>I', len(payload) * 8)
    raw_bytes = sig_bytes + len_bytes + payload
    return np.unpackbits(np.frombuffer(raw_bytes, dtype=np.uint8))


def _flat_lsb_stream(
    arr: np.ndarray,
    mode: str,
    col_major: bool,
    max_bits: Optional[int] = None,
) -> np.ndarray:
    """
    이미지 배열에서 (alpha 또는 rgb) LSB 스트림(uint8 0/1)을 추출한다.
    max_bits가 지정되면 필요한 앞부분 픽셀만 슬라이싱해 비스테가노 이미지를 즉시 판별한다.
    """
    height, width = arr.shape[:2]
    if col_major:
        if mode == 'alpha':
            if max_bits is not None:
                cols = min(width, (max_bits + height - 1) // height)
                sub = arr[:, :cols, 3].T
            else:
                sub = arr[:, :, 3].T
            return (sub.reshape(-1) & 1)
        else:
            if max_bits is not None:
                cols = min(width, (max_bits + height * 3 - 1) // (height * 3))
                sub = arr[:, :cols, :3].transpose(1, 0, 2)
            else:
                sub = arr[:, :, :3].transpose(1, 0, 2)
            return (sub.reshape(-1) & 1)
    else:
        if mode == 'alpha':
            if max_bits is not None:
                rows = min(height, (max_bits + width - 1) // width)
                sub = arr[:rows, :, 3]
            else:
                sub = arr[:, :, 3]
            return (sub.reshape(-1) & 1)
        else:
            if max_bits is not None:
                rows = min(height, (max_bits + width * 3 - 1) // (width * 3))
                sub = arr[:rows, :, :3]
            else:
                sub = arr[:, :, :3]
            return (sub.reshape(-1) & 1)


def _extract_stealth_layout(
    arr: np.ndarray,
    mode: str,
    col_major: bool,
    sig_len: int,
) -> Optional[dict]:
    """지정된 픽셀 순회/시그니처 길이 레이아웃으로 stealth_pnginfo 추출을 시도한다."""
    height, width = arr.shape[:2]
    total_bits = height * width * (1 if mode == 'alpha' else 3)
    header_bits = (sig_len + 4) * 8
    if total_bits < header_bits:
        return None

    head = _flat_lsb_stream(arr, mode, col_major, max_bits=header_bits)
    if head.size < header_bits:
        return None

    header_bytes = np.packbits(head[:header_bits]).tobytes()
    sig_raw = header_bytes[:sig_len]
    sig_key = sig_raw if sig_len == 15 else sig_raw.rstrip(b'\x00')
    sig = _MODE_SIG_BYTES[mode].get(sig_key)
    if sig is None:
        return None

    bit_len = struct.unpack('>I', header_bytes[sig_len:sig_len + 4])[0]
    remaining_bits = total_bits - header_bits
    if bit_len <= 0 or bit_len > remaining_bits or (bit_len % 8) != 0:
        return None

    need_bits = header_bits + bit_len
    stream = _flat_lsb_stream(arr, mode, col_major, max_bits=need_bits)
    if stream.size < need_bits:
        return None

    payload_bytes = np.packbits(stream[header_bits:need_bits]).tobytes()
    is_compressed = STEALTH_SIGNATURES[sig]['compressed']
    try:
        data_str = (
            _decompress(payload_bytes)
            if is_compressed
            else payload_bytes.decode('utf-8', errors='strict')
        )
    except Exception:
        return None

    return {
        'signature':  sig,
        'mode':       mode,
        'compressed': is_compressed,
        'data':       data_str,
    }


# ---------------------------------------------------------------------------
# 스테가노그래피 — 공개 API
# ---------------------------------------------------------------------------

def embed_stealth_pnginfo(
    image: Image.Image,
    data: str,
    mode: str = 'alpha',
    compressed: bool = True,
) -> Image.Image:
    """
    표준 NovelAI / sd-webui-stealth-pnginfo 규격(열 우선, 15바이트 시그니처)으로
    LSB 스테가노그래피 데이터를 삽입한 새 PIL 이미지를 반환한다.
    """
    if mode not in ('alpha', 'rgb'):
        raise ValueError(f"Unsupported stealth mode: {mode}")

    if mode == 'alpha' and image.mode != 'RGBA':
        work_img = image.convert('RGBA')
    elif mode == 'rgb' and image.mode not in ('RGB', 'RGBA'):
        work_img = image.convert('RGB')
    else:
        work_img = image

    arr = np.array(work_img, dtype=np.uint8, copy=True)
    height, width = arr.shape[:2]
    capacity = height * width * (1 if mode == 'alpha' else 3)

    sig = f"stealth_{'png' if mode == 'alpha' else 'rgb'}{'comp' if compressed else 'info'}"
    bits = _prepare_embed_bits(data, sig)
    n_bits = int(bits.size)
    if n_bits > capacity:
        raise ValueError(
            f"Stealth payload ({n_bits} bits) exceeds image capacity ({capacity} bits)"
        )

    if mode == 'alpha':
        alpha_t = np.ascontiguousarray(arr[:, :, 3].T)
        flat = alpha_t.reshape(-1)
        flat[:n_bits] = (flat[:n_bits] & 0xFE) | bits
        arr[:, :, 3] = alpha_t.T
    else:
        rgb_t = np.ascontiguousarray(arr[:, :, :3].transpose(1, 0, 2))
        flat = rgb_t.reshape(-1)
        flat[:n_bits] = (flat[:n_bits] & 0xFE) | bits
        arr[:, :, :3] = rgb_t.transpose(1, 0, 2)

    return Image.fromarray(arr, mode=work_img.mode)


def extract_stealth_pnginfo(image: Image.Image) -> Optional[dict]:
    """
    이미지에서 LSB 스테가노그래피 데이터를 추출한다.
    표준 규격(열 우선, 15B 시그니처)을 우선 검사하고, 실패 시 레거시 규격(행 우선, 16B)으로 폴백한다.
    """
    if image.mode not in ('RGB', 'RGBA'):
        return None

    arr = np.asarray(image, dtype=np.uint8)
    modes = ('alpha', 'rgb') if image.mode == 'RGBA' else ('rgb',)

    # 1. 표준 규격 (열 우선, 15바이트 시그니처)
    for m in modes:
        res = _extract_stealth_layout(arr, m, col_major=True, sig_len=15)
        if res is not None:
            return res

    # 2. 레거시 폴백 (행 우선, 16바이트 NUL-패딩 시그니처)
    for m in modes:
        res = _extract_stealth_layout(arr, m, col_major=False, sig_len=16)
        if res is not None:
            return res

    return None


def detect_steganography_methods(image: Image.Image) -> List[str]:
    """이미지에 사용된 스테가노그래피 방식 목록을 반환한다."""
    methods: list[str] = []
    if extract_stealth_pnginfo(image) is not None:
        methods.append('stealth_pnginfo')
    return methods


# ---------------------------------------------------------------------------
# 메타데이터 — 상수
# ---------------------------------------------------------------------------

#: extract_all_metadata 반환 딕셔너리 기본 구조
METADATA_STRUCTURE: dict = {
    'source_info':        {},
    'standard_metadata':  {},
    'steganography_data': {},
    'ai_generation_info': {},
    'preservation_status': {},
}


# ---------------------------------------------------------------------------
# 메타데이터 — 추출
# ---------------------------------------------------------------------------

def extract_exif_data(image: Image.Image) -> Optional[dict]:
    """PIL 이미지 객체에서 EXIF 데이터를 추출한다."""
    try:
        raw = image.info.get('exif')
        if raw:
            return piexif.load(raw)
    except Exception:
        pass
    return None


def extract_png_text_chunks(image: Image.Image) -> dict:
    """PIL 이미지 객체에서 PNG tEXt/iTXt 청크를 추출한다."""
    if not hasattr(image, 'text') or not image.text:
        return {}
    return dict(image.text)


def extract_all_metadata_from_image(img: Image.Image, image_path: str = '') -> dict:
    """
    이미 열려 있는 PIL Image 객체에서 모든 메타데이터를 추출한다.
    (변환 엔진이 파일을 한 번만 열도록 공유하기 위해 사용)
    """
    metadata: dict = {k: v.copy() if isinstance(v, dict) else v
                      for k, v in METADATA_STRUCTURE.items()}
    fmt_upper = (img.format or '').upper()
    metadata['source_info'] = {
        'file_path':  image_path,
        'format':     img.format,
        'dimensions': img.size,
        'color_mode': img.mode,
    }

    metadata['standard_metadata'] = {
        'exif':         extract_exif_data(img),
        'png_text':     extract_png_text_chunks(img),
        'xmp':          None,   # 미구현 (확장 예정)
        'iptc':         {},
        'jpeg_comment': img.info.get('comment', ''),
    }

    # 손실 포맷(JPEG)에는 LSB 스테가노그래피가 살아남지 않으므로 풀 디코드를 건너뛴다.
    if fmt_upper not in ('JPEG', 'JPG'):
        metadata['steganography_data'] = extract_stealth_pnginfo(img)
    else:
        metadata['steganography_data'] = None

    raw_data, detected_tool = detect_ai_generator_type(metadata)
    metadata['ai_generation_info'] = {
        'detected_tool': detected_tool,
        'raw_data':      raw_data,
        'parameters':    parse_ai_parameters(raw_data, detected_tool),
    }
    return metadata


def extract_all_metadata(image_path: str) -> Optional[dict]:
    """
    이미지 파일에서 가능한 모든 메타데이터를 추출한다.

    Returns:
        메타데이터 딕셔너리, 파일 읽기 실패 시 None.
    """
    try:
        with Image.open(image_path) as img:
            return extract_all_metadata_from_image(img, image_path)
    except OSError as e:
        logger.error(f"메타데이터 추출 실패: {image_path} — {e}", module='metadata')
        return None


# ---------------------------------------------------------------------------
# 메타데이터 — AI 생성 도구 감지 / 파싱
# ---------------------------------------------------------------------------

def detect_ai_generator_type(metadata: dict) -> Tuple[Optional[str], str]:
    """
    메타데이터를 분석해 AI 생성 도구를 감지한다.

    Returns:
        (raw_data, detected_tool) 튜플.
        감지 실패 시 (None, 'unknown').
    """
    png_text = metadata.get('standard_metadata', {}).get('png_text', {})

    if 'parameters' in png_text:        # Stable Diffusion WebUI (A1111)
        return png_text['parameters'], 'webui'
    if 'prompt' in png_text:            # ComfyUI
        return png_text['prompt'], 'comfyui'

    stealth = metadata.get('steganography_data')
    if stealth and stealth.get('data'):
        return stealth['data'], 'stealth_pnginfo'

    return None, 'unknown'


def parse_ai_parameters(raw_data: Optional[str], generator_type: str) -> dict:
    """
    AI 생성 파라미터 문자열을 파싱한다.
    현재는 raw 문자열을 그대로 보존하며, 향후 포맷별 파서를 추가할 수 있다.
    """
    if not raw_data:
        return {}
    return {'raw': raw_data}


# ---------------------------------------------------------------------------
# 메타데이터 — 저장 옵션 준비
# ---------------------------------------------------------------------------

def prepare_save_options(
    source_metadata: dict,
    target_format: str,
    settings: dict,
) -> dict:
    """
    PIL Image.save() 에 전달할 메타데이터 관련 키워드 인자를 준비한다.

    Args:
        source_metadata: extract_all_metadata() 반환값
        target_format:   저장 포맷 문자열 (예: 'PNG', 'WEBP', 'JPG')
        settings:        converter metadata_settings 딕셔너리

    Returns:
        save() 에 전달할 kwargs 딕셔너리
    """
    save_opts: dict = {}
    if not source_metadata:
        return save_opts
    if isinstance(settings, dict) and not settings.get('preserve_enabled', True):
        return save_opts

    fmt = target_format.upper().replace('JPEG', 'JPG')
    standard = source_metadata.get('standard_metadata', {})

    # 1. EXIF 보존 (JPEG / WEBP / PNG 공통)
    exif_data = standard.get('exif')
    if exif_data and fmt in ('JPG', 'JPEG', 'WEBP', 'PNG'):
        try:
            exif_copy = copy.deepcopy(exif_data)
            # CFAPattern/SceneType(41729)이 int로 파싱되면 piexif.dump가 ValueError를 일으키므로 제거
            if isinstance(exif_copy.get('Exif'), dict) and 41729 in exif_copy['Exif']:
                if not isinstance(exif_copy['Exif'][41729], bytes):
                    del exif_copy['Exif'][41729]
            save_opts['exif'] = piexif.dump(exif_copy)
        except Exception:
            pass

    # 1.5 JPEG 코멘트 보존
    if fmt == 'JPG':
        comment = standard.get('jpeg_comment')
        if isinstance(comment, str) and comment:
            save_opts['comment'] = comment.encode('utf-8')
        elif isinstance(comment, (bytes, bytearray)) and comment:
            save_opts['comment'] = bytes(comment)

    # 2. PNG 텍스트 청크 보존 (PNG 전용)
    if fmt == 'PNG':
        pnginfo   = PngInfo()
        png_text  = standard.get('png_text', {})
        for key, value in png_text.items():
            pnginfo.add_text(key, str(value))

        # stealth_pnginfo 원본이 있고 parameters 키가 없으면 추가
        ai_info = source_metadata.get('ai_generation_info', {})
        if ai_info.get('detected_tool') == 'stealth_pnginfo' and 'parameters' not in png_text:
            pnginfo.add_text('parameters', ai_info.get('raw_data', ''))

        save_opts['pnginfo'] = pnginfo

    return save_opts


# ---------------------------------------------------------------------------
# 유틸 (하위 호환 / 미래 확장용)
# ---------------------------------------------------------------------------

def calculate_preservation_compatibility(
    source_format: str,
    target_format: str,
) -> dict:
    """소스↔대상 포맷 간 메타데이터 보존 호환성을 반환한다. (확장 예정)"""
    return {'estimated_loss': 0.5}


def merge_metadata_sources(metadata_dict: dict) -> dict:
    """여러 소스에서 추출한 메타데이터를 병합한다. (확장 예정)"""
    return metadata_dict


def preserve_metadata_to_target(
    source_metadata: dict,
    target_image: Image.Image,
    target_format: str,
    settings: dict,
) -> bool:
    """(Deprecated) 대신 prepare_save_options()를 사용한다. 원본 호환성을 위해 유지."""
    return True


# ---------------------------------------------------------------------------
# 스테가노그래피 — 커스텀 방식 플레이스홀더 (원본 미구현, 향후 확장용)
# ---------------------------------------------------------------------------

def extract_custom_steganography(image: Image.Image, method: str) -> bytes:
    """커스텀 스테가노그래피 방식으로 데이터를 추출한다. (미구현 — 향후 확장용)"""
    print(f"Function 'extract_custom_steganography' for method {method} is not implemented yet.")
    return b''


def embed_custom_steganography(image: Image.Image, data: bytes, method: str) -> Image.Image:
    """커스텀 스테가노그래피 방식으로 데이터를 임베딩한다. (미구현 — 향후 확장용)"""
    print(f"Function 'embed_custom_steganography' for method {method} is not implemented yet.")
    return image


def verify_steganography_integrity(image: Image.Image, expected_data: str) -> bool:
    """스테가노그래피 데이터의 무결성을 검증한다. (미구현 — 향후 확장용)"""
    print("Function 'verify_steganography_integrity' is not implemented yet.")
    return False
