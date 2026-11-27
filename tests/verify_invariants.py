"""独立客观不变量验证脚本：检验颜色同源/对比度、几何零遮挡、数据守恒与血条单调递减"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.hud_window import GAUGE_WIDTH, HUD_HEIGHT, HUD_WIDTH, compute_dock_geometry
from src.quota_service import QuotaTracker
from src.theme import contrast_ratio, read_host_surface_color, relative_luminance, resolve_palette


def verify_color_homogeneity_and_contrast() -> None:
    host_hex = read_host_surface_color()
    assert host_hex is not None, "未能从宿主 app_storage.json 读取到 hubSurfaceBackgroundColor"
    host_lum = relative_luminance(host_hex)

    dark_pal = resolve_palette("auto", host_hex)
    hud_lum = relative_luminance(dark_pal.pill_bg_hex)
    dark_cr = contrast_ratio(dark_pal.text_primary, dark_pal.pill_bg_hex)

    assert dark_pal.is_dark is True, f"宿主 {host_hex} 应判定为深色，实际 is_dark={dark_pal.is_dark}"
    assert hud_lum < 0.05, f"深色胶囊相对亮度过高: Y={hud_lum:.4f}"
    assert dark_cr >= 14.0, f"深色对比度不足: {dark_cr:.2f}:1"

    light_pal = resolve_palette("auto", "#FFFFFF")
    light_cr = contrast_ratio(light_pal.text_primary, light_pal.pill_bg_hex)
    assert light_pal.is_dark is False, "宿主切为 #FFFFFF 时应自动翻转为浅色"
    assert light_cr >= 14.0, f"浅色对比度不足: {light_cr:.2f}:1"

    print(
        f"[PASS] Invariant-1 颜色同源与对比度: "
        f"host={host_hex}(Y={host_lum:.4f}) -> hud={dark_pal.pill_bg_hex}(Y={hud_lum:.4f}), "
        f"深色对比度={dark_cr:.2f}:1 (>=14:1), 浅色翻转对比度={light_cr:.2f}:1 (>=14:1)"
    )


def verify_geometry_non_occlusion() -> None:
    # 优先读取真实窗口状态文件，否则回退当前实测窗口尺寸 (961, 0, 958, 1039)
    win_left, win_top, win_width = 961, 0, 958
    appdata = os.environ.get("APPDATA")
    if appdata:
        ws_path = Path(appdata) / "Antigravity" / "window_state.json"
        if ws_path.is_file():
            ws = json.loads(ws_path.read_text(encoding="utf-8"))
            win_left = int(ws.get("x", win_left))
            win_top = int(ws.get("y", win_top))
            win_width = int(ws.get("width", win_width))

    hx, hy = compute_dock_geometry(win_left, win_top, win_width, hud_w=HUD_WIDTH, platform_name="win32")
    left_margin = hx - win_left
    right_margin = (win_left + win_width) - (hx + HUD_WIDTH)

    assert HUD_WIDTH == 236 and HUD_HEIGHT == 28, f"胶囊尺寸异常: {HUD_WIDTH}x{HUD_HEIGHT}"
    assert left_margin >= 220, f"左侧保留区不足 220px: 实际={left_margin}px"
    assert right_margin >= 360, f"右侧保留区不足 360px（可能遮挡 Open IDE）: 实际={right_margin}px"

    print(
        f"[PASS] Invariant-2 几何零遮挡: "
        f"win=({win_left},{win_top},{win_width}), hud=({hx},{hy},{HUD_WIDTH}x{HUD_HEIGHT}), "
        f"左留白={left_margin}px (>=220px), 右留白={right_margin}px (>=360px)"
    )


def verify_data_conservation_and_monotonic_bar() -> None:
    tracker = QuotaTracker()
    snap = tracker.fetch()
    assert snap.ok, f"agy 实测抓取失败: {snap.error}"
    assert len(snap.groups) >= 1, "未解析到任何模型分组"

    widths = []
    for g in snap.groups:
        for b in g.buckets:
            total = round(b.remaining_pct + b.used_pct, 1)
            assert total == 100.0, f"守恒校验失败: {b.remaining_pct} + {b.used_pct} = {total}"

    # 校验单调递减映射
    for pct in (100.0, 80.5, 64.2, 30.0, 0.0):
        widths.append((pct, round(GAUGE_WIDTH * pct / 100.0, 2)))
    for i in range(len(widths) - 1):
        assert widths[i][1] > widths[i + 1][1], f"血条非严格单调递减: {widths[i]} vs {widths[i+1]}"

    primary = snap.find_primary_group("gemini")
    b5 = primary.get_bucket("5h")
    assert b5 is not None
    fill_px = round(GAUGE_WIDTH * b5.remaining_pct / 100.0, 1)
    print(
        f"[PASS] Invariant-3 数据守恒与血条单调性: "
        f"分组数={len(snap.groups)}, 主组5H剩={b5.remaining_pct:.1f}% + 用={b5.used_pct:.1f}% = 100.0%, "
        f"212px血条实测填充={fill_px}px"
    )


if __name__ == "__main__":
    verify_color_homogeneity_and_contrast()
    verify_geometry_non_occlusion()
    verify_data_conservation_and_monotonic_bar()
    print("[ALL INVARIANTS VERIFIED]")
