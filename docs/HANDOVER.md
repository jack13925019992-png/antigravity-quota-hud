# Antigravity Quota HUD 项目交接文档

- **当前版本**：`v1.2.0`
- **交接日期**：2026-12-14
- **适用平台**：Windows 10/11（x64） & macOS（Apple Silicon / Intel）
- **GitHub 仓库**：https://github.com/jack13925019992-png/antigravity-quota-hud
- **Release 下载页**：https://github.com/jack13925019992-png/antigravity-quota-hud/releases/tag/v1.2.0
  - Windows（48.2 MB）：`AntigravityQuotaHUD_v1.2.0_Windows_x64_Portable.exe`
  - macOS（47.4 MB / 41.2 MB）：`AntigravityQuotaHUD_v1.2.0_macOS.dmg` / `AntigravityQuotaHUD_v1.2.0_macOS.zip`

---

## 1. 主题

将 `Antigravity Quota HUD` 从多目标磁吸版本（`v1.1.x`）进一步演进为 **`v1.2.0` 纯小胶囊无感贴合形态**，同步完善 macOS 标题栏智能防遮挡与离屏测试兼容性，并完成本轮核心稳定性根治：**消除 `QThread` 跨线程析构引发的 `SIGSEGV` 闪退，阻止后台调用官方 `agy` CLI 在网络抖动时误弹 Google OAuth 浏览器授权码页面**。

---

## 2. 目标和背景

1. **多平台统一算力监控**：在一个极简悬浮胶囊内统一查看 **Antigravity**、**Brave 浏览器内的 Claude / ChatGPT 网页版** 以及 **Claude / ChatGPT 独立桌面端** 的剩余额度、重置倒计时与本次会话消耗，切回普通软件或普通网页标签时自动隐匿。
2. **零侵入与防风控**：严守不注入官方客户端与浏览器内核、不修改全局系统配置或已有登录凭证的红线；Claude 仅用只读 `sessionKey` 并强制 `≥60s` 低频轮询与异常退避；ChatGPT 采用本地滑动窗口计数 + 限流冷却 + 手动校准的混合估算模型。
3. **无感贴合与长稳运行痛点治理**：
   - `v1.2.0` 需要去除繁杂干扰，默认以纯小胶囊无感贴合目标窗口顶栏（不自动弹出详情面板），并在 macOS 上避让左上/右上标题栏按钮安全区。
   - 解决实机长期驻留暴露出的两大异常：① 定时轮询反复创建/销毁 `QThread` 触发的 `SIGSEGV` 闪退；② 代理或网络短暂 `EOF` 抖动时，后台 `agy -p /usage` 校验失败触发浏览器拉起 Google Antigravity OAuth 登录/手动授权码页面。

---

## 3. 已确认结论（已完成并验证）

### 3.1 v1.2.0 纯小胶囊无感贴合形态与标题栏防遮挡
- **纯小胶囊默认形态与零自动展开**：启动、切回反重力、自动刷新与休眠唤醒时均仅呈现顶栏纯小胶囊（基准 `208×22`，极窄自动收紧至 `186×22`，全窗温和微放大至 `224×24`，超宽屏上限 `232×24`，底部双轨 `1.8px`），**严禁自动弹出详情面板**；仅在主动左键点击胶囊时才展开 Apple Popover 详表，点击外部、按 `Esc` 或切离窗口立即收起。macOS 默认隐藏顶部系统菜单栏图标（`show_menu_bar_icon=false`）。
- **macOS 标题栏智能防遮挡与焦点保护（`src/window_dock.py`、`src/hud_window.py`、`src/config.py`）**：
  - 新增 `mac_left_safe_px=390`、`mac_right_safe_px=155`、`dock_offset_y=0`，宽窗严格居中、分屏窄窗（如 `853px`）自动避让左侧对话标题与右上角工具按钮；
  - Cocoa 层设置 `setHidesOnDeactivate_(False)`、`NSWindowStyleMaskNonactivatingPanel`、`CanJoinAllSpaces | FullScreenAuxiliary | Stationary` 与 `orderFrontRegardless()`，切回反重力毫秒级显形且不抢打字焦点；
  - 接入 `NSWorkspace` 应用激活/失活/隐藏/启停、Space 切换与休眠唤醒（`DidWake` / `ScreensDidWake`）系统通知；`antigravity_only` 改为严格前台联动（切离即隐），并修复 offscreen 测试环境下非 Cocoa 句柄误解引用与 `_MAC_SCR_PERM_TS` 全局变量定义缺失问题。
