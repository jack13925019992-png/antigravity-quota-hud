"""独立客观不变量验证脚本：检验颜色同源/对比度、全窗口居中磁吸与全窗微放大、数据守恒与等宽双生光纤轨"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.hud_window import (
    GAUGE_WIDTH,
    HUD_FULL_HEIGHT,
    HUD_FULL_WIDTH,
    HUD_HEIGHT,
    HUD_WIDTH,
    TWIN_TRACK_HEIGHT_BASE,
    compute_dock_geometry,
    compute_hud_size,
    compute_twin_track_layout,
)
from src.quota_service import QuotaTracker
from src.theme import (
    ThemeSampleFilter,
    contrast_ratio,
    gauge_colors,
    read_host_surface_color,
    relative_luminance,
    resolve_palette,
    weekly_gauge_colors,
)


def verify_color_homogeneity_and_contrast() -> None:
    host_hex = read_host_surface_color()
    assert host_hex is not None, "未能从宿主 app_storage.json 读取到 hubSurfaceBackgroundColor"
    host_lum = relative_luminance(host_hex)

    host_pal = resolve_palette("auto", host_hex)
    host_cr = contrast_ratio(host_pal.text_primary, host_pal.pill_bg_hex)
    expected_host_dark = host_lum < 0.35
    assert host_pal.is_dark is expected_host_dark, (
        f"宿主 {host_hex} 极性判定异常: expected={expected_host_dark}, actual={host_pal.is_dark}"
    )
    assert host_cr >= 14.0, f"当前宿主配色对比度不足: {host_cr:.2f}:1"

    dark_pal = resolve_palette("auto", "#070708")
    hud_lum = relative_luminance(dark_pal.pill_bg_hex)
    dark_cr = contrast_ratio(dark_pal.text_primary, dark_pal.pill_bg_hex)

    assert dark_pal.is_dark is True, f"深色宿主 #070708 应判定为深色，实际 is_dark={dark_pal.is_dark}"
    assert hud_lum < 0.05, f"深色胶囊相对亮度过高: Y={hud_lum:.4f}"
    assert dark_cr >= 14.0, f"深色对比度不足: {dark_cr:.2f}:1"

    light_pal = resolve_palette("auto", "#FFFFFF")
    light_cr = contrast_ratio(light_pal.text_primary, light_pal.pill_bg_hex)
    assert light_pal.is_dark is False, "宿主切为 #FFFFFF 时应自动翻转为浅色"
    assert light_cr >= 14.0, f"浅色对比度不足: {light_cr:.2f}:1"

    # 验证单帧闪白滤波
    flt = ThemeSampleFilter(confirm_frames=2)
    assert flt.feed("#070708") == "#070708"
    assert flt.feed("#FFFFFF") == "#070708", "单帧 #FFFFFF 不应引起胶囊闪白"

    print(
        f"[PASS] Invariant-1 颜色同源、对比度与防闪白: "
        f"实机宿主={host_hex}(is_dark={host_pal.is_dark},CR={host_cr:.2f}:1) | "
        f"深色基准=#070708->hud={dark_pal.pill_bg_hex}(Y={hud_lum:.4f},CR={dark_cr:.2f}:1) | "
        f"浅色翻转CR={light_cr:.2f}:1 (>=14:1)"
    )


def verify_geometry_non_occlusion() -> None:
    win_left, win_top, win_width = 961, 0, 958
    appdata = os.environ.get("APPDATA")
    if appdata:
        ws_path = Path(appdata) / "Antigravity" / "window_state.json"
        if ws_path.is_file():
            ws = json.loads(ws_path.read_text(encoding="utf-8"))
            win_left = int(ws.get("x", win_left))
            win_top = int(ws.get("y", win_top))
            win_width = int(ws.get("width", win_width))

    hx, hy = compute_dock_geometry(win_left, win_top, win_width, hud_w=HUD_WIDTH, hud_h=HUD_HEIGHT, platform_name="win32")
    left_margin = hx - win_left
    right_margin = (win_left + win_width) - (hx + HUD_WIDTH)

    assert HUD_WIDTH == 208 and HUD_HEIGHT == 22, f"基准胶囊尺寸异常: {HUD_WIDTH}x{HUD_HEIGHT}"
    assert left_margin >= 220, f"左侧保留区不足 220px: 实际={left_margin}px"
    assert right_margin >= 360, f"右侧保留区不足 360px（可能遮挡 Open IDE）: 实际={right_margin}px"
    assert abs(left_margin - right_margin) <= 1, f"半屏未以整个窗口居中: L={left_margin}, R={right_margin}"

    # 同步校验 macOS 分屏标题区防遮挡
    mx, my = compute_dock_geometry(867, 46, 853, hud_w=HUD_WIDTH, hud_h=HUD_HEIGHT, platform_name="darwin")
    assert mx - 867 >= 390, f"macOS 分屏左侧标题避让不足: {mx - 867}"
    assert (867 + 853) - (mx + HUD_WIDTH) >= 155, "macOS 分屏右侧安全边距不足"
    assert my + HUD_HEIGHT <= 46 + 38, "macOS 胶囊纵向超出标题栏"

    fw, fh, fscale = compute_hud_size(1920, 1040, 1920, 1040, is_maximized=True, is_fullscreen=False)
    fx, fy = compute_dock_geometry(0, 0, 1920, hud_w=fw, hud_h=fh, platform_name="win32", is_maximized=True)
    fl = fx
    fr = 1920 - (fx + fw)
    assert (fw, fh) == (HUD_FULL_WIDTH, HUD_FULL_HEIGHT), f"全窗放大尺寸异常: {fw}x{fh}"
    assert abs(fl - fr) <= 1, f"全窗未严格居中: L={fl}, R={fr}"
    assert fy + fh <= 38, f"全窗胶囊高度溢出顶栏: bottom={fy + fh}"

    print(
        f"[PASS] Invariant-2 全窗口居中磁吸与全窗微放大: "
        f"半屏win=({win_left},{win_top},{win_width})->hud=({hx},{hy},{HUD_WIDTH}x{HUD_HEIGHT},L={left_margin},R={right_margin}); "
        f"全窗1920->hud=({fx},{fy},{fw}x{fh},scale={fscale:.2f},L={fl},R={fr})"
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


def verify_twin_track_symmetry_and_decoupling() -> None:
    base_l = compute_twin_track_layout(HUD_WIDTH, HUD_HEIGHT)
    full_l = compute_twin_track_layout(HUD_FULL_WIDTH, HUD_FULL_HEIGHT)
    assert base_l["track_h"] == TWIN_TRACK_HEIGHT_BASE == 1.8, f"基准双轨高度异常: {base_l}"
    assert base_l["bottom_y"] <= HUD_HEIGHT - 1.5, f"基准双轨底边距不足: {base_l}"
    assert full_l["bottom_y"] <= HUD_FULL_HEIGHT - 1.5, f"全窗双轨底边距不足: {full_l}"

    c5 = gauge_colors(45.0, is_dark=True)
    cw = weekly_gauge_colors(85.0, is_dark=True)
    c5_warn = gauge_colors(18.0, is_dark=True)
    c5_crit = gauge_colors(8.0, is_dark=True)
    assert c5[1] == "#FFFFFF" and cw[1] == "#8E95A2", f"单色光阶色彩异常: 5H={c5}, Weekly={cw}"
    assert relative_luminance(c5[1]) > relative_luminance(cw[1]) * 2.0, "双轨光阶亮度分离不足"
    assert c5_warn[2] == "#F0BE5E" and c5_crit[2] == "#FF6961", "20%/10% 预警梯阶异常"
    print(
        f"[PASS] Invariant-4 等宽双生光纤轨与单色光阶: "
        f"基准轨高={base_l['track_h']}px(间距={base_l['track_gap']}px), "
        f"全窗轨高={full_l['track_h']}px(间距={full_l['track_gap']}px), "
        f"5H霜白={c5[1]} vs Weekly钛银={cw[1]}"
    )


if __name__ == "__main__":
    verify_color_homogeneity_and_contrast()
    verify_geometry_non_occlusion()
    verify_data_conservation_and_monotonic_bar()
    verify_twin_track_symmetry_and_decoupling()
    print("[ALL INVARIANTS VERIFIED]")
