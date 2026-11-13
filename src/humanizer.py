import math
import random
import time
from typing import List, Optional, Tuple

HUMANIZER_CONFIG = {
    "enabled": True,
    "combo_safe_mode": True,           # 连招保护模式：防止随机延迟破坏外部角色代码的卡帧/合轴
    "enable_mouse_trajectory": True,   # 非战斗 UI 状态下启用贝塞尔平滑移动轨迹
    "enable_reaction_delay": True,     # 状态跳变点启用人类视觉反应延迟
    "enable_burst_input": True,        # 关键交互启用随机连按
    "enable_fatigue_break": True,      # 连续运行防疲劳随机暂停
    "fatigue_interval_minutes": (35.0, 55.0),
    "fatigue_break_seconds": (45.0, 150.0),
}

_last_mouse_pos: Tuple[int, int] = (960, 540)


def truncated_gauss(mu: float, sigma: float, low: float, high: float) -> float:
    """生成严格位于 [low, high] 区间内的截断正态分布随机数。"""
    if low >= high:
        return float(low)
    for _ in range(6):
        val = random.gauss(mu, sigma)
        if low <= val <= high:
            return val
    return max(low, min(high, random.gauss(mu, sigma)))


def jitter_sleep_time(base_seconds: float, in_combat_combo: bool = False) -> float:
    """
    对 sleep 等待时间施加拟人化正态抖动。
    - 当处于连招中 (in_combat_combo=True) 或 base_seconds < 0.35s 时：
      仅施加 +2ms ~ +9ms 的极小微抖动，防止破坏排轴与后摇取消。
    - 常规等待时：施加 +8% ~ +22% 的正向偏态抖动。
    """
    if base_seconds <= 0 or not HUMANIZER_CONFIG.get("enabled", True):
        return max(0.0, float(base_seconds))

    if (in_combat_combo and HUMANIZER_CONFIG.get("combo_safe_mode", True)) or base_seconds < 0.35:
        add_low = 0.002
        add_high = min(0.009, max(0.004, base_seconds * 0.06))
        mu_add = (add_low + add_high) * 0.5
        sigma_add = (add_high - add_low) / 3.0
        return base_seconds + truncated_gauss(mu_add, sigma_add, add_low, add_high)

    low = base_seconds * 1.02
    high = base_seconds * 1.22 + 0.010
    mu = base_seconds * 1.10
    sigma = (high - low) / 3.5
    return truncated_gauss(mu, sigma, low, high)


def random_hold_time(default_down_time: float = 0.02, in_combat_combo: bool = False) -> float:
    """
    随机化按键或鼠标按下的持续时间 (Hold Time)。
    """
    if not HUMANIZER_CONFIG.get("enabled", True):
        return float(default_down_time)

    if default_down_time <= 0.045:
        if in_combat_combo and HUMANIZER_CONFIG.get("combo_safe_mode", True):
            return truncated_gauss(0.031, 0.005, 0.022, 0.044)
        return truncated_gauss(0.062, 0.016, 0.036, 0.115)
    else:
        # 长按/重击保护：保证不低于原定时间的 98%
        low = default_down_time * 0.98
        high = default_down_time * 1.08
        mu = default_down_time * 1.02
        sigma = (high - low) / 3.5
        return truncated_gauss(mu, sigma, low, high)


def randomize_point(
    x: int, y: int, width: int = 1920, height: int = 1080, radius_ratio: float = 0.008
) -> Tuple[int, int]:
    """对单一像素坐标点施加二维截断高斯偏移。"""
    if not HUMANIZER_CONFIG.get("enabled", True):
        return int(x), int(y)

    radius = max(3.0, min(width, height) * radius_ratio)
    sigma = radius / 2.5
    dx = truncated_gauss(0.0, sigma, -radius, radius)
    dy = truncated_gauss(0.0, sigma, -radius, radius)
    nx = max(1, min(width - 2, int(round(x + dx))))
    ny = max(1, min(height - 2, int(round(y + dy))))
    return nx, ny


