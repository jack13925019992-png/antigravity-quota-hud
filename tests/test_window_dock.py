"""跨平台居中磁吸、全窗比例缩放、顶栏遮挡判定与磁吸力场单元测试"""
from __future__ import annotations

import unittest

from src.hud_window import (
    HUD_FULL_HEIGHT,
    HUD_FULL_WIDTH,
    HUD_HEIGHT,
    HUD_MAX_HEIGHT,
    HUD_MAX_WIDTH,
    HUD_WIDTH,
    TWIN_TRACK_HEIGHT_BASE,
    compute_dock_geometry,
    compute_hud_size,
    compute_magnetic_drag_preview,
    compute_twin_track_layout,
)
from src.theme import (
    ThemeSampleFilter,
    gauge_colors,
    relative_luminance,
    status_dot_color,
    weekly_gauge_colors,
)
from src.window_dock import classify_window_expansion, is_topbar_occluded_by_rects


class MagneticDockAndScalingTest(unittest.TestCase):
    def test_half_screen_exact_window_center_win32_and_macos(self) -> None:
        # Windows 960px 半屏窗口：严格居于整个窗口正中心，且同时满足左右安全避让
        hx, hy = compute_dock_geometry(
            960, 0, 960, hud_w=HUD_WIDTH, hud_h=HUD_HEIGHT, platform_name="win32"
        )
        left_margin = hx - 960
        right_margin = (960 + 960) - (hx + HUD_WIDTH)
        self.assertEqual(left_margin, right_margin)
        self.assertEqual(hx, 960 + (960 - HUD_WIDTH) // 2)
        self.assertEqual(hy, (38 - HUD_HEIGHT) // 2)
        self.assertGreaterEqual(left_margin, 220)
        self.assertGreaterEqual(right_margin, 360)

        # macOS 1728px 宽窗：严格居于整个窗口正中心且避开左右安全区
        mx, my = compute_dock_geometry(
            0, 37, 1728, hud_w=HUD_WIDTH, hud_h=HUD_HEIGHT, platform_name="darwin"
        )
        self.assertEqual(mx, (1728 - HUD_WIDTH) // 2)
        self.assertGreaterEqual(mx, 390)
        self.assertLessEqual(mx + HUD_WIDTH, 1728 - 155)
        self.assertEqual(my, 37 + (38 - HUD_HEIGHT) // 2)

    def test_macos_split_screen_title_non_occlusion_and_y_offset(self) -> None:
        # macOS 853px 分屏窗口（X=867, Y=46）：正中会压住左侧对话标题，自动向右微调至安全空白区居中
        sx, sy = compute_dock_geometry(
            867, 46, 853, hud_w=HUD_WIDTH, hud_h=HUD_HEIGHT, platform_name="darwin", dock_offset_y=-2
        )
        self.assertGreaterEqual(sx, 867 + 390)
        self.assertLessEqual(sx + HUD_WIDTH, 867 + 853 - 155)
        self.assertEqual(sy, 46 + (38 - HUD_HEIGHT) // 2 - 2)

    def test_full_window_proportional_scaling_and_centering(self) -> None:
        # 常规/半屏窗口严格保持 236x28
        w_half, h_half, s_half = compute_hud_size(960, 1040, 1920, 1040, False, False)
        self.assertEqual((w_half, h_half, s_half), (HUD_WIDTH, HUD_HEIGHT, 1.0))

        # 宽窗（如 1440px）平滑微增，介于标准与全窗之间
        w_wide, h_wide, s_wide = compute_hud_size(1440, 900, 1920, 1040, False, False)
        self.assertGreater(w_wide, HUD_WIDTH)
        self.assertLess(w_wide, HUD_FULL_WIDTH)
        self.assertGreaterEqual(h_wide, HUD_HEIGHT)
        self.assertLessEqual(h_wide, 30)
        self.assertGreater(s_wide, 1.0)

        # 1080p 最大化/全屏窗口：自动按比例微放大至 HUD_FULL_WIDTH x HUD_FULL_HEIGHT
        w_max, h_max, s_max = compute_hud_size(1920, 1040, 1920, 1040, True, False)
        self.assertEqual((w_max, h_max), (HUD_FULL_WIDTH, HUD_FULL_HEIGHT))
        self.assertAlmostEqual(s_max, round(HUD_FULL_WIDTH / float(HUD_WIDTH), 3), places=2)

        # 超宽/高分辨率全屏封顶不超过上限
        w_4k, h_4k, _ = compute_hud_size(2560, 1440, 2560, 1440, True, True)
        self.assertLessEqual(w_4k, HUD_MAX_WIDTH)
        self.assertLessEqual(h_4k, HUD_MAX_HEIGHT)
        self.assertGreaterEqual(w_4k, HUD_FULL_WIDTH)

        # 全窗模式下严格正中心且垂直居中内嵌于 38px 顶栏
        fx, fy = compute_dock_geometry(
            0, 0, 1920, hud_w=w_max, hud_h=h_max, platform_name="win32", is_maximized=True
        )
        self.assertEqual(fx, (1920 - w_max) // 2)
        self.assertEqual(fy, (38 - h_max) // 2)
        self.assertLessEqual(fy + h_max, 38)

    def test_narrow_window_fallback_still_centered(self) -> None:
        # 极窄窗口无法在标题栏安全塞下胶囊，退至标题栏下方依然以整个窗口水平居中
        nx, ny = compute_dock_geometry(
            100, 40, 720, hud_w=HUD_WIDTH, hud_h=HUD_HEIGHT, platform_name="win32"
        )
        self.assertEqual(nx, 100 + (720 - HUD_WIDTH) // 2)
        self.assertEqual(ny, 40 + 38)

    def test_magnetic_drag_capture_and_breakaway(self) -> None:
        win_rect = (960, 0, 1920, 1040)
        anchor_x, anchor_y = 1322, 5

        # 死区内直接“咔哒”磁锁在锚点
        vx, vy, strength, will_snap = compute_magnetic_drag_preview(
            anchor_x + 10, anchor_y + 6, anchor_x, anchor_y, HUD_WIDTH, HUD_HEIGHT, win_rect
        )
        self.assertEqual((vx, vy), (anchor_x, anchor_y))
        self.assertEqual(strength, 1.0)
        self.assertTrue(will_snap)

        # 捕获圈内存在向心磁力牵引且松手自动回吸
        vx2, vy2, strength2, will_snap2 = compute_magnetic_drag_preview(
            anchor_x + 60, anchor_y + 20, anchor_x, anchor_y, HUD_WIDTH, HUD_HEIGHT, win_rect
        )
        self.assertLess(vx2, anchor_x + 60)
        self.assertGreater(vx2, anchor_x)
        self.assertGreater(strength2, 0.2)
        self.assertTrue(will_snap2)

        # 拉到远离顶栏下方：挣脱磁吸，进入自由悬浮
        vx3, vy3, strength3, will_snap3 = compute_magnetic_drag_preview(
            anchor_x + 40, anchor_y + 140, anchor_x, anchor_y, HUD_WIDTH, HUD_HEIGHT, win_rect
        )
        self.assertEqual((vx3, vy3), (anchor_x + 40, anchor_y + 140))
        self.assertEqual(strength3, 0.0)
        self.assertFalse(will_snap3)

    def test_topbar_occlusion_and_expansion_classification(self) -> None:
        target = (960, 0, 1920, 1040)
        # 左侧并排分屏浏览器不遮挡右侧反重力顶栏
        self.assertFalse(is_topbar_occluded_by_rects(target, [(0, 0, 960, 1040)]))
        # 盖在顶栏中段之上的弹窗会触发遮挡判定
        self.assertTrue(is_topbar_occluded_by_rects(target, [(1200, 0, 1700, 500)]))
        # 只挡住窗口下半部分不遮挡顶栏
        self.assertFalse(is_topbar_occluded_by_rects(target, [(1000, 200, 1800, 900)]))

        # 窗口展开状态判定（全屏/最大化/半屏）
        self.assertEqual(
            classify_window_expansion((0, 0, 1920, 1080), (0, 0, 1920, 1080), (0, 0, 1920, 1040)),
            (True, True),
        )
        self.assertEqual(
            classify_window_expansion((0, 0, 1920, 1040), (0, 0, 1920, 1080), (0, 0, 1920, 1040)),
            (True, False),
        )
        self.assertEqual(
            classify_window_expansion((960, 0, 1920, 1040), (0, 0, 1920, 1080), (0, 0, 1920, 1040)),
            (False, False),
        )

    def test_twin_track_symmetry_and_color_decoupling(self) -> None:
        # 基准 208x22：等宽双生光纤轨严格等高 1.8px，不溢出底边
        base_layout = compute_twin_track_layout(HUD_WIDTH, HUD_HEIGHT)
        self.assertEqual(base_layout["track_h"], TWIN_TRACK_HEIGHT_BASE)
        self.assertGreater(base_layout["track_gap"], 1.0)
        self.assertLess(base_layout["bottom_y"], HUD_HEIGHT - 1.5)
        self.assertAlmostEqual(
            base_layout["wk_y"] - (base_layout["main_y"] + base_layout["track_h"]),
            base_layout["track_gap"],
            places=2,
        )

        # 全窗 276x32：等比放大且严格等高对称、不溢出底边
        full_layout = compute_twin_track_layout(HUD_FULL_WIDTH, HUD_FULL_HEIGHT)
        self.assertGreater(full_layout["track_h"], base_layout["track_h"])
        self.assertLess(full_layout["bottom_y"], HUD_FULL_HEIGHT - 2.0)

        # Apple Titanium Monochrome 双光阶：36.2% / 85% 日常态 5H 为液态霜白，Weekly 为哑光钛银，彻底无黄无蓝
        c5_day = gauge_colors(36.2, is_dark=True)
        cw_day = weekly_gauge_colors(85.0, is_dark=True)
        self.assertEqual(c5_day[1], "#FFFFFF")
        self.assertEqual(cw_day[1], "#8E95A2")
        self.assertGreater(relative_luminance(c5_day[1]), relative_luminance(cw_day[1]) * 2.0)

        # 浅色模式为石墨碳黑 vs 中性铅灰
        c5_light = gauge_colors(36.2, is_dark=False)
        cw_light = weekly_gauge_colors(85.0, is_dark=False)
        self.assertLess(relative_luminance(c5_light[1]), relative_luminance(cw_light[1]))

        # 仅 <=20% 触发香槟钛金，<=10% 触发苹果红；在线状态点在日常态为苹果翡翠绿
        self.assertEqual(gauge_colors(15.0, is_dark=True)[2], "#F0BE5E")
        self.assertEqual(gauge_colors(8.0, is_dark=True)[2], "#FF6961")
        self.assertEqual(weekly_gauge_colors(18.0, is_dark=True)[2], "#F0BE5E")
        self.assertEqual(weekly_gauge_colors(9.0, is_dark=True)[2], "#FF6961")
        self.assertEqual(status_dot_color(36.2, is_dark=True), "#30D158")

    def test_theme_sample_anti_flash_filter(self) -> None:
        flt = ThemeSampleFilter(confirm_frames=2)
        self.assertEqual(flt.feed("#111114"), "#111114")
        # 单帧白色弹窗掠过不应触发闪白
        self.assertEqual(flt.feed("#FFFFFF"), "#111114")
        # 回到深色后重设防抖计数
        self.assertEqual(flt.feed("#070708"), "#070708")
        # 再次单帧白仍拦截，连续第二帧确认浅色才翻转
        self.assertEqual(flt.feed("#FFFFFF"), "#070708")
        self.assertEqual(flt.feed("#F8FAFC"), "#F8FAFC")


if __name__ == "__main__":
    unittest.main()