- **macOS 本机 `agy` CLI 与双保险通路**：本机已安装 Apple Silicon 原生 `agy` v1.5.27（`~/.local/bin/agy`），同步建立 `/opt/homebrew/bin/agy` 免密软链，且在 `src/autostart.py` 与 `~/Library/LaunchAgents/com.antigravity.quotahud.plist` 的 `EnvironmentVariables.PATH` 中永久补全 `~/.local/bin`；叠加 POSIX `flock`（`hud.lock`）+ `QLocalServer` 双重单实例锁彻底杜绝双开。
- **双端磁吸与自适应追踪**：Windows 基于原生 `SetWinEventHook`（含 `EVENT_OBJECT_NAMECHANGE` 秒级捕获 Brave 标签标题切换），macOS 基于 `AppKit + Quartz` Z-order 探测与全屏 Space 悬浮；支持三态跟随模式切换（`antigravity_only` 默认仅随反重力 / `all_ai` 跟随全部 AI / `always` 常驻显示）。

### 3.2 多平台 Provider 插件层与防风控机制（`src/providers/`）
- **`AntigravityProvider`**：封装零算力消耗的 `QuotaTracker`（调用官方 `agy -p /usage --output-format json`），保留 `Stale-While-Revalidate` 保鲜降级快照，瞬时失败不清空血条。
- **`ClaudeProvider`**：支持防呆只读配置（`provider_secrets.json`，POSIX 自动设 `0o600`）与本地凭据只读探测；强制 `≥60s` 最小轮询间隔，遇 HTTP `401/403` 自动退避 600 秒、遇 `429` 按 `Retry-After`（120～1800 秒）自动熔断。
- **`ChatGPTProvider`**：本地持久化 7 天滑动时间窗口计数（`chatgpt_state.json`）+ 限流倒计时 + 订阅档位预设 + 手动校准。

### 3.3 算力窗 `SIGSEGV` 闪退根因与修复（`src/main.py`）
- **根因定位**：分析崩溃报告 `AntigravityQuotaHUD-2026-12-10-150514.ips` 确认，后台采集完成后 `QThread` 工作线程在 `DeferredDelete` 析构 `FetchWorker` 时，触发 `QThreadWrapper::disconnectNotify` → `Shiboken::BindingManager::getOverride` → `PyObject_GC_UnTrack` 空指针访问（`EXC_BAD_ACCESS / SIGSEGV`）。原因是每次轮询都新建 `QThread` + `moveToThread` + `deleteLater` 并挂载无接收者上下文的 `lambda`，在 PySide6 / Shiboken6 下长期轮询存在跨线程释放竞态。
- **修复方案**：
  - 将 `HudController.trigger_fetch` 改为使用标准库 `threading.Thread(daemon=True)` 执行采集；
  - 在 `HudController` 上定义常驻主线程信号 `_fetch_result_ready = Signal(str, object, bool)`，通过 `Qt.ConnectionType.QueuedConnection` 将采集结果安全投递回主线程 `_on_fetch_finished`；
  - 在 `quit_app` 中设置 `_shutting_down = True` 并对活跃后台线程执行 `join(timeout=1.0)` 优雅收尾，彻底消除 `QThread` 跨线程析构风险（保留 `FetchWorker` 类以维持既有单测兼容性）。

