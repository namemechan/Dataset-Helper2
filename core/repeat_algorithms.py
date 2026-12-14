"""Dataset repeat selection algorithms used by the analyzer tab."""
from __future__ import annotations

import math
import statistics
from typing import Dict, List, Optional


_MAX_SEARCH = 4096
_EPS = 1e-9


def _steps_and_waste(buckets: Dict[str, int], repeat: int, batch_total: int) -> tuple[int, int]:
    """Return total bucket steps and empty batch slots for one folder."""
    steps = 0
    waste = 0
    for count in buckets.values():
        if count <= 0:
            continue
        bucket_total = count * repeat
        bucket_steps = (bucket_total + batch_total - 1) // batch_total
        steps += bucket_steps
        waste += bucket_steps * batch_total - bucket_total
    return steps, waste


def _target(folders: List[Dict], batch_total: int, mode: str) -> Optional[float]:
    base_steps = [
        _steps_and_waste(folder['buckets'], 1, batch_total)[0]
        for folder in folders
    ]
    valid_steps = [steps for steps in base_steps if steps > 0]
    if not valid_steps:
        return None
    if mode == 'mean':
        return sum(valid_steps) / len(valid_steps)
    if mode == 'geomean':
        return math.exp(sum(math.log(steps) for steps in valid_steps) / len(valid_steps))
    return float(statistics.median(valid_steps))


def _solve(
    folders: List[Dict],
    batch_total: int,
    target: float,
    factor: float,
    max_repeat: Optional[int],
) -> List[int]:
    """Find a per-folder repeat using actual bucket steps and waste slots."""
    cap = _MAX_SEARCH if max_repeat is None else min(max(1, int(max_repeat)), _MAX_SEARCH)
    tolerance = math.log(factor) if factor > 1.0 else 0.0
    repeats: List[int] = []

    for folder in folders:
        buckets = folder['buckets']
        count = sum(value for value in buckets.values() if value > 0)
        if count <= 0:
            repeats.append(1)
            continue

        approximate = target * batch_total / count
        upper = min(cap, max(2 * batch_total, math.ceil(approximate * max(2.0, factor)) + batch_total))
        upper = max(1, upper)

        best_in_range = None  # (waste slots, step deviation, repeat)
        best_near = None      # (step deviation, waste slots, repeat)
        for repeat in range(1, upper + 1):
            steps, waste = _steps_and_waste(buckets, repeat, batch_total)
            if steps <= 0:
                continue
            deviation = abs(math.log(steps / target))
            near_key = (deviation, waste, repeat)
            if best_near is None or near_key < best_near:
                best_near = near_key
            if tolerance > _EPS and deviation <= tolerance + _EPS:
                in_range_key = (waste, deviation, repeat)
                if best_in_range is None or in_range_key < best_in_range:
                    best_in_range = in_range_key

        chosen = best_in_range or best_near
        repeats.append(chosen[2] if chosen else 1)

    return repeats


def _run(
    folders: List[Dict],
    batch_total: int,
    mode: str,
    factor: float,
    max_repeat: Optional[int],
) -> List[int]:
    if not folders:
        return []
    if batch_total <= 0:
        return [1] * len(folders)
    target = _target(folders, batch_total, mode)
    if target is None:
        return [1] * len(folders)
    return _solve(folders, batch_total, target, factor, max_repeat)


def calculate_recommend_repeats(
    folders: List[Dict], batch_total: int, max_repeat: Optional[int] = None,
) -> List[int]:
    """Target median base steps; minimize waste slots within ±15% of target."""
    return _run(folders, batch_total, 'median', 1.15, max_repeat)


def calculate_optimal_repeats(
    folders: List[Dict], batch_total: int, max_repeat: Optional[int] = None,
    tolerance: float = 2.0,
) -> List[int]:
    """Minimize waste slots within target/tolerance .. target*tolerance."""
    if not math.isfinite(tolerance) or tolerance < 1.0:
        raise ValueError('tolerance must be a finite value greater than or equal to 1')
    return _run(folders, batch_total, 'median', float(tolerance), max_repeat)


def calculate_equalize_repeats(
    folders: List[Dict], batch_total: int, max_repeat: Optional[int] = None,
    target_mode: str = 'mean',
) -> List[int]:
    """Match mean (or geometric mean) base steps; break ties by waste slots."""
    if target_mode not in ('mean', 'geomean'):
        raise ValueError("target_mode must be 'mean' or 'geomean'")
    return _run(folders, batch_total, target_mode, 1.0, max_repeat)


def calculate_stable_average_repeats(
    folders: List[Dict],
    batch_total: int = 0,
    max_repeat: int = 10,
    fence_k: float = 1.5,
) -> List[int]:
    """Match image counts to a Tukey upper-fence-clipped mean, capped at max_repeat.

    ``batch_total`` is accepted to keep a common caller shape; this algorithm is
    based on image counts and does not use batch or bucket waste.
    """
    del batch_total
    if not folders:
        return []

    counts = [sum(count for count in f['buckets'].values() if count > 0) for f in folders]
    valid = [count for count in counts if count > 0]
    if not valid:
        return [1] * len(folders)

    cap = max(1, int(max_repeat))
    if len(valid) >= 2:
        q1, _, q3 = statistics.quantiles(valid, n=4, method='inclusive')
        upper_fence = q3 + max(0.0, float(fence_k)) * (q3 - q1)
    else:
        upper_fence = float(valid[0])
    target = sum(min(count, upper_fence) for count in valid) / len(valid)

    repeats: List[int] = []
    for count in counts:
        if count <= 0:
            repeats.append(1)
            continue
        repeats.append(min(range(1, cap + 1), key=lambda repeat: (abs(count * repeat - target), repeat)))
    return repeats
