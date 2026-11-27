# Antigravity Quota HUD

专为 Google Antigravity 打造的跨平台（Windows + macOS）**顶栏融合式算力监控悬浮条**。

## 核心特点

- **顶栏自动融合吸附**：自动探测正在运行的 Antigravity / Antigravity IDE 主窗口，水平居中嵌入顶部标题栏空白区（自动避让左侧标题与右侧 `Open IDE` / 窗口控制按钮），切到其他软件自动隐藏，零遮挡。
- **血条式递减进度条**：进度条长度直接代表**剩余额度比例**，用得越多肉眼往左缩短、右侧暗槽直观暴露消耗量，并带 25% / 50% / 75% 刻度线。
- **0.1% 精准度与全模型明细**：直连官方零算力消耗接口（`agy -p "/usage" --output-format json`），保留 `0.1%` 精度，主条直接展示 `5H 剩/已用 + 倒计时` 与 `周限额 剩/倒计时`，展开详情可查看 **Gemini** 与 **Claude/GPT** 全部分组及本次会话消耗变化。
- **Windows / macOS 双端适配**：支持系统深浅色自适应、系统托盘控制、低额度桌面提醒与原生开机自启（Windows 注册表 / macOS LaunchAgent）。

## 安装与运行

### 前置要求
- 已安装并登录官方 **Antigravity CLI（`agy`）**（`agy -p "/usage" --output-format json` 可返回数据）。
- Python 3.10+。

### Windows 使用说明
1. 创建虚拟环境并安装依赖：
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. 无黑框启动（推荐）：双击 `scripts\start_windows.vbs`，或运行：
   ```powershell
   .\.venv\Scripts\pythonw.exe run_hud.py
   ```
3. **权限与安全放行提示**：
   - 如使用打包版 `.exe` 首次遇到 Windows SmartScreen 拦截，点击 **“更多信息” → “仍要运行”**；
   - 本程序仅在本机调用官方 `agy.exe`，无任何第三方服务器外联，若杀毒软件拦截子进程查询请添加信任。

### macOS 使用说明
1. 安装依赖（含 `pyobjc` 窗口探测依赖）：
   ```bash
   python3 -m venv .venv
   ./.venv/bin/python3 -m pip install -r requirements.txt
   chmod +x scripts/start_macos.sh
   ./scripts/start_macos.sh
   ```
2. **权限放行提示**：
   - **首次运行未签名 `.app`**：在“系统设置 → 隐私与安全性”中点击 **“仍要打开”**（或右键应用 → 打开）；
   - **顶栏自动吸附权限**：如 macOS 提示窗口标题读取权限，请在“系统设置 → 隐私与安全性 → 屏幕录制与系统录音”中允许运行终端/本应用（未授权时仍可正常作为自由置顶条使用）。

## 常用交互

- **左键单击胶囊 / `▾` 按钮**：展开/收起全模型分组详细面板与快捷设置；
- **按住胶囊空白处拖动**：切换为自由悬浮停靠位置（随时点 `🧲` 一键吸回反重力顶栏）；
- **右键胶囊或托盘图标**：立即刷新、切换“仅随反重力显示 / 全局常驻”、切换主题、设置开机自启或退出。
