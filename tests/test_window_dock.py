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
    compute_dock_geometry,
    compute_hud_size,
    compute_magnetic_drag_preview,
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
        self.assertEqual(hx, 1322)
        self.assertEqual(hy, 5)
        self.assertGreaterEqual(left_margin, 220)
        self.assertGreaterEqual(right_margin, 360)

        # macOS 960px 窗口：同样严格居于整个窗口正中心
        mx, my = compute_dock_geometry(
            100, 25, 960, hud_w=HUD_WIDTH, hud_h=HUD_HEIGHT, platform_name="darwin"
        )
        self.assertEqual(mx - 100, (100 + 960) - (mx + HUD_WIDTH))
        self.assertEqual(my, 30)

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

        # 1080p 最大化/全屏窗口：自动按比例微放大至 276x32
        w_max, h_max, s_max = compute_hud_size(1920, 1040, 1920, 1040, True, False)
        self.assertEqual((w_max, h_max), (HUD_FULL_WIDTH, HUD_FULL_HEIGHT))
        self.assertAlmostEqual(s_max, 1.169, places=2)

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
        self.assertEqual(fy, 3)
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


if __name__ == "__main__":
    unittest.main()