def randomize_box_point(
    x: int, y: int, w: int, h: int, shrink_margin: float = 0.20
) -> Tuple[int, int]:
    """在矩形 Box 内部按二维截断高斯分布采样点击坐标，消除绝对中心点击特征。"""
    if w <= 2 or h <= 2 or not HUMANIZER_CONFIG.get("enabled", True):
        return int(x + w / 2), int(y + h / 2)

    margin_x = max(1.0, w * shrink_margin)
    margin_y = max(1.0, h * shrink_margin)
    low_x, high_x = x + margin_x, x + w - margin_x
    low_y, high_y = y + margin_y, y + h - margin_y
    cx, cy = x + w / 2.0, y + h / 2.0
    sigma_x, sigma_y = max(1.0, w / 6.0), max(1.0, h / 6.0)

    rx = int(round(truncated_gauss(cx, sigma_x, low_x, high_x)))
    ry = int(round(truncated_gauss(cy, sigma_y, low_y, high_y)))
    return rx, ry


def generate_human_trajectory(
    end_x: int, end_y: int, start_pos: Optional[Tuple[int, int]] = None
) -> List[Tuple[int, int, float]]:
    """
    使用带随机控制点偏移的三阶贝塞尔曲线生成拟人鼠标轨迹 [(x, y, sleep_sec), ...]。
    """
    global _last_mouse_pos
    sx, sy = start_pos if start_pos is not None else _last_mouse_pos
    _last_mouse_pos = (int(end_x), int(end_y))

    dist = math.hypot(end_x - sx, end_y - sy)
    if dist < 18 or not HUMANIZER_CONFIG.get("enable_mouse_trajectory", True):
        return [(int(end_x), int(end_y), 0.0)]

    steps = max(4, min(10, int(dist / 95) + 4))
    total_time = truncated_gauss(0.052, 0.012, 0.030, 0.085)

    # 构造两个带法向随机偏移的控制点
    nx = -(end_y - sy) / dist
    ny = (end_x - sx) / dist
    offset1 = truncated_gauss(0, dist * 0.12, -dist * 0.25, dist * 0.25)
    offset2 = truncated_gauss(0, dist * 0.12, -dist * 0.25, dist * 0.25)

    cp1x = sx + (end_x - sx) * 0.33 + nx * offset1
    cp1y = sy + (end_y - sy) * 0.33 + ny * offset1
    cp2x = sx + (end_x - sx) * 0.66 + nx * offset2
    cp2y = sy + (end_y - sy) * 0.66 + ny * offset2

    points: List[Tuple[int, int, float]] = []
    for i in range(1, steps + 1):
        t = i / steps
        # Ease-in-out 参数重映射
        u = t * t * (3.0 - 2.0 * t)
        inv = 1.0 - u
        bx = (
            (inv ** 3) * sx
            + 3 * (inv ** 2) * u * cp1x
            + 3 * inv * (u ** 2) * cp2x
            + (u ** 3) * end_x
        )
        by = (
            (inv ** 3) * sy
            + 3 * (inv ** 2) * u * cp1y
            + 3 * inv * (u ** 2) * cp2y
            + (u ** 3) * end_y
        )
        step_sleep = (total_time / steps) * truncated_gauss(1.0, 0.15, 0.7, 1.3)
        points.append((int(round(bx)), int(round(by)), step_sleep))

    points[-1] = (int(end_x), int(end_y), points[-1][2])
    return points


def get_reaction_delay(scene: str = "normal") -> float:
    """获取状态切换时的视觉反应延迟（秒）。"""
    if not HUMANIZER_CONFIG.get("enabled", True) or not HUMANIZER_CONFIG.get("enable_reaction_delay", True):
        return 0.0
    if scene == "fast":
        return truncated_gauss(0.115, 0.022, 0.080, 0.160)
    return truncated_gauss(0.165, 0.030, 0.110, 0.235)


def get_burst_count(prob_double: float = 0.30, prob_triple: float = 0.05) -> Tuple[int, float]:
    """返回 (按键次数, 每次连按之间的间隔秒数)。"""
    if not HUMANIZER_CONFIG.get("enabled", True) or not HUMANIZER_CONFIG.get("enable_burst_input", True):
        return 1, 0.0
    r = random.random()
    interval = truncated_gauss(0.072, 0.015, 0.048, 0.110)
    if r < prob_triple:
        return 3, interval
    if r < prob_triple + prob_double:
        return 2, interval
    return 1, 0.0
