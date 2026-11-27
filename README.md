# Antigravity Quota HUD

专为 Google Antigravity 打造的跨平台（Windows + macOS）**全窗口居中磁吸算力微雕胶囊**。

## 一键下载使用（GitHub Releases）

前往仓库的 **[Releases 页面](https://github.com/jack13925019992-png/antigravity-quota-hud/releases)** 直接下载对应系统版本，无需配置 Python 环境：

- **💻 Windows**：下载 `AntigravityQuotaHUD_*_Windows_x64_Portable.exe`，双击直接运行。
- **🍎 macOS**：下载 `AntigravityQuotaHUD_*_macOS.dmg`（或 `.zip`），拖入 **Applications（应用程序）** 后打开。

> **前置要求**：本机需已安装并登录官方 **Antigravity CLI（`agy`）**（`agy -p "/usage" --output-format json` 可正常返回算力数据）。

## 核心特点

- **全窗口居中磁吸融合**：自动锁定正在运行的 Antigravity / Antigravity IDE 整个主窗口，始终严格居于整个窗口顶栏正中央（Windows 基于原生 `SetWinEventHook` 零延迟跟随，macOS 支持自适应高频追踪与全屏 Space 悬浮）。当窗口被移动、拉伸或切换大小时牢牢紧跟，并具备顶栏 Z-order 遮挡检测——分屏办公时保持附着，一旦被其他应用盖住顶栏立即自动隐匿。
- **全窗自动等比微放大**：常规/半屏窗口保持精致的 `236×28` 深黑微雕胶囊；拉宽窗口时平滑微增；切换至最大化或全屏（全窗）时自动带弹性过渡微放大至 `276×32`（超宽屏上限 `284×32`），全程矢量自绘锐利无锯齿并完美内嵌顶栏。
- **等宽双生光纤轨与 Apple 单色钛银美学**：采用 `2.5px + 2.5px` 对称等宽液态双生光纤轨（全窗 `2.86px + 2.86px`）配极简状态绿点——深色模式下 5H 主轨为纯净**液态霜白**、Weekly 副轨为同色系**哑光钛银**（浅色模式下为石墨碳黑 × 中性铅灰），仅在 `≤20%` / `≤10%` 才唤醒低饱和香槟金 / 苹果红预警色。
- **高信噪比排版与灵动岛悬停轻显**：顶栏仅保留核心 `● 5H XX.X% · 倒计时` 与右侧 `周 XX.X%`，鼠标悬停时右侧自动切换显露本次会话消耗变化（如 `本次 ▼2.4%`）。
- **静默保鲜容错与防闪白滤波**：后台定时刷新完全无感；遇偶发网络抖动自动保留最近一次有效血条与数据并在后台单次重试，不闪红惊扰；主题采样具备多帧防闪白滤波，杜绝窗口掠过时胶囊闪白。
- **Apple Popover 详情面板与双环托盘**：点击胶囊淡入展开详表，未固定时切回编辑器或按 `Esc` 自动收起；支持直接在面板内一键切换顶栏主监控组（Gemini / Claude/GPT）；托盘图标升级为 Apple Watch 风格双环（外环 5H / 内环 Weekly）。
- **Windows / macOS 双端适配**：支持系统深浅色自适应、低额度桌面提醒与原生开机自启（Windows 注册表 / macOS LaunchAgent）。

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
   - 本程序仅在本机调用官方 `agy.exe` 及读取系统窗口几何位置实现居中磁吸，无任何第三方服务器外联，若杀毒软件拦截请添加信任。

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
   - **顶栏自动居中磁吸权限**：如 macOS 提示窗口信息读取权限，请在“系统设置 → 隐私与安全性 → 屏幕录制与系统录音”中允许运行终端/本应用（未授权时仍可正常作为自由置顶条使用）。

## 常用交互

- **左键单击胶囊**：淡入展开/收起 Apple Popover 风格详细面板（未点📌固定时，切回编辑器或按 `Esc` 自动收起）；点击任意分组右侧 `设为顶栏` 可切换顶栏主显模型组；
- **鼠标悬停胶囊**：右侧柔和显露本次会话消耗变化（或缓存状态）；
- **在顶栏附近按住拖动**：触发磁吸力场与微光提示，松手弹性吸回整个窗口正中央；拉离顶栏下方超过阈值即可拉断磁吸转为自由悬浮（拖回顶栏附近松手自动重新磁吸）；
- **右键胶囊或托盘图标**：立即刷新、一键“🧲 居中磁吸回反重力顶栏”、切换“仅随反重力显示 / 全局常驻”、切换主题、设置开机自启或退出。
