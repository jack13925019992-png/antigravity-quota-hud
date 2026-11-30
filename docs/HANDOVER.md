# Antigravity Quota HUD 项目交接文档

- **当前版本**：`v1.1.0`
- **交接日期**：2026-11-30
- **适用平台**：Windows 10/11（x64） & macOS
- **GitHub 仓库**：https://github.com/jack13925019992-png/antigravity-quota-hud
- **Release 下载页**：https://github.com/jack13925019992-png/antigravity-quota-hud/releases

---

## 1. 主题

将原有 `Antigravity Quota HUD`（`v1.0.1`）增量升级为支持 **Antigravity + Brave 浏览器（Claude / ChatGPT 网页版）+ Claude / ChatGPT 独立桌面端** 的跨平台（Windows + macOS）通用 AI 算力微雕悬浮窗（`v1.1.0`），全链路保持零侵入防风控、Apple Titanium Monochrome 极简视觉、居中磁吸与双端自动打包体系。

---

## 2. 目标和背景

1. **多平台统一算力监控需求**：除 Google Antigravity 外，日常高频使用 Brave 浏览器内的 Claude / ChatGPT 网页版以及 Claude / ChatGPT 独立桌面端，需要在切换 AI 工作窗口时自动切显对应平台的剩余额度、倒计时与本次会话变化，切到无关软件或 Brave 普通网页标签时自动隐匿不干扰。
2. **严守零侵入与防风控红线**：不修改或注入任何官方客户端、浏览器内核或扩展，不挂载全局键盘钩子；Claude 只读查询强制 `≥60` 秒低频间隔与异常熔断；ChatGPT 采用本地滑动窗口计数 + 限流冷却 + 手动校准的混合估算方案。
3. **可扩展架构与双端对齐**：将原先耦合在单模块的配额抓取拆分为可插拔 Provider 层（`src/providers/`），并确保 Windows 与 macOS 窗口追踪、Brave 标题识别、权限引导及 CI 自动打包完全对齐。

---

## 3. 已确认结论（已完成并验证）

### 3.1 多目标窗口跟随引擎升级（`src/window_dock.py` & `src/config.py`）
- **五类目标窗口统一分类器（`classify_target_window`）**：
  - **Antigravity**：Windows `antigravity.exe` / `antigravity ide.exe`；macOS `Antigravity` / `Antigravity IDE`；
  - **Brave 浏览器（网页版）**：Windows `brave.exe`；macOS `Brave Browser`（含 Beta/Nightly 及 `com.brave.browser*` Bundle ID）。通过 `match_brave_title()` 对窗口标题进行不区分大小写的词边界匹配（同时含多个关键词时取最靠右出现者降低误判），命中 `Claude` 激活 `claude` 模式，命中 `ChatGPT` 激活 `chatgpt` 模式，其他普通网页不命中并自动隐藏；
  - **独立桌面端**：Windows `claude.exe` / `chatgpt.exe`；macOS `Claude`（`com.anthropic.claudefordesktop`） / `ChatGPT`（`com.openai.chat`）。
- **Windows / macOS 双端实时标题监听**：
  - **Windows 端**：在 `NativeWindowTracker` 的 `SetWinEventHook` 中新增 `EVENT_OBJECT_NAMECHANGE`（`0x800C`）监听，精准过滤顶层窗口 `OBJID_WINDOW` 且仅针对当前吸附句柄或前台窗口放行，实现同一 Brave 窗口内切换标签页秒级弹出/切换/隐藏；`all_ai` 模式下仅在前台命中时显示，切走即隐。
  - **macOS 端**：抽离 `select_macos_target_window()` 按 Quartz Z-order 精确定位前台应用首个达标主窗口（解决 Brave 多窗口后台误触发），挂载 `NSWorkspaceDidActivateApplicationNotification` 监听前台切换并结合 `75ms / 160ms` 自适应轮询同步捕捉 Brave 标签标题变更；新增 `has_screen_recording_permission()`（调用 `CGPreflightScreenCaptureAccess`）在详表给出温和授权提醒，不弹窗轰炸。
- **三态跟随模式（`HudConfig.follow_mode`）**：
  - `all_ai`（默认，`◈ 跟随全部 AI`）、`antigravity_only`（`◐ 仅随反重力`，完全保留原分屏行为）、`always`（`◉ 常驻显示`）；支持老版本 `config.json` 平滑自动迁移，按平台分别记忆顶栏主显分组（`primary_groups`）。

### 3.2 解耦多平台 Provider 插件层（`src/providers/`）
- **`BaseQuotaProvider`（`base.py`） & `ProviderRegistry`（`registry.py`）**：统一定义 `provider_id`、`display_name`、`min_poll_seconds`、`fetch()`、`build_stale_fallback()`、独立会话基线与每平台独立快照缓存及节流调度。
- **`AntigravityProvider`（`antigravity.py`）**：直接封装原有 `QuotaTracker`（`agy -p "/usage" --output-format json`），原反重力监控与保鲜容错逻辑 100% 不受影响。
- **`ClaudeProvider`（`claude.py`）**：
  - 提供防呆只读凭据配置（`provider_secrets.json`，POSIX 自动设 `0o600`），并可选只读探测本机 `~/.claude/.credentials.json`；日志绝不输出凭据明文；
  - **防风控硬约束**：后台自动轮询强制 `≥60s`（即使全局设置 30 秒也不越界），手动刷新设 12 秒冷却防抖；遇 HTTP `401/403` 自动退避 600 秒，遇 `429` 按 `Retry-After`（120～1800 秒）自动熔断并启用保鲜降级缓存。
