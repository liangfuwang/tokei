"""本 fork 的定制功能守护测试。

这个 fork 跟随上游 cclank/tokei，同时叠加了几项本地定制（见 docs/local-customizations.md）。
合并上游时任何一项被冲掉或悄悄失效，这里都要报错。

行为测试优先；Swift 界面层没法单独跑的地方用「源码里还在」做最低限度的守护，
这类断言失败时要人工确认是上游重构了写法（改断言）还是定制真的丢了（补回来）。
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from .test_codex_limits import USAGE
except ImportError:
    from test_codex_limits import USAGE


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "Tokei" / "Sources" / "Tokei"


def source(name):
    return (SRC / name).read_text(encoding="utf-8")


class ClaudeDesktopQuotaOwnerTests(unittest.TestCase):
    """桌面版额度按组织 ID 认账号：属于额外账号时不能显示在默认账号卡上。"""

    ORG_PRIMARY = "11111111-2222-3333-4444-555555555555"
    ORG_EXTRA = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

    def _home(self, tmp, primary_org, extra_org):
        home = Path(tmp)
        if primary_org is not None:
            (home / ".claude.json").write_text(
                json.dumps({"oauthAccount": {"organizationUuid": primary_org}}), encoding="utf-8")
        (home / ".claude-acc3").mkdir()
        (home / ".claude-acc3" / ".claude.json").write_text(
            json.dumps({"oauthAccount": {"organizationUuid": extra_org}}), encoding="utf-8")
        return home

    def test_org_is_read_from_cache_url(self):
        data = (b"1/0/_dk_https://claude.ai https://claude.ai/api/organizations/"
                + self.ORG_EXTRA.upper().encode() + b"/usage?via=plan\x00")
        self.assertEqual(USAGE._claude_cache_organization(data), self.ORG_EXTRA)
        self.assertIsNone(USAGE._claude_cache_organization(b"organizations/test/usage"))

    def test_owner_by_org(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = self._home(tmp, self.ORG_PRIMARY, self.ORG_EXTRA)
            with mock.patch.object(USAGE, "HOME", str(home)):
                self.assertTrue(USAGE._claude_desktop_quota_is_primary(self.ORG_PRIMARY))
                self.assertFalse(USAGE._claude_desktop_quota_is_primary(self.ORG_EXTRA))
                self.assertFalse(USAGE._claude_desktop_quota_is_primary(
                    "99999999-9999-9999-9999-999999999999"))
                self.assertFalse(USAGE._claude_desktop_quota_is_primary(None))

    def test_unknown_primary_login_is_not_guessed(self):
        # 默认账号没有 OAuth 登录态：认不出桌面版是谁的，不统计，不再默认算到主卡
        with tempfile.TemporaryDirectory() as tmp:
            home = self._home(tmp, None, self.ORG_EXTRA)
            with mock.patch.object(USAGE, "HOME", str(home)):
                self.assertFalse(USAGE._claude_desktop_quota_is_primary(
                    "99999999-9999-9999-9999-999999999999"))
                self.assertFalse(USAGE._claude_desktop_quota_is_primary(self.ORG_EXTRA))

    def test_app_empty_quota_skips_python_desktop_scan(self):
        with mock.patch.dict(os.environ, {"TOKEI_CLAUDE_QUOTA_JSON": "{}"}), \
             mock.patch.object(USAGE, "_scan_claude_plan_raw",
                               side_effect=AssertionError("must not rescan desktop cache")):
            self.assertEqual(USAGE.scan_claude_plan(), {})


class SourceGuard(unittest.TestCase):
    def assertInSource(self, needle, name):
        self.assertTrue(needle in source(name), f"{name} 里找不到定制代码：{needle}")


def tencent_item(credits, model="claude-opus-4.7", stale_prompt=None):
    """一条 WorkBuddy / CodeBuddy 会话记录；stale_prompt 模拟子代理上陈旧的 message.usage。"""
    prompt = 1000
    return {
        "type": "function_call",
        "id": "entry-1",
        "sessionId": "session-1",
        "timestamp": "2026-09-17T12:00:00+08:00",
        "message": {"usage": {"input_tokens": stale_prompt or prompt, "output_tokens": 10,
                              "total_tokens": (stale_prompt or prompt) + 10}},
        "providerData": {
            "messageId": "generation-1",
            "requestModelId": model,
            "requestModelName": model,
            "rawUsage": {
                "prompt_tokens": prompt,
                "completion_tokens": 10,
                "total_tokens": prompt + 10,
                "prompt_cache_hit_tokens": 600,
                # Anthropic 风格的键恒为 0，真实缓存写在 OpenAI 风格的键里
                "cache_creation_input_tokens": 0,
                "prompt_cache_write_tokens": 100,
                "credit": credits,
            },
        },
    }


class TencentCreditBillingTests(unittest.TestCase):
    """腾讯系（WorkBuddy / CodeBuddy）按服务端积分计费：1,000 积分 = 50 元。"""

    def test_credit_price_is_fifty_yuan_per_thousand(self):
        self.assertEqual(USAGE._CREDIT_CNY, 0.05)

    def test_credited_request_is_billed_in_yuan_not_dollars(self):
        for model_id_first in (False, True):  # WorkBuddy / CodeBuddy
            record = USAGE._workbuddy_usage_record(tencent_item(40.0), model_id_first)
            self.assertAlmostEqual(record["credits"], 40.0)
            self.assertAlmostEqual(record["cost_cny"], 2.0)
            self.assertEqual(record["cost"], 0.0)

    def test_recalc_does_not_reprice_credit_billing_from_tokens(self):
        model = {"name": "claude-opus-4.7", "in": 1_000_000, "out": 100_000, "cr": 0, "cw": 0,
                 "reason": 0, "cost": 0.0, "cost_cny": 5.0, "credits": 100.0}
        result = {tool: {"ranges": {"all": {"models": [dict(model)], "cost": 0.0}}}
                  for tool in ("workbuddy", "workbuddy_ai", "codebuddy")}
        USAGE._recalc_costs(result)
        for tool in result:
            self.assertEqual(result[tool]["ranges"]["all"]["models"][0]["cost"], 0.0, tool)
            self.assertEqual(result[tool]["ranges"]["all"]["cost"], 0.0, tool)

    def test_old_ledger_days_are_corrected_on_read(self):
        day = {"credits": 100.0, "cost": 3.0, "cost_cny": 0,
               "models": {"claude-opus-5": {"credits": 100.0, "cost": 3.0, "cost_cny": 0}}}
        fixed = USAGE._tencent_credit_day(day)
        self.assertAlmostEqual(fixed["cost_cny"], 5.0)
        self.assertEqual(fixed["cost"], 0.0)
        self.assertEqual(day["cost"], 3.0)  # 账本本身不改

    def test_annual_estimate_matches_corrected_daily_credits(self):
        ledger = {"tools": {tool: {"2026-12-01": {"in": 20, "credits": 100, "cost": 3.0}}
                            for tool in USAGE._TENCENT_CREDIT_TOOLS}}
        original = json.dumps(ledger)
        with mock.patch.object(USAGE, "_load_ledger", return_value=ledger):
            result = USAGE.build_daily_costs("2026", refresh=False, _cache={}, _codex_days=({}, {}))
            hint = USAGE._annual_estimate(ledger, USAGE.date(2026, 12, 25))
        self.assertEqual(hint, {"year": 2026, "cost": 0, "cost_cny": 15.0})
        self.assertEqual(result["year_cost"], hint["cost"])
        self.assertEqual(result["daily"][0]["cost_cny"], hint["cost_cny"])
        self.assertEqual(json.dumps(ledger), original)

    def test_daily_yuan_includes_tencent_tools(self):
        record = USAGE._workbuddy_usage_record(tencent_item(40.0))
        cache = {"workbuddy": {"/tmp/a.jsonl": {"records": [record]}}}
        with mock.patch.object(USAGE, "_load_ledger", return_value={"tools": {}}):
            daily, _models, by_tool = USAGE._cny_breakdown(cache)
        self.assertAlmostEqual(daily[record["date"]], 2.0)
        self.assertAlmostEqual(by_tool[record["date"]]["workbuddy"], 2.0)


class WorkBuddyParsingTests(unittest.TestCase):
    def test_raw_usage_wins_over_stale_message_usage(self):
        record = USAGE._workbuddy_usage_record(tencent_item(1.0, stale_prompt=200))
        self.assertEqual(record["in"] + record["cr"] + record["cw"], 1000)

    def test_cache_write_aliases_take_the_largest_value(self):
        record = USAGE._workbuddy_usage_record(tencent_item(1.0))
        self.assertEqual(record["cw"], 100)
        self.assertEqual(USAGE._workbuddy_max_number(
            {"cache_creation_input_tokens": 0, "prompt_cache_write_tokens": 7},
            "cache_creation_input_tokens", "prompt_cache_write_tokens"), 7)

    def test_model_names_are_normalized(self):
        self.assertEqual(USAGE._normalize_agent_model("claude-opus-4-7"), "claude-opus-4.7")
        self.assertEqual(USAGE._normalize_agent_model("claude-opus-4-7-1m"), "claude-opus-4.7-1m")
        self.assertEqual(USAGE._normalize_agent_model("glm-5.3-ioa"), "glm-5.3")
        self.assertEqual(USAGE._normalize_agent_model("custom-local:gpt-5.6-sol"), "gpt-5.6-sol")


class CodeBuddyIDETests(unittest.TestCase):
    """CodeBuddy IDE 扩展的 history/**/index.json 与 CLI 的 projects/*.jsonl 合并统计。"""

    def write_ide_session(self, base, credit):
        session = base / "user" / "history" / "workspace" / "session-ide"
        (session / "messages").mkdir(parents=True)
        (session / "messages" / "msg-1.json").write_text(
            json.dumps({"extra": json.dumps({"modelId": "claude-opus-4.7"})}), encoding="utf-8")
        (session / "index.json").write_text(json.dumps({"requests": [{
            "id": "req-1", "startedAt": 1_789_000_000_000, "messages": ["msg-1"],
            "usage": {"inputTokens": 500, "outputTokens": 50, "cacheTokens": 300,
                      "cachedWriteTokens": 100, "credit": credit},
        }]}), encoding="utf-8")
        return session / "index.json"

    def test_ide_history_is_parsed_with_credit_billing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_ide_session(Path(tmp), credit=20.0)
            parsed = USAGE._parse_codebuddy_ide_file(str(path))
        record = parsed["records"][0]
        self.assertEqual(parsed["sid"], "session-ide")
        self.assertEqual(record["model"], "claude-opus-4.7")
        self.assertEqual((record["in"], record["cr"], record["cw"], record["out"]), (100, 300, 100, 50))
        self.assertAlmostEqual(record["cost_cny"], 1.0)
        self.assertEqual(record["cost"], 0.0)

    def test_scan_merges_ide_history_with_cli_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli = root / "projects" / "demo"
            cli.mkdir(parents=True)
            (cli / "main.jsonl").write_text(json.dumps(tencent_item(40.0)) + "\n", encoding="utf-8")
            ide = root / "CodeBuddyExtension"
            self.write_ide_session(ide, credit=20.0)
            cache = {"v": USAGE._SCAN_CACHE_VERSION}
            with mock.patch.object(USAGE, "CODEBUDDY_DIR", str(root / "projects")), \
                 mock.patch.object(USAGE, "CODEBUDDY_IDE_DIRS", [str(ide)]), \
                 mock.patch.object(USAGE, "ledger_touch"), \
                 mock.patch.object(USAGE, "ledger_reconcile",
                                   side_effect=lambda _tool, days, _sources=None: days):
                result = USAGE.scan_codebuddy(USAGE.range_bounds(), cache)
        usage = result["ranges"]["all"]
        self.assertAlmostEqual(usage["credits"], 60.0)
        self.assertAlmostEqual(usage["cost_cny"], 3.0)


class ClaudeExtraAccountTests(unittest.TestCase):
    """第二个 Claude 账号（~/.claude-<name>）：按各账号 history.jsonl 归属用量，只读。"""

    def make_home(self, tmp):
        home = Path(tmp)
        (home / ".claude").mkdir()
        (home / ".claude-acc2").mkdir()
        (home / ".claude-acc2" / ".claude.json").write_text("{}", encoding="utf-8")
        (home / ".claude-empty").mkdir()  # 没登录过（没有 .claude.json）不算账号
        history = lambda rows: "\n".join(
            json.dumps({"sessionId": sid, "timestamp": ts}) for sid, ts in rows) + "\n"
        (home / ".claude-acc2" / "history.jsonl").write_text(
            history([("shared", 2000), ("only-acc2", 1000)]), encoding="utf-8")
        (home / ".claude" / "history.jsonl").write_text(
            history([("shared", 1000), ("shared", 3000), ("only-main", 1000)]), encoding="utf-8")
        return home

    def test_only_logged_in_config_dirs_count_as_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = self.make_home(tmp)
            with mock.patch.object(USAGE, "HOME", str(home)):
                self.assertEqual(USAGE._claude_extra_accounts(), [("acc2", str(home / ".claude-acc2"))])

    def test_usage_follows_the_account_that_asked_last(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = self.make_home(tmp)
            cache = {}
            with mock.patch.object(USAGE, "HOME", str(home)):
                owners = USAGE._claude_session_owners(cache)
        self.assertNotIn("only-main", owners)  # 只跟踪出现在额外账号里的会话
        times = {}
        owner = lambda sid, ts: USAGE._claude_owner(owners, times, sid, ts)
        self.assertEqual(owner("only-acc2", 5000), "acc2")
        self.assertEqual(owner("shared", 1500), "")      # 默认账号 1000 提问
        self.assertEqual(owner("shared", 2500), "acc2")  # acc2 2000 接手
        self.assertEqual(owner("shared", 3500), "")      # 默认账号 3000 又接回
        self.assertEqual(owner("only-main", 5000), "")

    def test_unrecorded_sessions_follow_session_owner_record(self):
        # claude -p / SDK 子进程不写 history.jsonl：按会话文件开头的 session-owner 认账号，
        # 只有 accountUuid（缺失时 organizationUuid）恰好对上一个额外账号才归它，否则仍归默认账号
        with tempfile.TemporaryDirectory() as tmp:
            home = self.make_home(tmp)
            (home / ".claude-acc2" / ".claude.json").write_text(json.dumps({"oauthAccount": {
                "accountUuid": "AAAA-2", "organizationUuid": "org-2"}}), encoding="utf-8")
            (home / ".claude-acc3").mkdir()
            (home / ".claude-acc3" / ".claude.json").write_text(json.dumps({"oauthAccount": {
                "accountUuid": "aaaa-3", "organizationUuid": "org-3"}}), encoding="utf-8")
            proj = home / ".claude" / "projects" / "-p"
            proj.mkdir(parents=True)
            owner_line = lambda sid, uuid, org: json.dumps({
                "type": "session-owner", "accountUuid": uuid, "organizationUuid": org,
                "sessionId": sid}) + "\n"
            files = {
                "sdk-acc2": owner_line("sdk-acc2", "aaaa-2", "org-x"),
                "sdk-org3": owner_line("sdk-org3", None, "ORG-3"),
                "sdk-main": owner_line("sdk-main", "main-uuid", "main-org"),
                "only-acc2": owner_line("only-acc2", "aaaa-3", "org-3"),  # history 优先
                "old-file": json.dumps({"type": "user", "sessionId": "old-file"}) + "\n",
            }
            for sid, text in files.items():
                (proj / f"{sid}.jsonl").write_text(text, encoding="utf-8")
            sub = proj / "sdk-acc2" / "subagents"
            sub.mkdir(parents=True)
            (sub / "agent-1.jsonl").write_text("{}\n", encoding="utf-8")
            paths = [str(p) for p in proj.rglob("*.jsonl")]
            cache = {}
            with mock.patch.object(USAGE, "HOME", str(home)), \
                 mock.patch.object(USAGE, "CLAUDE_DIR", str(home / ".claude" / "projects")):
                owners = USAGE._claude_session_owners(cache)
                extra = USAGE._claude_unrecorded_session_owners(cache, paths, owners)
                self.assertEqual(extra, {"sdk-acc2": [[0, "acc2"]], "sdk-org3": [[0, "acc3"]]})
                # 换登录后按新的登录态重新对照（原始记录有缓存，对照不缓存）
                (home / ".claude-acc2" / ".claude.json").write_text("{}", encoding="utf-8")
                self.assertEqual(USAGE._claude_unrecorded_session_owners(cache, paths, owners),
                                 {"sdk-org3": [[0, "acc3"]]})
        times = {}
        merged = {**owners, **extra}
        self.assertEqual(USAGE._claude_owner(merged, times, "sdk-acc2", 5000), "acc2")
        self.assertEqual(USAGE._claude_owner(merged, times, "sdk-main", 5000), "")
        self.assertEqual(USAGE._claude_owner(merged, times, "only-acc2", 5000), "acc2")

    def test_scan_claude_uses_session_owner_for_unrecorded_sessions(self):
        src = (ROOT / "usage.30s.py").read_text(encoding="utf-8")
        self.assertIn("_claude_unrecorded_session_owners(cache, list(fc.keys()), owners)", src)

    def test_account_split_survives_cached_day_summaries(self):
        from datetime import datetime, timedelta
        from test_claude_dedup import assistant
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "projects")
            project = root / "project"
            project.mkdir(parents=True)
            now = datetime.now().astimezone()
            before = assistant("first", 12, timestamp=now - timedelta(seconds=4))
            after = assistant("second", 25, timestamp=now)
            single = assistant("third", 42, timestamp=now)
            (project / "shared.jsonl").write_text("".join(json.dumps(r) + "\n" for r in (before, before, after)))
            (project / "single.jsonl").write_text(json.dumps(single) + "\n")
            owners = {"shared": [[0, "acc2"], [int(now.timestamp() * 1000) - 2000, ""]],
                      "single": [[0, "acc3"]]}
            with mock.patch.multiple(USAGE, HOME=tmp, CLAUDE_DIR=str(root), _SCAN_SHARD_BUCKET_BYTES=1,
                                     _SCAN_CACHE_FILE=str(Path(tmp, "scan_cache.json")),
                                     _LEDGER_CACHE={"data": {"tools": {}}, "dirty": False, "urgent": False},
                                     _claude_session_owners=lambda _: owners):
                cache = {"v": USAGE._SCAN_CACHE_VERSION, "_pricing_fingerprint": USAGE._PRICING_FINGERPRINT}
                bounds = USAGE.range_bounds()
                first = USAGE.scan_claude(bounds, cache)
                self.assertEqual(first["ranges"]["all"]["in"], 79)
                self.assertEqual(first["accounts"]["acc2"]["all"]["in"], 12)
                self.assertEqual(first["accounts"]["acc3"]["all"]["in"], 42)
                USAGE._save_scan_cache(cache)
                warm = USAGE._load_scan_cache(scan_summary=True)
                self.assertIsInstance(warm["claude"], USAGE._ClaudeScanSummary)
                self.assertEqual(USAGE.scan_claude(bounds, warm), first)
                owners["shared"] = [[0, "acc2"]]
                self.assertEqual(USAGE.scan_claude(bounds, warm)["accounts"]["acc2"]["all"]["in"], 37)

    def test_desktop_usage_follows_unique_account_after_dedup_and_cache_reload(self):
        from test_claude_desktop import DB, STORE, KEY, conversation, database, stored, write
        from test_claude_dedup import assistant
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            desktop = home / "Claude"
            cli = home / ".claude/projects"
            config = home / ".claude-extra/.claude.json"
            write(config, {"oauthAccount": {"accountUuid": "private-account"}})
            write(cli / "p/shared.jsonl", assistant("one", 10, request_id="r"))
            write(home / ".claude-extra/history.jsonl", {"sessionId": "shared", "timestamp": 1})
            write(desktop / "local-agent-mode-sessions/private-account/org/session/.claude/projects/p/cowork.jsonl",
                  assistant("two", 23))
            db = desktop / "IndexedDB/https_claude.ai_0.indexeddb.leveldb"
            rows = [dict(assistant("one", 12), session_id="shared"), assistant("three", 7)]
            database(db, [DB, STORE, (KEY, stored(conversation(rows)))])
            with mock.patch.multiple(USAGE, HOME=str(home), CLAUDE_DIR=str(cli),
                                     CLAUDE_DESKTOP_DIRS=[str(desktop)], _SCAN_SHARD_BUCKET_BYTES=1,
                                     _SCAN_CACHE_FILE=str(home / "cache.json"),
                                     _LEDGER_CACHE={"data": {"tools": {}}, "dirty": False, "urgent": False}):
                cache = {"v": USAGE._SCAN_CACHE_VERSION, "_pricing_fingerprint": USAGE._PRICING_FINGERPRINT}
                def check(expected):
                    scan = USAGE.scan_claude(USAGE.range_bounds(), cache)
                    self.assertTrue(scan["desktop_recorded_only"])
                    self.assertEqual(scan["ranges"]["all"]["in"], 42)
                    self.assertEqual(scan["accounts"]["extra"]["all"]["in"], expected)
                check(42)
                self.assertNotIn("private-account", json.dumps(cache["_claude_desktop_index"]))
                USAGE._save_scan_cache(cache)
                cache = USAGE._load_scan_cache(scan_summary=True)
                with mock.patch.object(USAGE, "_indexeddb_latest", side_effect=AssertionError):
                    check(42)
                    write(config, {"oauthAccount": {"accountUuid": "different"}})
                    check(12)

    def test_no_extra_accounts_means_no_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".claude").mkdir()
            with mock.patch.object(USAGE, "HOME", tmp):
                self.assertEqual(USAGE._claude_session_owners({}), {})

    def test_collector_outputs_account_usage(self):
        self.assertIn('"account_usage"', (ROOT / "usage.30s.py").read_text(encoding="utf-8"))


class SwiftCustomizationTests(SourceGuard):
    @unittest.skipUnless(sys.platform == "darwin", "Native Swift app tests require macOS")
    def test_account_split_adds_up_to_total(self):
        """默认账号 + 额外账号 必须恒等于总量（Model.swift 的 primaryAccount / account）。"""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "local-customizations-check"
            build = subprocess.run(
                ["swiftc", "-parse-as-library", str(SRC / "Model.swift"), str(SRC / "L10n.swift"),
                 str(SRC / "ClaudeAccountDisplayNames.swift"), str(SRC / "PanelClock.swift"),
                 str(ROOT / "tests/swift/LocalCustomizationsCheck.swift"), "-o", str(binary)],
                capture_output=True, text=True, cwd=ROOT)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(binary)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            self.assertIn("local customization checks passed", run.stdout)

    # 以下为源码级守护：界面层不单独编译运行，只确认定制代码还在。
    def test_time_zone_picker_covers_sync_and_quota_without_changing_usage(self):
        panel = source("PanelView.swift")
        default = "@AppStorage(PanelClock.defaultsKey) private var displayClock = PanelClock.defaultMode"
        self.assertEqual(panel.count(default), 2)
        self.assertInSource(default, "QuotaHistoryView.swift")
        self.assertIn("else if displayClock == .dual, x.hasQuotaData", panel)
        self.assertIn('Picker(L("显示时区"), selection: $displayClock)', panel)
        self.assertIn("Text(displayClock.resetLabel(reset))", panel)
        self.assertIn("displayClock.clock(store.lastRefreshAt", panel)
        self.assertIn("displayClock.stamp(Int(p.lastSync.timeIntervalSince1970)", panel)
        self.assertIn("store.lastSyncAt.map", panel)
        self.assertIn("quotaUpdateStamp(updated)", panel)
        self.assertNotIn("panelDisplayTimeZone", (ROOT / "usage.30s.py").read_text())

    def test_extra_claude_accounts_get_their_own_cards(self):
        self.assertInSource("u.claude.primaryAccount", "PanelView.swift")
        self.assertInSource('ClaudeAccountDisplayNames.title(for: "claude-\\(name)"', "PanelView.swift")
        pane = source("PanelView.swift").split("private var settingsPane:", 1)[1]
        cards = pane.split("case .cards:", 1)[1].split("case .menu:", 1)[0]
        self.assertIn("settingsClaudeAccountNamesSection", cards)
        self.assertIn("settingsAgentsSection", cards)
        self.assertInSource("fitTitle: true, canCopy: toolID != nil", "PanelView.swift")
        self.assertInSource(".lineLimit(fitTitle ? 1 : nil)", "Design.swift")
        self.assertInSource("@AppStorage(ClaudeAccountDisplayNames.defaultsKey)", "PanelView.swift")

    def test_claude_account_cards_can_be_hidden(self):
        # 按账号隐藏卡片只影响 visible，不改用量归属与总量
        self.assertInSource("@AppStorage(ClaudeAccountDisplayNames.hiddenDefaultsKey)", "PanelView.swift")
        self.assertInSource('!ClaudeAccountDisplayNames.isHidden("claude", in: claudeAccountHiddenCards)', "PanelView.swift")
        self.assertInSource('!ClaudeAccountDisplayNames.isHidden("claude-\\(name)", in: claudeAccountHiddenCards)', "PanelView.swift")
        self.assertInSource("ClaudeAccountDisplayNames.updatingHidden(", "PanelView.swift")

    def test_cards_are_sorted_by_usage_including_extra_accounts(self):
        # 上游 v1.0.47 起自带按用量排序；本 fork 让它认得额外账号卡，默认账号卡只按默认账号的量排
        self.assertInSource("UsageCardOrdering.sorted", "PanelView.swift")
        self.assertInSource('id.hasPrefix("claude-")', "UsageCardOrdering.swift")
        self.assertInSource('case "claude": return u.claude.primaryAccount', "UsageCardOrdering.swift")

    def test_combined_cycle_spend_is_not_shown_as_one_accounts_bill(self):
        self.assertInSource("showCycleSpend: u.claude.accountNames.isEmpty", "PanelView.swift")
        self.assertInSource("toolID: nil, showCycleSpend: false", "PanelView.swift")
        self.assertInSource('if showCycleSpend {\n                        CycleSpendRow(tool: "claude"', "PanelView.swift")

    def test_extra_account_quota_is_read_only_from_its_own_keychain_item(self):
        self.assertInSource("func fetchExtraAccountQuotas", "ClaudeCLIQuotaBridge.swift")
        self.assertInSource('"\\(defaultKeychainService)-\\(hash)"', "ClaudeCLIQuotaBridge.swift")
        self.assertInSource('claude["extra_accounts"]', "DataLoader.swift")

    def test_desktop_quota_goes_to_the_account_the_desktop_app_is_logged_into(self):
        # Claude 桌面版可能登录的是额外账号：按缓存 URL 的组织 ID 对 .claude.json 认账号，不能一律算默认账号
        self.assertInSource("claudeCacheOrganization(data)", "DataLoader.swift")
        self.assertInSource("switch claudeDesktopOwner(org: snapshot.org", "DataLoader.swift")
        # 认不出账号就不统计，不兜底算主卡（2026-12-15 用户要求）
        self.assertInSource("guard let org = org?.lowercased() else { return .other }", "DataLoader.swift")
        self.assertNotIn("primaryOrg == nil && matches.isEmpty ? .primary",
                         source("DataLoader.swift"))
        self.assertInSource("mergeDesktopQuota(desktop.quota, into: extras, account: desktop.name)",
                            "DataLoader.swift")
        self.assertInSource('environment["TOKEI_CLAUDE_QUOTA_JSON"] = nativeClaudeQuotaJSON() ?? "{}"',
                            "DataLoader.swift")

    def test_deepseek_harness_reads_cli_and_desktop_sessions(self):
        self.assertInSource(".dsh/sessions", "DataLoader.swift")
        self.assertInSource("dsh-desktop/harness/sessions", "DataLoader.swift")
        self.assertInSource("DSH Desktop/harness/sessions", "DataLoader.swift")

    def test_dashboard_shows_tencent_yuan(self):
        self.assertInSource("usage.workbuddy.ranges, usage.workbuddyAI.ranges, usage.codebuddy.ranges", "DashboardView.swift")
        self.assertInSource('day.cny_by_tool?["workbuddy"]', "DashboardView.swift")
        self.assertInSource('L("未计费")', "Design.swift")

    def test_local_build_never_installs_an_upstream_package(self):
        """官方安装包不含本地定制，本地版只能提示有新版，不能下载安装。"""
        self.assertInSource("isLocalBuild", "Updater.swift")
        self.assertInSource("localBuildUpdateAvailable", "Updater.swift")
        self.assertInSource("guard !Self.isLocalBuild else { return }", "Updater.swift")


class SyncToolingTests(unittest.TestCase):
    def test_sync_script_exists_and_parses(self):
        script = ROOT / "scripts" / "sync-upstream.sh"
        self.assertTrue(os.access(script, os.X_OK))
        self.assertEqual(subprocess.run(["bash", "-n", str(script)]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