### 3.4 浏览器误弹 Google Antigravity OAuth 溯源与防护（`src/quota_service.py`）
- **溯源结论**：网络/代理短暂出现 `EOF` 抖动时，`QuotaTracker.fetch()` 后台调用的 `agy -p /usage --output-format json` 在执行用户资格校验（`Eligibility check`）期间触发了 OAuth 认证回退，外部拉起 Brave 打开了 Google OAuth 授权页，旧页面在后续刷新后落至 `https://antigravity.google/oauth-callback` 手动授权码页（`4/0...`）。
- **防护方案（不修改系统全局配置与已有凭证）**：
  - 子进程调用 `agy` 时强制传入 `stdin=subprocess.DEVNULL` 与 `--print-timeout 18s` 静默超时兜底；
  - 通过 `_build_non_interactive_env()` 为子进程隔离注入 `AGY_CLI_DISABLE_AUTO_UPDATE=true`、`NO_BROWSER=1`、`BROWSER`（POSIX 为 `/usr/bin/false`，Windows 为 `disabled`）、`CI=1` 及 `SSH_CONNECTION`；
  - 在 POSIX（macOS / Linux）下通过 `_ensure_no_browser_shim_dir()` 在应用数据目录创建专属 `no_browser_bin` 目录（含返回 `exit 1` 的 `open` 与 `xdg-open` 桩脚本）并仅前置到该子进程的 `PATH`；
  - 当子进程输出包含 `oauth-callback`、`accounts.google.com`、`Failed to open browser` 或 `authorization code` 时，直接转为友好的静默错误提示，交由上层 `build_stale_fallback` 保鲜展示。

### 3.5 自动化验证与 macOS 本机部署结果
- **全量单元测试**：`tests/` 共 **26 项用例全部通过**（`Ran 26 tests ... OK`，涵盖 `test_quota_service.py`、`test_providers.py`、`test_multi_target_window.py`、`test_window_dock.py`、`test_ui_interactions.py`，含新增的防误弹浏览器环境/桩脚本用例与 `HudController` 多轮后台线程异常恢复用例）。
- **核心不变量校验（`tests/verify_invariants.py`）**：颜色同源与对比度、居中磁吸、数据守恒与双轨单色光阶 **4 项全部 `[PASS]`**。
- **macOS 实机打包与运行核验**：本地打包更新 `/Applications/AntigravityQuotaHUD.app`（`v1.2.0`）并启动验证，进程稳定存活、居中贴合 `Antigravity` 窗口顶栏、成功从 `agy` 读取实时额度，且未产生新崩溃报告或误弹浏览器窗口。

---

## 4. 设计偏好与协作规范

1. **视觉审美**：坚持 **Apple 工业级极简克制美学（黑曜石 × 钛银 × 霜白单色光阶）**，拒绝高饱和多色撞色与多余弹窗打扰。
2. **跨平台与安全红线**：Windows 与 macOS 双端代码、权限指引及 `.github/workflows/build.yml` 自动打包配置同步演进；保持最小依赖（仅 `PySide6` 与 macOS `pyobjc`）；绝不修改系统全局配置或读取/泄露个人认证凭据。
3. **工程规范**：大范围修改前执行 Git 自动存档；核心行为与防回归必须补充离线可运行的单元测试与不变量验证。

---

## 5. 术语表

| 术语 | 在本项目中的含义 |
| :--- | :--- |
| **三态跟随模式（`follow_mode`）** | `all_ai`（跟随全部 AI 前台窗）、`antigravity_only`（仅随反重力）、`always`（全局常驻）。 |
| **Provider 插件层** | `src/providers/` 下解耦的多平台配额适配器（`AntigravityProvider` / `ClaudeProvider` / `ChatGPTProvider`）。 |
| **`QueuedConnection` 线程信号桥** | 通过后台 `threading.Thread` 采样并经 Qt 队列信号跨线程安全投递回主线程 UI，规避 `QThread` 跨线程析构竞态。 |
| **`no_browser_bin` 拦截桩** | 仅注入 `agy` 子进程 `PATH` 的本地空拦截目录（`open`/`xdg-open` 返回失败码），阻止后台网络波动时拉起浏览器。 |
| **Stale-While-Revalidate 保鲜降级** | 瞬时网络抖动或 CLI 超时时保留上一次有效额度血条并标记缓存状态，避免面板闪烁报错。 |
| **混合估算模式** | ChatGPT 插件结合“本地 7 天滑动窗口次数 + 限流冷却倒计时 + 手动校准”的零侵入配额模型。 |

---

## 6. 待定事项与限制说明

1. **Windows 端真机实测**：本轮 `v1.2.0` 稳定性修复已在 macOS 本机完成打包与实机运行验证，Windows 端构建产物需待 GitHub Actions `v1.2.0` Release 流水线产出 `.exe` 后在 Windows 10/11 真机抽测确认。
2. **Brave 历史对话标签标题边界**：在 Brave 访问 `chatgpt.com` 进入部分具体历史对话后，网页 `<title>` 可能仅显示会话主题而不含 `ChatGPT` 字样；可在应用配置 `brave_title_keywords` 中自行补充关键词。
3. **macOS 权限提示**：顶栏居中磁吸及 Brave 标签页标题识别需在 **系统设置 → 隐私与安全性 → 屏幕录制与系统录音** 中允许 `AntigravityQuotaHUD`。

