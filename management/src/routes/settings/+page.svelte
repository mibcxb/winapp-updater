<script lang="ts">
  import { onMount } from "svelte";
  import { base } from "$app/paths";
  import { api } from "$lib/api";

  interface SecretMask {
    configured: boolean;
    last4?: string;
    decryption_failed?: boolean;
  }

  interface SettingsResponse {
    settings: Record<string, unknown>;
    version: number;
  }

  interface LlmTestResult {
    ok: boolean;
    latency_ms: number;
    error: string | null;
  }

  interface SearchTestResult {
    ok: boolean;
    count: number;
    error: string | null;
  }

  const UNCHANGED = "__unchanged__";

  let version = $state(0);
  let loading = $state(true);
  let loaded = $state(false);
  let error = $state("");
  let message = $state("");

  let llmBaseUrl = $state("");
  let llmModel = $state("");
  let llmTimeout = $state(60);
  let llmKeyMask = $state<SecretMask>({ configured: false });
  let llmKeyInput = $state("");

  let searchProvider = $state("fake");
  let searchKeyMask = $state<SecretMask>({ configured: false });
  let searchKeyInput = $state("");

  let discoveryThreshold = $state(0.6);
  let consecutiveHits = $state(2);

  let maxJobsPerMinute = $state(60);
  let domainRateLimit = $state(2);
  let siteRequestRateLimit = $state(5);
  let siteRequestMaxPending = $state(100);

  let computeDownloadHash = $state(true);
  let downloadHashMaxBytes = $state(200 * 1024 * 1024);
  let trustDownloadHash = $state(true);

  let evidenceRetentionDays = $state(30);
  let quarantineMaxBytes = $state(2 * 1024 * 1024);
  let quarantineTimeout = $state(10);

  let keywordResearchEnabled = $state(true);
  let keywordResearchHour = $state(3);
  let keywordResearchMaxKeywords = $state(50);
  let keywordResearchQueries = $state(2);
  let keywordResearchCooldownDays = $state(30);
  let keywordRetentionDays = $state(180);
  let keywordReportRateLimit = $state(20);
  let keywordReportDailyLimit = $state(100);

  let saving = $state(false);
  let llmTesting = $state(false);
  let llmTestMessage = $state("");
  let llmTestError = $state("");
  let searchTesting = $state(false);
  let searchTestMessage = $state("");
  let searchTestError = $state("");

  function asString(value: unknown, fallback = ""): string {
    return typeof value === "string" ? value : fallback;
  }

  function asNumber(value: unknown, fallback: number): number {
    return typeof value === "number" && Number.isFinite(value) ? value : fallback;
  }

  function asBoolean(value: unknown, fallback: boolean): boolean {
    return typeof value === "boolean" ? value : fallback;
  }

  function asSecret(value: unknown): SecretMask {
    if (value && typeof value === "object") {
      return value as SecretMask;
    }
    return { configured: false };
  }

  async function load(): Promise<boolean> {
    loading = true;
    error = "";
    message = "";
    try {
      const data = await api<SettingsResponse>("/settings");
      const settings = data.settings;
      version = data.version;

      llmBaseUrl = asString(settings.llm_base_url);
      llmModel = asString(settings.llm_model);
      llmTimeout = asNumber(settings.llm_timeout_s, 60);
      llmKeyMask = asSecret(settings.llm_api_key);

      searchProvider = asString(settings.search_provider, "fake");
      searchKeyMask = asSecret(settings.search_api_key);

      discoveryThreshold = asNumber(settings.discovery_threshold, 0.6);
      consecutiveHits = asNumber(settings.consecutive_hits_required, 2);

      maxJobsPerMinute = asNumber(settings.max_jobs_per_minute, 60);
      domainRateLimit = asNumber(settings.domain_rate_limit_s, 2);
      siteRequestRateLimit = asNumber(settings.site_request_rate_limit, 5);
      siteRequestMaxPending = asNumber(settings.site_request_max_pending, 100);

      computeDownloadHash = asBoolean(settings.compute_download_hash, true);
      downloadHashMaxBytes = asNumber(
        settings.download_hash_max_bytes,
        200 * 1024 * 1024,
      );
      trustDownloadHash = asBoolean(settings.trust_download_hash, true);

      evidenceRetentionDays = asNumber(settings.evidence_retention_days, 30);
      quarantineMaxBytes = asNumber(
        settings.quarantine_max_bytes,
        2 * 1024 * 1024,
      );
      quarantineTimeout = asNumber(settings.quarantine_timeout_s, 10);

      keywordResearchEnabled = asBoolean(settings.keyword_research_enabled, true);
      keywordResearchHour = asNumber(settings.keyword_research_hour, 3);
      keywordResearchMaxKeywords = asNumber(
        settings.keyword_research_max_keywords,
        50,
      );
      keywordResearchQueries = asNumber(
        settings.keyword_research_queries_per_keyword,
        2,
      );
      keywordResearchCooldownDays = asNumber(
        settings.keyword_research_cooldown_days,
        30,
      );
      keywordRetentionDays = asNumber(settings.keyword_retention_days, 180);
      keywordReportRateLimit = asNumber(settings.keyword_report_rate_limit, 20);
      keywordReportDailyLimit = asNumber(settings.keyword_report_daily_limit, 100);
      loaded = true;
      return true;
    } catch (err) {
      loaded = false;
      error = err instanceof Error ? err.message : "加载设置失败";
      return false;
    } finally {
      loading = false;
    }
  }

  function validate(): string {
    const nonNegative: Array<[string, number, boolean]> = [
      ["域名限流间隔", domainRateLimit, false],
      ["提交限流次数", siteRequestRateLimit, true],
      ["最大待处理提交", siteRequestMaxPending, true],
      ["下载哈希最大字节数", downloadHashMaxBytes, true],
      ["隔离区最大字节数", quarantineMaxBytes, true],
    ];
    for (const [label, value, integer] of nonNegative) {
      if (!Number.isFinite(value) || value < 0) {
        return `${label}必须是不小于 0 的数字。`;
      }
      if (integer && !Number.isInteger(value)) {
        return `${label}必须是整数。`;
      }
    }
    if (!Number.isFinite(llmTimeout) || llmTimeout <= 0) {
      return "LLM 超时必须大于 0。";
    }
    if (
      !Number.isFinite(discoveryThreshold) ||
      discoveryThreshold < 0 ||
      discoveryThreshold > 1
    ) {
      return "发现阈值必须在 0 到 1 之间。";
    }
    if (!Number.isInteger(consecutiveHits) || consecutiveHits < 1) {
      return "连续命中次数必须是不小于 1 的整数。";
    }
    if (!Number.isInteger(maxJobsPerMinute) || maxJobsPerMinute < 1) {
      return "每分钟任务数必须是不小于 1 的整数。";
    }
    if (!Number.isInteger(evidenceRetentionDays) || evidenceRetentionDays < 1) {
      return "证据保留天数必须是不小于 1 的整数。";
    }
    if (!Number.isFinite(quarantineTimeout) || quarantineTimeout <= 0) {
      return "隔离区超时必须大于 0。";
    }
    if (
      searchProvider !== "fake" &&
      searchProvider !== "deepseek" &&
      searchProvider !== "brave" &&
      searchProvider !== "auto"
    ) {
      return "Search Provider 只能是 fake、deepseek、brave 或 auto。";
    }
    if (
      !Number.isInteger(keywordResearchHour) ||
      keywordResearchHour < 0 ||
      keywordResearchHour > 23
    ) {
      return "关键词研究小时必须在 0 到 23 之间。";
    }
    if (
      !Number.isInteger(keywordResearchMaxKeywords) ||
      keywordResearchMaxKeywords < 1 ||
      keywordResearchMaxKeywords > 200
    ) {
      return "每晚最大关键字数必须在 1 到 200 之间。";
    }
    if (
      !Number.isInteger(keywordResearchQueries) ||
      keywordResearchQueries < 1 ||
      keywordResearchQueries > 5
    ) {
      return "每个关键字的搜索词数必须在 1 到 5 之间。";
    }
    if (
      !Number.isInteger(keywordResearchCooldownDays) ||
      keywordResearchCooldownDays < 1 ||
      keywordResearchCooldownDays > 365
    ) {
      return "关键字冷却天数必须在 1 到 365 之间。";
    }
    if (
      !Number.isInteger(keywordRetentionDays) ||
      keywordRetentionDays < 1 ||
      keywordRetentionDays > 3650
    ) {
      return "关键字保留天数必须在 1 到 3650 之间。";
    }
    if (
      !Number.isInteger(keywordReportRateLimit) ||
      keywordReportRateLimit < 1 ||
      keywordReportRateLimit > 1000
    ) {
      return "关键字上报每小时限流必须在 1 到 1000 之间。";
    }
    if (
      !Number.isInteger(keywordReportDailyLimit) ||
      keywordReportDailyLimit < 0 ||
      keywordReportDailyLimit > 10000
    ) {
      return "关键字上报每日限流必须在 0 到 10000 之间。";
    }
    return "";
  }

  async function save(event: SubmitEvent) {
    event.preventDefault();
    if (saving) return;

    const invalid = validate();
    if (invalid) {
      error = invalid;
      message = "";
      return;
    }

    saving = true;
    error = "";
    message = "";
    try {
      const patch: Record<string, unknown> = {
        llm_base_url: llmBaseUrl.trim(),
        llm_api_key: llmKeyInput.trim() || UNCHANGED,
        llm_model: llmModel.trim(),
        llm_timeout_s: llmTimeout,
        search_provider: searchProvider,
        search_api_key: searchKeyInput.trim() || UNCHANGED,
        discovery_threshold: discoveryThreshold,
        consecutive_hits_required: consecutiveHits,
        max_jobs_per_minute: maxJobsPerMinute,
        domain_rate_limit_s: domainRateLimit,
        compute_download_hash: computeDownloadHash,
        download_hash_max_bytes: downloadHashMaxBytes,
        trust_download_hash: trustDownloadHash,
        evidence_retention_days: evidenceRetentionDays,
        site_request_rate_limit: siteRequestRateLimit,
        site_request_max_pending: siteRequestMaxPending,
        quarantine_max_bytes: quarantineMaxBytes,
        quarantine_timeout_s: quarantineTimeout,
        keyword_research_enabled: keywordResearchEnabled,
        keyword_research_hour: keywordResearchHour,
        keyword_research_max_keywords: keywordResearchMaxKeywords,
        keyword_research_queries_per_keyword: keywordResearchQueries,
        keyword_research_cooldown_days: keywordResearchCooldownDays,
        keyword_retention_days: keywordRetentionDays,
        keyword_report_rate_limit: keywordReportRateLimit,
        keyword_report_daily_limit: keywordReportDailyLimit,
      };
      const result = await api<{ version: number }>("/settings", {
        method: "PUT",
        body: JSON.stringify(patch),
      });
      llmKeyInput = "";
      searchKeyInput = "";
      const refreshed = await load();
      if (refreshed) {
        message = `设置已保存，当前版本 v${result.version}。`;
      } else {
        message = "";
      }
    } catch (err) {
      error = err instanceof Error ? err.message : "保存设置失败";
    } finally {
      saving = false;
    }
  }

  async function testLlm() {
    if (llmTesting) return;
    llmTesting = true;
    llmTestMessage = "";
    llmTestError = "";
    try {
      const result = await api<LlmTestResult>("/settings/test-llm", {
        method: "POST",
        body: JSON.stringify({
          base_url: llmBaseUrl.trim() || null,
          api_key: llmKeyInput.trim() || UNCHANGED,
          model: llmModel.trim() || null,
          timeout_s: llmTimeout,
        }),
      });
      if (result.ok) {
        llmTestMessage = `连接成功，延迟 ${result.latency_ms} ms。`;
      } else {
        llmTestError = `连接失败：${result.error ?? "未知错误"}`;
      }
    } catch (err) {
      llmTestError = err instanceof Error ? err.message : "测试连接失败";
    } finally {
      llmTesting = false;
    }
  }

  async function testSearch() {
    if (searchTesting) return;
    searchTesting = true;
    searchTestMessage = "";
    searchTestError = "";
    try {
      const result = await api<SearchTestResult>("/settings/test-search", {
        method: "POST",
        body: JSON.stringify({
          provider: searchProvider,
          api_key: searchKeyInput.trim() || UNCHANGED,
        }),
      });
      if (result.ok) {
        searchTestMessage = `连接成功，返回 ${result.count} 条结果。`;
      } else {
        searchTestError = `连接失败：${result.error ?? "未知错误"}`;
      }
    } catch (err) {
      searchTestError = err instanceof Error ? err.message : "测试连接失败";
    } finally {
      searchTesting = false;
    }
  }

  onMount(() => {
    void load();
  });
