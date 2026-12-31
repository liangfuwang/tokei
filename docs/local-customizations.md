# 本 fork 的本地定制

这个 fork 跟随上游 [cclank/tokei](https://github.com/cclank/tokei)，在上游之上叠加下面几项定制。
每项都有守护测试（`tests/test_local_customizations.py`），合并上游时丢了或失效会直接报错。

## 跟随上游的流程

1. 每天 10:00 有定时任务检查上游（`scripts/install-upstream-check.sh` 安装），发了新版本会弹 macOS 通知，同一版本只通知一次。只检查，不合并。
2. 运行 `scripts/sync-upstream.sh`。它会：
   1. fetch 上游，预演冲突；
   2. 在新分支 `sync/<版本>` 上合并；
   3. 跑定制守护测试（必须全过），再跑全套测试，和合并前对比，只报新增失败；
   4. 打本地包（`TOKEI_LOCAL_BUILD=1`）。

   它不推送、不安装、不动 main。
3. 有冲突时脚本停在 sync 分支上。按下表保住定制、解决冲突并提交，然后运行 `scripts/sync-upstream.sh --verify`。
4. 确认无误后执行 `git checkout main && git merge --ff-only sync/<版本>`，再安装、推送到 fork。

本地版（`TokeiLocalBuild=true`）的「检查更新」查到上游新版时只提示，不会下载安装官方包，因为官方包不含这些定制。

全套测试只有正常完成后才比较失败用例；导入崩溃、进程中断、零用例或缺少基线时的失败都会阻止验证通过。
Swift 原生行为测试仅在 macOS 运行，Python 与源码守护仍在 Windows/Linux 运行。
若本机 Command Line Tools 缺少 SwiftUI 宏插件，可与打包脚本一样使用兼容 SDK：
`SDKROOT=/Library/Developer/CommandLineTools/SDKs/MacOSX26.sdk python3 -m unittest discover -s tests`（需已安装该 SDK）。

## 定制清单

| 定制 | 位置 | 合并时注意 |
|---|---|---|
| 腾讯积分计费：WorkBuddy / CodeBuddy 有积分时 ¥ = 积分 × 0.05（1,000 积分 = 50 元），美元置 0 | `usage.30s.py`：`_CREDIT_CNY`、`_workbuddy_usage_record`、`_parse_codebuddy_ide_file`、`_recalc_costs` 里腾讯系分支 | 上游没有积分概念，常把这几处改回按价格表估美元 |
| 账本旧天读取时按积分纠正；按天 / 回顾的人民币含腾讯系 | `usage.30s.py`：`_tencent_credit_day`、`_cny_breakdown`、`build_daily_costs`、`build_wrapped`、`_annual_estimate` | 首页年度预估与年度明细都按天级积分折算，只改返回值，不写账本 |
| CodeBuddy IDE 扩展 `history/**/index.json` 与 CLI 合并统计 | `usage.30s.py`：`CODEBUDDY_IDE_DIRS`、`scan_codebuddy` | |
| WorkBuddy：rawUsage 优先于陈旧的 message.usage；缓存写多套键取最大；模型名 `claude-opus-4-7` 统一成 `4.7` | `usage.30s.py`：`_workbuddy_usage_record`、`_workbuddy_max_number`、`_normalize_agent_model` | 改解析逻辑要调高 `_WORKBUDDY_PARSER_VERSION` |
| DeepSeek Harness 同时读 CLI（`~/.dsh`）和桌面版会话 | `DataLoader.swift` 的 DSH 解压部分 | |
| 多个 Claude Code 账号（`~/.claude-<name>`）：按各账号 history.jsonl 归属用量；history 里没有的会话（`claude -p` / SDK 子进程）按会话文件开头的 `session-owner`（accountUuid，缺失时 organizationUuid）恰好对上一个额外账号 `.claude.json` 才归它，否则归默认账号；额外账号的额度只读它自己的钥匙串条目；额外账号单独成卡 | `usage.30s.py`：`_claude_*`（含 `_claude_unrecorded_session_owners`、`_claude_account_days`）、`claude.account_usage`；`ClaudeCLIQuotaBridge.swift`、`DataLoader.swift`、`Model.swift`（`primaryAccount` / `account(_:)`）、`PanelView.swift` | 单账号会话复用日摘要，切换过账号的会话按事件时间归属。默认账号 + 额外账号必须恒等于总量。后台按账号独立刷新，对账号目录和钥匙串只读 |
| Claude Desktop / Cowork 用量随上游去重，复用会话归属，桌面独有的记录按会话目录或 IndexedDB 身份匹配额外账号 | `usage.30s.py` 的 `_claude_desktop_accounts`、`_claude_account_days` | 只拆分上游已去重的用量。IndexedDB 仅缓存匹配键，换登录后重新对照。无法唯一匹配的用量留在总量减去额外账号后的余额中 |
| Claude 桌面版额度按登录账号归卡：缓存 URL 的组织 ID 对照各配置目录 `.claude.json` 的 `oauthAccount.organizationUuid`；属于额外账号时并入该账号卡（与其 CLI 额度择新），主卡只用默认账号自己的 CLI 额度；App 判定主卡无额度时给采集器传 `{}`，采集器不再自扫桌面缓存 | `DataLoader.swift`：`claudeCacheOrganization`、`claudeDesktopOwner`、`mergeDesktopQuota`；`usage.30s.py`：`_claude_cache_organization`、`_claude_desktop_quota_is_primary`、`scan_claude_plan` | 只读 `.claude.json`，不碰钥匙串；只有组织 ID 恰好对上一个账号才归卡；认不出组织 ID、对不上任何账号或对上多个时一律不统计（2026-12-15 起，不再兜底算主卡） |
| Claude 多账号卡不显示工具汇总的「本周期已花」；单账号保留上游周期费用行，额度曲线页仍可查看工具汇总 | `PanelView.swift` 的 `claudeBlock(showCycleSpend:)` | 上游周期费用尚未按账号拆分，不能把所有账号合计冒充单个账号账单 |
| 首页卡片按当前范围 token 用量从大到小排序（只排序，不改卡片大小），额外账号卡也参与排序 | 上游 v1.0.47 起自带排序；本 fork 只改 `UsageCardOrdering.swift` 的 `tokens(for:)`：认得 `claude-<name>`，默认账号卡按 `primaryAccount` 排 | 上游改这个函数时保住这两处 |
| Claude 账号显示名：「设置 → 卡片」里按配置目录自定义，默认账号和额外账号均支持，留空保留原名称；只存本机偏好，不同步、不写账号目录 | `ClaudeAccountDisplayNames.swift`、`PanelView.swift` 的 `settingsClaudeAccountNamesSection` 与卡片标题；偏好键 `claudeAccountDisplayNames` | 保留卡片 ID 和原始账号名，不能用显示名参与用量归属或额度匹配；个人显示名不能硬编码进仓库 |
| Claude 账号卡片按账号隐藏：设置「Claude 账号显示名」里每个账号有「在面板显示」开关，关掉只隐藏该卡（含底部「暂无用量」一行） | `ClaudeAccountDisplayNames.swift` 的 `hiddenIDs`/`updatingHidden`、`PanelView.swift` 卡片 `visible`；偏好键 `claudeAccountHiddenCards` | 只改 visible，不改用量归属、总量和菜单栏额度；总开关 showClaude 仍控制全部 Claude 卡 |
| 仪表盘：腾讯系人民币；有用量无价钱时显示「未计费」 | `DashboardView.swift`、`Design.swift` 的 `StatBar` | |
| 面板、同步与额度时区：默认跟随系统，单行显示，不重复城市名。也可固定到北京或洛杉矶，双时区仅在手动选择后显示 | `PanelClock.swift`、`PanelView.swift`、`main.swift`，偏好键 `panelDisplayTimeZone` | 从同一个时间戳独立换算，双时区跨日标明日期。只影响显示，不改变采集、账本日界、倒计时或同步数据 |
| 本地版不安装官方包 | `Updater.swift`：`localBuildUpdateAvailable` | 手动查到新版只提示，在展示升级按钮和下载前拦截。离线验证见 `tests/test_update_interactions.py` |

## 历史账本限制

旧版 WorkBuddy 账本可能残留同一模型的不同名称条目，使模型明细积分合计高于卡片总积分。
当前人民币总额以天级积分为准，模型人民币明细已避免重复分配；模型积分残留尚未清理。
处理这类历史数据前需核对原始记录，不能直接按名称相似或积分大小删除账本条目。
