<script lang="ts">
  import { onMount } from "svelte";
  import { invoke } from "@tauri-apps/api/core";
  import { listen } from "@tauri-apps/api/event";
  import type { Settings, UpdateReport } from "$lib/types";

  let report: UpdateReport | null = null;
  let busy = false;
  let error = "";
  let warning = "";
  let progress: Record<string, { received: number; total: number | null }> = {};
  let installing: Record<string, boolean> = {};
  let settingsOpen = false;
  let settings: Settings | null = null;
  let appInfo: { name: string; version: string } | null = null;
  let catalogStatus: { generated_at: string | null; key_id?: string } | null = null;

  function errorText(e: unknown) {
    if (e && typeof e === "object" && "message" in e) {
      return String((e as { message: unknown }).message);
    }
    return String(e);
  }

  async function loadSettings() {
    try {
      settings = await invoke<Settings>("get_settings");
    } catch (e) {
      error = errorText(e);
    }
  }

  async function loadCatalogStatus() {
    try {
      catalogStatus = await invoke("get_catalog_status");
    } catch (e) {
      error = errorText(e);
    }
  }

  onMount(async () => {
    await loadSettings();
    try {
      appInfo = await invoke<{ name: string; version: string }>("app_info");
    } catch (e) {
      error = errorText(e);
    }
    await listen<{ key: string; received: number; total: number | null }>(
      "download://progress",
      (event) => {
        progress = { ...progress, [event.payload.key]: event.payload };
      },
    );
    await listen<{ key: string; state: string }>("download://state", (event) => {
      const { key, state } = event.payload;
      if (state === "downloaded" || state === "failed") {
        const next = { ...progress };
        delete next[key];
        progress = next;
      }
    });
    await listen<string>("log://warning", (event) => {
      warning = event.payload;
    });
    await listen<{
      key: string;
      ok: boolean;
      code: string | null;
      message: string | null;
      rescan: boolean;
    }>("install://result", (event) => {
      const { key, ok, message, rescan } = event.payload;
      const next = { ...installing };
      delete next[key];
      installing = next;
      if (!ok) {
        error = message ?? "安装失败";
        return;
      }
      if (rescan) {
        void refresh(false);
      }
    });
    await loadCatalogStatus();
    if (settings?.auto_check_on_start) {
      await refresh(false);
    }
  });

  async function refresh(force = true) {
    busy = true;
    error = "";
    try {
      report = await invoke<UpdateReport>("check_updates", { forceCatalogRefresh: force });
      await loadCatalogStatus();
      if (settings) {
        settings.last_check_at = new Date().toISOString();
        invoke("save_settings", { settings }).catch((e) => (warning = errorText(e)));
      }
    } catch (e) {
      error = errorText(e);
    } finally {
      busy = false;
    }
  }

  async function download(key: string) {
    try {
      await invoke("download_update", { key });
      return true;
    } catch (e) {
      error = errorText(e);
      return false;
    }
  }

  async function install(key: string) {
    installing = { ...installing, [key]: true };
    try {
      await invoke("install_update", { key });
      return true;
    } catch (e) {
      error = errorText(e);
      const next = { ...installing };
      delete next[key];
      installing = next;
      return false;
    }
  }

  async function downloadAndInstall(key: string) {
    if (await download(key)) {
      await install(key);
    }
  }

  function cancelDownload(key: string) {
    invoke("cancel_download", { key }).catch((e) => (error = errorText(e)));
  }

  function openSite(url: string) {
    invoke("open_url", { url }).catch((e) => (error = errorText(e)));
  }

  function openLogDir() {
    invoke("open_log_dir").catch((e) => (error = errorText(e)));
  }

  function searchSite(name: string) {
    openSite(`https://www.bing.com/search?q=${encodeURIComponent(`${name} 官网`)}`);
  }

  async function skipVersion(key: string, version: string | null) {
    if (!version) return;
    try {
      await invoke("skip_version", { key, version });
      await loadSettings();
      await refresh(false);
    } catch (e) {
      error = errorText(e);
    }
  }

  async function unskipVersion(key: string) {
    try {
      await invoke("unskip_version", { key });
      await loadSettings();
      await refresh(false);
    } catch (e) {
      error = errorText(e);
    }
  }

  function sizeText(bytes: number | null) {
    if (!bytes) return "";
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  }

  function confText(confidence: string) {
    return confidence === "low" ? "（可能不是同一应用）" : "";
  }

  async function save() {
    try {
      await invoke("save_settings", { settings });
      settingsOpen = false;
      await refresh(true);
    } catch (e) {
      error = errorText(e);
    }
  }
</script>

