# Antigravity Quota HUD

专为 **Antigravity + Brave 浏览器（Claude / ChatGPT 网页版）+ Claude / ChatGPT 独立桌面端** 打造的跨平台（Windows + macOS）**全窗口居中磁吸通用 AI 算力微雕胶囊**。

## 一键下载使用（GitHub Releases）

前往仓库的 **[Releases 页面](https://github.com/jack13925019992-png/antigravity-quota-hud/releases)** 直接下载对应系统版本，无需配置 Python 环境：

- **💻 Windows**：下载 `AntigravityQuotaHUD_*_Windows_x64_Portable.exe`，双击直接运行。
- **🍎 macOS**：下载 `AntigravityQuotaHUD_*_macOS.dmg`（或 `.zip`），拖入 **Applications（应用程序）** 后打开。
- **📄 项目交接文档（v1.2.0）**：[Markdown 在线阅读 (`docs/HANDOVER.md`)](docs/HANDOVER.md) ｜ [Word 版直接下载 (`docs/Antigravity_Quota_HUD_项目交接文档.docx`)](docs/Antigravity_Quota_HUD_项目交接文档.docx)

> **前置要求**：
> - **Antigravity**：本机需已安装并登录官方 **Antigravity CLI（`agy`）**（`agy -p "/usage" --output-format json` 可正常返回算力数据）。
> - **Claude（网页/桌面端）**：在详情面板点击「只读凭据配置」填入只读 `sessionKey`（本机已登录 Claude Code 时也可自动只读探测）；强制 `≥60` 秒低频请求，零侵入防风控。
> - **ChatGPT（网页/桌面端）**：采用零侵入混合估算模式（本地滑动时间窗口计数 + 限流冷却倒计时 + 一键手动校准）。

## 核心特点

- **多目标窗口居中磁吸融合（Windows & macOS 双端对齐）**：
  - 支持识别 **Antigravity**、**Brave 浏览器**（标题包含 `Claude` 或 `ChatGPT` 自动激活对应模式，切到普通网页标签自动隐藏）、**Claude Desktop** 与 **ChatGPT Desktop**；
  - Windows 基于原生 `SetWinEventHook`（含 `EVENT_OBJECT_NAMECHANGE` 实时捕获 Brave 标签页切换），macOS 基于 `AppKit + Quartz` Z-order 探测与全屏 Space 悬浮，切走即隐、切回秒吸。
  - 支持详情面板一键三态切换跟随策略：**`跟随全部 AI`** / **`仅随反重力`** / **`常驻显示`**。
- **解耦 Provider 插件层**：数据采集抽离至 `src/providers/`（`AntigravityProvider` / `ClaudeProvider` / `ChatGPTProvider` / `ProviderRegistry`），按平台独立缓存与节流，切窗即切显对应算力与模型列表。
- **全窗自动等比微放大**：常规/半屏窗口保持精致的 `236×28` 微雕胶囊；拉宽窗口时平滑微增；最大化/全屏时自动带弹性过渡微放大至 `276×32`（超宽屏上限 `284×32`）。
- **等宽双生光纤轨与 Apple 单色钛银美学**：采用 `2.5px + 2.5px` 对称等宽液态双生光纤轨（深色为黑曜石 × 液态霜白 × 哑光钛银，浅色为雾白 × 石墨碳黑 × 中性铅灰），仅在 `≤20%` / `≤10%` 唤醒香槟金 / 苹果红预警色。
- **高信噪比排版与灵动岛悬停轻显**：左侧展示当前平台主限额与倒计时，右侧常态显示周剩余，鼠标悬停时切换显示本次会话消耗变化（如 `本次 ▼2.4%`）。
- **静默保鲜容错与防闪白滤波**：后台网络抖动自动保留上次有效血条并退避保护；主题采样具备多帧防闪白滤波，杜绝窗口掠过时胶囊闪白。
- **Windows / macOS 双端适配**：支持系统/宿主深浅色自适应、按平台独立低额度桌面提醒与原生开机自启（Windows 注册表 / macOS LaunchAgent）。

## 从源码运行

### Windows 使用说明
1. 创建虚拟环境并安装依赖（Python 3.10+）：
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. 无黑框启动与精美桌面快捷方式（推荐）：
   - 一键在桌面创建绑定黑曜石双环立体图标的 `Antigravity Quota HUD` 快捷方式：
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File scripts\create_desktop_shortcut.ps1
     ```
   - 或直接运行 `scripts\start_windows.vbs` / `.\.venv\Scripts\pythonw.exe run_hud.py`。
3. **权限与安全放行提示**：
   - 如使用打包版 `.exe` 首次遇到 Windows SmartScreen 拦截，点击 **“更多信息” → “仍要运行”**；
   - 本程序仅在本机调用官方 `agy.exe`、读取系统窗口几何/标题及按需只读查询 Claude usage，不注入或篡改任何浏览器或桌面端文件。

### macOS 使用说明
1. 安装依赖（含 `pyobjc` 窗口探测与全屏 Space 悬浮依赖）：
   ```bash
   python3 -m venv .venv
   ./.venv/bin/python3 -m pip install -r requirements.txt
   chmod +x scripts/start_macos.sh
   ./scripts/start_macos.sh
   ```
2. 创建 macOS 原生应用快捷启动器（带双环立体图标且隐藏 Dock 图标）：
   ```bash
   chmod +x scripts/create_macos_launcher.sh
   ./scripts/create_macos_launcher.sh
   ```
   生成后可直接从 `~/Applications/Antigravity Quota HUD.app` 启动。
3. **权限放行提示**：
   - **首次运行未签名 `.app`**：在“系统设置 → 隐私与安全性”中点击 **“仍要打开”**（或右键应用 → 打开）；如提示“已损坏”，在终端执行 `sudo xattr -rd com.apple.quarantine "/Applications/AntigravityQuotaHUD.app"`；
   - **顶栏自动居中磁吸 & Brave 标题识别权限**：请在“系统设置 → 隐私与安全性 → 屏幕录制与系统录音”中允许运行终端/本应用（未授权时系统会隐藏其他窗口标题，影响 Brave 网页标签识别，但仍可自由悬浮使用）。

## 常用交互

- **左键单击胶囊**：淡入展开/收起 Apple Popover 风格详细面板（未点 `○` 固定时，切回宿主或按 `Esc` 自动收起）；
  - 顶部可手动切换查看 `Antigravity` / `Claude` / `ChatGPT`；
  - 底部按钮可循环切换 `◈ 跟随全部 AI` / `◐ 仅随反重力` / `◉ 常驻显示`；
  - Claude 面板提供 `⚙ 只读凭据配置`，ChatGPT 面板提供 `+1 对话` / `标记限流` / `手动校准`。
- **鼠标悬停胶囊**：右侧柔和显露本次会话消耗变化（或缓存/估算标记）；
- **在顶栏附近按住拖动**：触发磁吸力场与微光提示，松手弹性吸回目标窗口正中央；拉离顶栏下方超过阈值即可拉断磁吸转为自由悬浮；
- **右键胶囊或托盘图标**：立即刷新、居中磁吸回窗口顶栏、切换跟随模式、切换主题、设置开机自启或退出。