- **`ChatGPTProvider`（`chatgpt.py`）**：
  - 混合模式：本地持久化 7 天滑动时间窗口对话事件（`chatgpt_state.json`，过期记录自动滚出恢复）+ 限流状态冷却倒计时 + 内置 Plus（3h/80）/ Team（3h/160）/ Pro（5h/300）/ 自定义档位模板，统一换算成剩余百分比与重置倒计时，并支持随时手动校准与一键归零。

### 3.3 胶囊视图、详情面板与调度协同（`src/hud_window.py` & `src/main.py`）
- **胶囊本体**：严格保留 `236×28` / 全窗 `276×32` 尺寸、等宽双生光纤轨、Apple Titanium Monochrome 配色、`Hover Peek`（`本次 ▼x.x%`）与居中磁吸力场；左区根据当前吸附平台智能轻显 `CL` / `GPT` 标识，主题自动采样在非 Antigravity 宿主下不再误读反重力本地深色配置文件。
- **Popover 详情面板**：顶部增加 `Antigravity` / `Claude` / `ChatGPT` 平台快速切换栏与来源徽标（`Brave` / `桌面` / `估算`）；Claude 面板提供防呆只读配置弹窗（`ClaudeConfigDialog`），ChatGPT 面板提供 `+1 对话` / `标记限流` / `手动校准`（`ChatGPTCalibrateDialog`）；打开模态配置窗期间增加 `_modal_open` 守卫防止详表失焦意外收起。
- **异步多源调度**：`HudController` 按平台独立派发后台线程互不阻塞，按平台独立追踪低额度桌面提醒并实时刷新双环托盘图标与菜单。

### 3.4 自动化质量验证结果（全部实测通过）
- **全量单元测试**：`17/17` 项全部 `OK`（涵盖原 `test_quota_service.py`、`test_window_dock.py` 的 9 项，以及新增 `test_multi_target_window.py`、`test_providers.py` 的 8 项双端与插件测试）。
- **4 项核心不变量校验（`tests/verify_invariants.py`）**：`[ALL INVARIANTS VERIFIED]`，包括颜色同源与对比度（实机浅色 `#F4F7FB` 对比度 `16.61:1`、深色基准 `#070708` 对比度 `17.53:1`）、居中磁吸、数据守恒（`86.0% + 14.0% = 100.0%`）与双轨对称光阶。
- **离屏 Qt 渲染与本机启动核验**：`QT_QPA_PLATFORM=offscreen` 初始化与三平台切换渲染正常（`OFFSCREEN_OK`），本机进程已重启并验证存活。

---

## 4. 设计偏好与协作规范

1. **视觉审美标准**：坚持 **Apple 工业级极简克制美学（黑曜石 × 钛银 × 霜白单色光阶）**，拒绝高饱和多色撞色与多余装饰噪点。
2. **跨平台与安全红线**：Windows + macOS 双端源码、权限引导与 CI 打包配置同步演进；不引入未必要第三方依赖（`requirements.txt` 保持仅 `PySide6` 与 macOS `pyobjc`）；大范围改造前先做 Git 自动存档。

---

## 5. 术语表

| 术语 | 在本项目中的含义 |
| :--- | :--- |
| **三态跟随模式（`follow_mode`）** | `all_ai`（跟随全部 AI 前台窗）、`antigravity_only`（仅随反重力含分屏）、`always`（全局常驻）。 |
| **Provider 插件层** | `src/providers/` 下解耦的平台配额适配器（`AntigravityProvider` / `ClaudeProvider` / `ChatGPTProvider`）。 |
| **EVENT_OBJECT_NAMECHANGE** | Windows WinEvent 窗口标题变更事件，用于零延迟捕捉 Brave 浏览器内切换标签页。 |
| **防风控熔断退避** | Claude 插件遇 HTTP 401/403/429 时自动停止后台请求并保留缓存快照的保护机制。 |
| **混合估算模式** | ChatGPT 插件结合“本地滑动时间窗次数 + 限流状态倒计时 + 手动校准”的零侵入配额模型。 |

---

## 6. 待定事项与限制说明

1. **Brave 历史对话标签标题边界**：在 Brave 访问 `chatgpt.com` 进入部分具体历史对话后，网页 `<title>` 可能仅显示会话主题而不含 `ChatGPT` 字样；在零侵入不装浏览器扩展的前提下，此时按标题规则会自动隐藏，可在 `config.json` 的 `brave_title_keywords` 自行补充关键词。
2. **macOS 真机实测待补充**：macOS 端双目标识别与 `NSWorkspace` 监听已通过单元测试及逻辑验证，但真实 Mac 上的 Brave 多窗口切换与“屏幕录制”权限引导尚待真机验证。

---

## 7. 下一步行动建议

1. **体验多平台磁吸**：直接切换到 Brave 打开 `claude.ai` 或 `chatgpt.com`，或启动 Claude/ChatGPT 桌面端，验证顶部居中磁吸与切回普通标签页自动隐匿效果。
2. **按需配置 Claude / 校准 ChatGPT**：在吸附 Claude 时点开详情面板配置只读 `sessionKey`；在吸附 ChatGPT 时选择对应订阅档位或校准当前体感余量。
3. **推送仓库并触发双端 Release**：确认本地体验满意后提交推送并打 `v1.1.0` Tag，由 GitHub Actions 自动生成 Windows `.exe` 与 macOS `.dmg/.zip` 发行包。