<main>
  <header>
    <h1>应用更新检查</h1>
    <div class="actions">
      <span class="muted">上次检查：{settings?.last_check_at ?? "—"}</span>
      <button onclick={() => refresh(true)} disabled={busy}>{busy ? "检查中…" : "检查更新"}</button>
      <button onclick={() => (settingsOpen = !settingsOpen)}>设置</button>
    </div>
  </header>

  {#if report?.catalog_error}
    <p class="banner">
      {#if report.catalog_generated_at}
        目录更新失败，正在使用缓存（{report.catalog_generated_at}）：{report.catalog_error}
      {:else}
        目录不可用，当前仅显示已安装应用：{report.catalog_error}
      {/if}
    </p>
  {/if}
  {#if warning}<p class="banner">警告：{warning}</p>{/if}
  {#if error}<p class="error">{error}</p>{/if}

  {#if settingsOpen && settings}
    <section class="settings">
      <label>目录地址 <input bind:value={settings.catalog_url} /></label>
      <label><input type="checkbox" bind:checked={settings.auto_check_on_start} /> 启动时自动检查</label>
      <label><input type="checkbox" bind:checked={settings.require_signature} /> 强制校验安装包数字签名</label>
      <label>下载并发 <input type="number" min="1" max="4" bind:value={settings.download_concurrency} /></label>
      <label><input type="checkbox" bind:checked={settings.opt_in_report} /> 匿名上报未识别应用（默认关闭）</label>
      <div class="about">
        <span class="muted">日志目录：%LOCALAPPDATA%\winapp-updater\logs</span>
        <button onclick={openLogDir}>打开日志目录</button>
      </div>
      <div class="muted">
        应用：{appInfo ? `${appInfo.name} ${appInfo.version}` : "未知"}
        · 目录生成时间：{catalogStatus?.generated_at ?? "未知"}
        {#if catalogStatus?.key_id}· 密钥 ID：{catalogStatus.key_id}{/if}
      </div>
      {#if Object.keys(settings.skip_versions).length}
        <div>
          <div class="muted">已跳过版本</div>
          {#each Object.entries(settings.skip_versions) as [key, versions] (key)}
            <div class="skip-row">
              <span>{key}：{versions.join("、")}</span>
              <button onclick={() => unskipVersion(key)}>取消跳过</button>
            </div>
          {/each}
        </div>
      {/if}
      <button onclick={save}>保存</button>
    </section>
  {/if}

  {#if report}
    <section>
      <h2>可更新（{report.updatable.length}）</h2>
      {#each report.updatable as item (item.key)}
        <div class="row">
          <div class="app-main">
            <div class="name-line">
              <strong>{item.display_name}</strong>
              {confText(item.confidence)}
              {#if item.download_url}<span class="tag ok">可直下</span>{/if}
            </div>
            <div class="versions">
              <span>当前版本 <b>{item.local_version ?? "未知"}</b></span>
              <span class="arrow">→</span>
              <span>最新版本 <b>{item.latest_version ?? "需到官网查看"}</b></span>
              {#if item.arch}<span class="tag">{item.arch}</span>{/if}
              {#if item.size}<span class="tag">{sizeText(item.size)}</span>{/if}
            </div>
          </div>
          <div class="row-actions">
            {#if item.download_url}
              {#if progress[item.key]}
                <button onclick={() => cancelDownload(item.key)}>取消</button>
              {:else}
                <button onclick={() => download(item.key)} disabled={installing[item.key]}>下载</button>
              {/if}
              <button
                onclick={() => downloadAndInstall(item.key)}
                disabled={progress[item.key] != null || installing[item.key]}
              >
                {installing[item.key] ? "安装中…" : "下载并安装"}
              </button>
            {:else}
              <button onclick={() => openSite(item.download_page || item.official_site)}>
                {item.latest_version ? "打开下载页" : "打开官网"}
              </button>
            {/if}
            {#if item.latest_version}
              <button onclick={() => skipVersion(item.key, item.latest_version)}>跳过</button>
            {/if}
          </div>
          {#if progress[item.key]}
            <progress value={progress[item.key].received} max={progress[item.key].total ?? undefined}></progress>
          {/if}
        </div>
      {/each}

      <h2>已是最新（{report.up_to_date.length}）</h2>
      {#each report.up_to_date as item (item.key)}
        <div class="row muted">
          <span>{item.display_name}</span>
          <span>当前版本 {item.local_version ?? "未知"} · 最新版本 {item.latest_version ?? item.local_version ?? "未知"}</span>
        </div>
      {/each}

      <h2>未识别（{report.unidentified.length}）</h2>
      {#each report.unidentified as item}
        <div class="row">
          <span>
            {item.local.name}
            <span class="muted">
              {item.local.version ?? "?"}{#if item.local.publisher} · {item.local.publisher}{/if} · {item.reason}
            </span>
          </span>
          <button onclick={() => searchSite(item.local.name)}>搜索官网</button>
        </div>
      {/each}

      <h2>已跳过（{report.skipped.length}）</h2>
      {#each report.skipped as item (item.key)}
        <div class="row muted">
          <span>{item.display_name} · 当前版本 {item.local_version ?? "未知"} · 已跳过 {item.latest_version ?? "未知"}</span>
          <button onclick={() => unskipVersion(item.key)}>取消跳过</button>
        </div>
      {/each}
    </section>
  {/if}
</main>

<style>
  main { padding: 20px; font-family: "Microsoft YaHei", sans-serif; color: #1f2328; }
  header { display: flex; justify-content: space-between; align-items: center; }
  h1 { font-size: 20px; margin: 0 0 12px; }
  h2 { font-size: 15px; margin: 20px 0 8px; }
  .row { display: flex; justify-content: space-between; gap: 12px; padding: 8px 0; border-bottom: 1px solid #eaecef; flex-wrap: wrap; }
  .app-main { min-width: 0; }
  .name-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .versions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 4px; color: #57606a; font-size: 13px; }
  .versions b { color: #1f2328; font-weight: 600; }
  .arrow { color: #8c959f; }
  .row-actions { display: flex; gap: 6px; align-items: center; }
  .tag { font-size: 11px; padding: 1px 6px; border-radius: 999px; background: #eef1f4; color: #57606a; }
  .tag.ok { background: #dafbe1; color: #1a7f37; }
  .muted { color: #6a737d; font-size: 12px; }
  .banner { background: #fff8e1; padding: 8px 12px; border-radius: 6px; }
  .error { background: #ffebe9; padding: 8px 12px; border-radius: 6px; }
  .settings { background: #f6f8fa; padding: 12px; border-radius: 8px; display: grid; gap: 8px; }
  .about, .skip-row { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  button { padding: 4px 10px; }
</style>