---

## 7. 下一步行动建议

1. **下载双端发行包**：前往仓库 [v1.2.0 Release 页面](https://github.com/jack13925019992-png/antigravity-quota-hud/releases/tag/v1.2.0) 直接下载 Windows 便携版（`AntigravityQuotaHUD_v1.2.0_Windows_x64_Portable.exe`）或 macOS（`AntigravityQuotaHUD_v1.2.0_macOS.dmg` / `.zip`）。
2. **Windows 真机抽测**：在 Windows 设备运行 `v1.2.0` 便携版，核验长时间轮询稳定性及无感顶栏贴合效果。
3. **持续观察日志**：若遇代理切换或网络波动，可查看应用数据目录下的 `hud.log`，确认已触发保鲜降级且无浏览器误弹。

---

## 8. 新一轮对话快速接手卡片（AI / 开发者速查）

### 8.1 本地路径与仓库地图
- **本地仓库路径**：`/Users/jack/AI_Projects/antigravity-quota-hud`（虚拟环境 `.venv`，Python 3.12）
- **macOS 应用包**：`/Applications/AntigravityQuotaHUD.app`
- **macOS 配置文件**：`~/Library/Application Support/AntigravityQuotaHUD/config.json`（日志同目录下 `hud.log`）
- **macOS 自启入口**：`~/Library/LaunchAgents/com.antigravity.quotahud.plist`
- **官方 `agy` CLI**：`~/.local/bin/agy`（软链 `/opt/homebrew/bin/agy`）

### 8.2 核心源码模块职责
| 模块路径 | 核心职责 |
| :--- | :--- |
| `src/config.py` | 配置加载/校验/原子保存，含 `follow_mode`、`dock_offset_x/y`、`mac_left/right_safe_px`、`show_menu_bar_icon` |
| `src/window_dock.py` | Windows WinEvent + macOS Quartz/AppKit 窗口探测、隐藏态识别、Cocoa `NonactivatingPanel` 与休眠唤醒监听 |
| `src/hud_window.py` | `208×22` 矢量胶囊绘制、标题栏安全避让算法、双生光纤轨、Apple Popover 详表按需展开/收起 |
| `src/main.py` | 双重单实例锁（`flock` + `QLocalServer`）、`threading.Thread` + `QueuedConnection` 采样调度、托盘兜底 |
| `src/quota_service.py` | 调用 `agy -p /usage --output-format json`、`NO_BROWSER=1` 与 `no_browser_bin` 防误弹桩、保鲜降级 |
| `src/autostart.py` | Windows 注册表 / macOS `LaunchAgent` 写入与清理（`PATH` 已含 `~/.local/bin`） |

### 8.3 常用微调配置键（编辑 `config.json` 即生效）
- `dock_offset_y`（默认 `0`，范围 `-40..40`）：垂直微调（正数向下、负数向上）
- `dock_offset_x`（默认 `0`，范围 `-400..400`）：水平微调（正数向右、负数向左）
- `mac_left_safe_px`（默认 `390`） / `mac_right_safe_px`（默认 `155`）：macOS 标题栏左右避让安全区宽度
- `show_menu_bar_icon`（默认 `false`）：macOS 顶部系统菜单栏图标开关

### 8.4 常用测试与本机重打包命令
```bash
# 1. 全量单元测试（macOS 离屏安全运行）
cd /Users/jack/AI_Projects/antigravity-quota-hud
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v

# 2. 核心不变量校验
QT_QPA_PLATFORM=offscreen .venv/bin/python tests/verify_invariants.py

# 3. 本机打包 arm64 .app（修改源码后）
QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/generate_icons.py
.venv/bin/pyinstaller --noconfirm --clean --windowed --name "AntigravityQuotaHUD" \
  --add-data "assets:assets" --icon assets/app_icon.icns \
  --osx-bundle-identifier "com.antigravity.quotahud" run_hud.py
```