</script>

<svelte:head>
  <title>设置 · 管理台</title>
</svelte:head>

<div class="header">
  <div>
    <h1>设置</h1>
    <p class="subtitle">运行时配置保存后立即生效；版本号每次保存递增。</p>
  </div>
  <div class="head-actions">
    <span class="version">v{version}</span>
    <button class="refresh" type="button" onclick={() => void load()} disabled={loading || saving}>
      {loading ? "加载中…" : "刷新"}
    </button>
  </div>
</div>

{#if error}
  <p class="error" role="alert">{error}</p>
{/if}
{#if message}
  <p class="notice" role="status">{message}</p>
{/if}

{#if loading && !loaded}
  <p class="muted">正在加载设置…</p>
{:else if !loaded}
  <section class="card load-error">
    <h2>无法加载设置</h2>
    <p class="muted">
      为避免用默认值覆盖线上配置，保存功能已禁用。请确认 API 可用后重试。
    </p>
    <button type="button" onclick={() => void load()} disabled={loading}>
      {loading ? "重试中…" : "重试加载"}
    </button>
  </section>
{:else}
  <form onsubmit={save}>
    <div class="sections">
      <section class="card">
        <h2>LLM</h2>
        <div class="field">
          <label for="llm-base-url">Base URL</label>
          <input
            id="llm-base-url"
            type="url"
            bind:value={llmBaseUrl}
            placeholder="https://api.example.com/v1"
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="llm-model">模型</label>
          <input
            id="llm-model"
            type="text"
            bind:value={llmModel}
            placeholder="例如 gpt-4o-mini"
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="llm-timeout">超时（秒）</label>
          <input
            id="llm-timeout"
            type="number"
            min="0.1"
            step="0.1"
            bind:value={llmTimeout}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="llm-api-key">DeepSeek API Key</label>
          <p class="hint">
            DeepSeek 的 Key，同时用于 LLM 分析、关键词规划和 auto 模式的主搜索。
          </p>
          <p class="secret-state">
            {#if llmKeyMask.decryption_failed}
              <span class="bad">已配置，但解密失败，请替换密钥。</span>
            {:else if llmKeyMask.configured}
              <span class="ok">
                已配置{#if llmKeyMask.last4}（末 4 位：{llmKeyMask.last4}）{/if}
              </span>
            {:else}
              <span class="muted">未配置</span>
            {/if}
          </p>
          <input
            id="llm-api-key"
            type="password"
            bind:value={llmKeyInput}
            placeholder="填写 DeepSeek API Key；留空保持现有密钥"
            autocomplete="new-password"
            disabled={saving}
          />
        </div>
        <div class="test-row">
          <button
            class="secondary"
            type="button"
            onclick={() => void testLlm()}
            disabled={llmTesting || saving}
          >
            {llmTesting ? "测试中…" : "测试 LLM 连接"}
          </button>
        </div>
        {#if llmTestMessage}
          <p class="test-ok" role="status">{llmTestMessage}</p>
        {/if}
        {#if llmTestError}
          <p class="test-error" role="alert">{llmTestError}</p>
        {/if}
      </section>

      <section class="card">
        <h2>Search</h2>
        <div class="field">
          <label for="search-provider">Provider</label>
          <select id="search-provider" bind:value={searchProvider} disabled={saving}>
            <option value="fake">fake（本地模拟）</option>
            <option value="auto">auto（DeepSeek → Brave）</option>
            <option value="deepseek">deepseek（仅主用）</option>
            <option value="brave">brave（仅备选）</option>
          </select>
          <p class="hint">
            deepseek 和 auto 的主搜索都使用上面的 DeepSeek Key；这里只填 Brave Key。
            auto 模式下 DeepSeek 无结果或请求失败时，会自动用 Brave 再搜一次。
          </p>
        </div>
        <div class="field">
          <label for="search-api-key">Brave Search API Key</label>
          <p class="hint">
            auto 模式下这里是 Brave 的 Key（备选搜索）；DeepSeek 主搜索直接用上面
            LLM 的 API Key，不需要在这里重复填。选 deepseek 时这里填 DeepSeek Key，
            选 brave 时填 Brave Key。
          </p>
          <p class="secret-state">
            {#if searchKeyMask.decryption_failed}
              <span class="bad">已配置，但解密失败，请替换密钥。</span>
            {:else if searchKeyMask.configured}
              <span class="ok">
                已配置{#if searchKeyMask.last4}（末 4 位：{searchKeyMask.last4}）{/if}
              </span>
            {:else}
              <span class="muted">未配置</span>
            {/if}
          </p>
          <input
            id="search-api-key"
            type="password"
            bind:value={searchKeyInput}
            placeholder="填写 Brave Search API Key；留空保持现有密钥"
            autocomplete="new-password"
            disabled={saving}
          />
        </div>
        <div class="test-row">
          <button
            class="secondary"
            type="button"
            onclick={() => void testSearch()}
            disabled={searchTesting || saving}
          >
            {searchTesting ? "测试中…" : "测试 Search 连接"}
          </button>
        </div>
        {#if searchTestMessage}
          <p class="test-ok" role="status">{searchTestMessage}</p>
        {/if}
        {#if searchTestError}
          <p class="test-error" role="alert">{searchTestError}</p>
        {/if}
      </section>

      <section class="card">
        <h2>抓取与发布门控</h2>
        <div class="field">
          <label for="discovery-threshold">发现阈值</label>
          <input
            id="discovery-threshold"
            type="number"
            min="0"
            max="1"
            step="0.01"
            bind:value={discoveryThreshold}
            disabled={saving}
          />
          <p class="hint">0–1 之间，越高越严格。</p>
        </div>
        <div class="field">
          <label for="consecutive-hits">连续命中次数</label>
          <input
            id="consecutive-hits"
            type="number"
            min="1"
            step="1"
            bind:value={consecutiveHits}
            disabled={saving}
          />
        </div>
        <div class="field checkbox">
          <label>
            <input
              type="checkbox"
              bind:checked={computeDownloadHash}
              disabled={saving}
            />
            计算下载文件哈希
          </label>
        </div>
        <div class="field">
          <label for="hash-max-bytes">下载哈希最大字节数</label>
          <input
            id="hash-max-bytes"
            type="number"
            min="0"
            step="1"
            bind:value={downloadHashMaxBytes}
            disabled={saving}
          />
        </div>
        <div class="field checkbox">
          <label>
            <input
              type="checkbox"
              bind:checked={trustDownloadHash}
              disabled={saving}
            />
            信任已有的下载哈希
          </label>
        </div>
      </section>

      <section class="card">
        <h2>限流与任务</h2>
        <div class="field">
          <label for="max-jobs">每分钟最大任务数</label>
          <input
            id="max-jobs"
            type="number"
            min="1"
            step="1"
            bind:value={maxJobsPerMinute}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="domain-rate">同域请求最小间隔（秒）</label>
          <input
            id="domain-rate"
            type="number"
            min="0"
            step="0.1"
            bind:value={domainRateLimit}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="site-rate">用户提交限流（次/窗口）</label>
          <input
            id="site-rate"
            type="number"
            min="0"
            step="1"
            bind:value={siteRequestRateLimit}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="site-pending">最大待处理提交数</label>
          <input
            id="site-pending"
            type="number"
            min="0"
            step="1"
            bind:value={siteRequestMaxPending}
            disabled={saving}
          />
        </div>
      </section>

      <section class="card">
        <h2>关键词研究</h2>
        <div class="field checkbox">
          <label>
            <input
              type="checkbox"
              bind:checked={keywordResearchEnabled}
              disabled={saving}
            />
            启用夜间关键字研究
          </label>
        </div>
        <p class="hint">
          每天在指定小时（服务器时区）分析用户搜索词；结果进入「关键词研究」待审。
        </p>
        <div class="field">
          <label for="keyword-hour">运行小时（0–23）</label>
          <input
            id="keyword-hour"
            type="number"
            min="0"
            max="23"
            step="1"
            bind:value={keywordResearchHour}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="keyword-max">每晚最大关键字数</label>
          <input
            id="keyword-max"
            type="number"
            min="1"
            max="200"
            step="1"
            bind:value={keywordResearchMaxKeywords}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="keyword-queries">每个关键字搜索词数</label>
          <input
            id="keyword-queries"
            type="number"
            min="1"
            max="5"
            step="1"
            bind:value={keywordResearchQueries}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="keyword-cooldown">同一关键字冷却天数</label>
          <input
            id="keyword-cooldown"
            type="number"
            min="1"
            max="365"
            step="1"
            bind:value={keywordResearchCooldownDays}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="keyword-retention">关键字保留天数</label>
          <input
            id="keyword-retention"
            type="number"
            min="1"
            max="3650"
            step="1"
            bind:value={keywordRetentionDays}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="keyword-report-rate">上报每小时限流</label>
          <input
            id="keyword-report-rate"
            type="number"
            min="1"
            max="1000"
            step="1"
            bind:value={keywordReportRateLimit}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="keyword-report-daily">上报每日限流（0 为关闭）</label>
          <input
            id="keyword-report-daily"
            type="number"
            min="0"
            max="10000"
            step="1"
            bind:value={keywordReportDailyLimit}
            disabled={saving}
          />
        </div>
      </section>

      <section class="card">
        <h2>保留期与隔离区</h2>
        <div class="field">
          <label for="evidence-retention">证据保留天数</label>
          <input
            id="evidence-retention"
            type="number"
            min="1"
            step="1"
            bind:value={evidenceRetentionDays}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="quarantine-bytes">隔离区最大字节数</label>
          <input
            id="quarantine-bytes"
            type="number"
            min="0"
            step="1"
            bind:value={quarantineMaxBytes}
            disabled={saving}
          />
        </div>
        <div class="field">
          <label for="quarantine-timeout">隔离区超时（秒）</label>
          <input
            id="quarantine-timeout"
            type="number"
            min="0.1"
            step="0.1"
            bind:value={quarantineTimeout}
            disabled={saving}
          />
        </div>
        <p class="hint">
          证据清理可在 <a href={`${base}/maintenance`}>维护</a> 页面执行。
        </p>
      </section>
    </div>

    <div class="save-bar">
      <button class="primary" type="submit" disabled={saving || !loaded}>
        {saving ? "保存中…" : "保存设置"}
      </button>
      <span class="muted">密钥字段留空或保持 <code>__unchanged__</code> 不会修改现有密钥。</span>
    </div>
  </form>
{/if}

<style>
  .header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 24px;
  }

  h1 {
    font-size: 24px;
    letter-spacing: -0.02em;
  }

  .subtitle {
    margin: 4px 0 0;
    color: var(--muted);
  }

  .head-actions {
    display: flex;
    align-items: center;
    gap: 12px;
  }

  .version {
    padding: 4px 10px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface);
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
  }

  .refresh {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 8px 15px;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--surface);
    color: var(--text-soft);
    font-size: 13px;
    font-weight: 600;
    box-shadow: var(--shadow-xs);
  }

  .refresh:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent);
  }

  .refresh:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .sections {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr));
    gap: 16px;
    align-items: start;
  }

  .card {
    padding: 20px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .load-error {
    max-width: 560px;
  }

  .load-error .muted {
    margin: 0 0 14px;
  }

  h2 {
    margin-bottom: 14px;
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.02em;
  }

  .field {
    margin-bottom: 14px;
  }

  .field:last-child {
    margin-bottom: 0;
  }

  label {
    display: block;
    margin-bottom: 6px;
    color: var(--muted);
    font-size: 13px;
  }

  .field.checkbox label {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 0;
    color: var(--text);
  }

  input[type="text"],
  input[type="url"],
  input[type="password"],
  input[type="number"],
  select {
    width: 100%;
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #fff;
    color: var(--text);
    outline: none;
  }

  input[type="checkbox"] {
    width: 15px;
    height: 15px;
    accent-color: var(--accent);
  }

  input:focus,
  select:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  .secret-state {
    margin: 0 0 6px;
    font-size: 12px;
  }

  .secret-state .ok {
    color: var(--success);
    font-weight: 600;
  }

  .secret-state .bad {
    color: var(--danger);
    font-weight: 600;
  }

  .hint {
    margin: 6px 0 0;
    color: var(--muted);
    font-size: 12px;
  }

  .test-row {
    display: flex;
    gap: 10px;
    margin-top: 4px;
  }

  button {
    padding: 9px 18px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--text);
    font-weight: 600;
  }

  button:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent);
  }

  button.secondary {
    font-size: 13px;
  }

  button.primary {
    border-color: var(--accent);
    background: var(--accent);
    color: #fff;
  }

  button.primary:hover:not(:disabled) {
    background: #1d4ed8;
    color: #fff;
  }

  button:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .test-ok,
  .test-error {
    margin: 10px 0 0;
    padding: 8px 12px;
    border-radius: 8px;
    font-size: 13px;
  }

  .test-ok {
    border: 1px solid #b7e1c8;
    background: #eaf7ef;
    color: var(--success);
  }

  .test-error {
    border: 1px solid #f0c4c0;
    background: #fdf1f0;
    color: var(--danger);
  }

  .save-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 16px;
    margin-top: 18px;
    padding: 16px 20px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
  }

  code {
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 12px;
  }

  .muted {
    margin: 0;
    color: var(--muted);
    font-size: 13px;
  }

  .error,
  .notice {
    margin: 0 0 16px;
    padding: 10px 14px;
    border-radius: 8px;
  }

  .error {
    border: 1px solid #f0c4c0;
    background: #fdf1f0;
    color: var(--danger);
  }

  .notice {
    border: 1px solid #b7e1c8;
    background: #eaf7ef;
    color: var(--success);
  }

  @media (max-width: 900px) {
    .header {
      flex-direction: column;
      gap: 12px;
    }

    .head-actions {
      width: 100%;
      justify-content: space-between;
    }

    .sections {
      grid-template-columns: 1fr;
    }

    .card {
      padding: 16px;
    }

    .save-bar {
      flex-direction: column;
      align-items: stretch;
      gap: 10px;
    }

    .save-bar button {
      width: 100%;
    }

    .test-row button {
      width: 100%;
    }
  }
</style>
