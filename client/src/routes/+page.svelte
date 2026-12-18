<script lang="ts">
  import { onDestroy, onMount } from "svelte";
  import { get } from "svelte/store";
  import { invoke } from "@tauri-apps/api/core";
  import { listen, type UnlistenFn } from "@tauri-apps/api/event";
  import { getCurrentWindow } from "@tauri-apps/api/window";
  import { pinyin } from "pinyin-pro";
  import AppIcon from "$lib/components/AppIcon.svelte";
  import {
    availableLocales,
    detectLocale,
    i18n,
    locale,
    registerPacks,
    setLocale,
    t,
    type LocalePack,
  } from "$lib/i18n";
  import type {
    CatalogEntry,
    Settings,
    UnidentifiedItem,
    UpdateReport,
    UpdatableItem,
  } from "$lib/types";

  type Progress = { received: number; total: number | null };
  type SpeedSample = { time: number; received: number };
  type View = "main" | "browse" | "settings" | "about";
  type AppFilter = {
    path_prefixes: string[];
    exe_names: string[];
    name_patterns: string[];
  };

  const emptyFilter: AppFilter = {
    path_prefixes: [],
    exe_names: [],
    name_patterns: [],
  };

  let report: UpdateReport | null = null;
  let busy = false;
  let error = "";
  let warning = "";
  let progress: Record<string, Progress> = {};
  let downloadStates: Record<string, string> = {};
  let speeds: Record<string, number> = {};
  let speedSamples: Record<string, SpeedSample> = {};
  let installing: Record<string, boolean> = {};
  let downloadedKeys: Record<string, boolean> = {};
  type UninstallTarget = {
    localId: string;
    name: string;
    publisher: string | null;
    path: string | null;
    portable: boolean;
  };
  let uninstallTarget: UninstallTarget | null = null;
  let uninstalling: Record<string, boolean> = {};
  let unlisteners: UnlistenFn[] = [];
  let refreshSeq = 0;

  onDestroy(() => {
    for (const unlisten of unlisteners) unlisten();
    unlisteners = [];
    localeUnsub?.();
    localeUnsub = null;
  });
  let view: View = "main";
  let notice = "";
  let submitTarget: UnidentifiedItem | null = null;
  let submitUrl = "";
  let submitting = false;
  let settings: Settings | null = null;
  let draftSettings: Settings | null = null;
  let localeOptions: { code: string; name: string }[] = [];
  let localeUnsub: (() => void) | null = null;
  let appFilter: AppFilter = emptyFilter;
  let actionMenuFor = "";
  let appInfo: { name: string; version: string } | null = null;
  let catalogStatus: {
    generated_at: string | null;
    apps?: number;
    key_id?: string;
  } | null = null;

  let browseEntries: CatalogEntry[] = [];
  let browseResults: CatalogEntry[] = [];
  let browseQuery = "";
  let browseLoading = false;
  let browseError = "";
  let browseSearched = false;

  const itemCollator = new Intl.Collator("en", {
    numeric: true,
    sensitivity: "base",
  });

  function sortName(name: string) {
    return pinyin(name, { toneType: "none", nonZh: "consecutive" });
  }

  function comparePath(a: string | null | undefined, b: string | null | undefined) {
    return itemCollator.compare(a ?? "", b ?? "");
  }

  function sortUpdatable(items: UpdatableItem[]) {
    return [...items].sort(
      (a, b) =>
        itemCollator.compare(sortName(a.display_name), sortName(b.display_name)) ||
        comparePath(a.install_path, b.install_path),
    );
  }

  function sortUnidentified(items: UnidentifiedItem[]) {
    return [...items].sort(
      (a, b) =>
        itemCollator.compare(sortName(a.local.name), sortName(b.local.name)) ||
        comparePath(a.local.install_path, b.local.install_path),
    );
  }

  function sortReport(next: UpdateReport): UpdateReport {
    return {
      ...next,
      updatable: sortUpdatable(next.updatable),
      up_to_date: sortUpdatable(next.up_to_date),
      skipped: sortUpdatable(next.skipped),
      unidentified: sortUnidentified(next.unidentified),
    };
  }

  function errorText(e: unknown) {
    if (e && typeof e === "object" && "message" in e) {
      return String((e as { message: unknown }).message);
    }
    return String(e);
  }

  async function loadSettings() {
    try {
      settings = await invoke<Settings>("get_settings");
      await loadLanguagePacks();
      setLocale(settings.locale || detectLocale());
    } catch (e) {
      error = errorText(e);
    }
  }

  async function loadLanguagePacks() {
    try {
      const packs = await invoke<LocalePack[]>("load_language_packs");
      registerPacks(packs);
    } catch {
      registerPacks([]);
    }
    localeOptions = availableLocales();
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
    localeUnsub = locale.subscribe(() => {
      void getCurrentWindow().setTitle(t("应用更新检查"));
    });
    try {
      appInfo = await invoke<{ name: string; version: string }>("app_info");
    } catch (e) {
      error = errorText(e);
    }

    unlisteners.push(await listen<{ key: string; received: number; total: number | null }>(
      "download://progress",
      (event) => {
        const { key, received, total } = event.payload;
        progress = { ...progress, [key]: { received, total } };
        downloadStates = { ...downloadStates, [key]: "downloading" };

        const now = performance.now();
        const previous = speedSamples[key];
        if (!previous) {
          speedSamples = { ...speedSamples, [key]: { time: now, received } };
        } else if (now - previous.time >= 400) {
          const bps = ((received - previous.received) * 1000) / (now - previous.time);
          speeds = { ...speeds, [key]: Math.max(0, bps) };
          speedSamples = { ...speedSamples, [key]: { time: now, received } };
        }
      },
    ));

    unlisteners.push(await listen<{ key: string; state: string }>("download://state", (event) => {
      const { key, state } = event.payload;
      if (state === "downloaded") {
        downloadedKeys = { ...downloadedKeys, [key]: true };
      }
      if (state === "downloaded" || state === "failed") {
        const nextProgress = { ...progress };
        delete nextProgress[key];
        progress = nextProgress;
        const nextSpeeds = { ...speeds };
        delete nextSpeeds[key];
        speeds = nextSpeeds;
        const nextSamples = { ...speedSamples };
        delete nextSamples[key];
        speedSamples = nextSamples;
        const nextStates = { ...downloadStates };
        delete nextStates[key];
        downloadStates = nextStates;
      } else {
        downloadStates = { ...downloadStates, [key]: state };
      }
    }));

    unlisteners.push(await listen<{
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
    }));

    unlisteners.push(await listen<{
      local_id: string;
      ok: boolean;
      code: string | null;
      message: string | null;
      rescan: boolean;
    }>("uninstall://result", (event) => {
      const { local_id, ok, message, rescan } = event.payload;
      const next = { ...uninstalling };
      delete next[local_id];
      uninstalling = next;
      if (!ok) {
        error = message ?? "卸载失败";
        return;
      }
      if (rescan) {
        void refresh(false);
      }
    }));

    unlisteners.push(await listen<string>("log://warning", (event) => {
      warning = event.payload;
    }));

    await loadCatalogStatus();
    try {
      appFilter = await invoke<AppFilter>("load_app_filter");
    } catch {
      appFilter = emptyFilter;
    }
    if (settings?.auto_check_on_start) {
      await refresh(false);
    }
  });

  function globMatch(pattern: string, value: string): boolean {
    const escaped = pattern
      .replace(/[.+^${}()|[\]\\]/g, "\\$&")
      .replace(/\*/g, ".*")
      .replace(/\?/g, ".");
    try {
      return new RegExp(`^${escaped}$`, "i").test(value);
    } catch {
      return false;
    }
  }

  function isBuiltinApp(name: string | null, path: string | null): boolean {
    const normalizedPath = (path ?? "").replace(/\//g, "\\").toLowerCase();
    if (
      normalizedPath &&
      appFilter.path_prefixes.some((prefix) =>
        normalizedPath.startsWith(prefix.replace(/\//g, "\\").toLowerCase()),
      )
    ) {
      return true;
    }
    const exe = normalizedPath.split("\\").pop() ?? "";
    if (exe && appFilter.exe_names.some((item) => item.toLowerCase() === exe)) {
      return true;
    }
    if (name && appFilter.name_patterns.some((pattern) => globMatch(pattern, name))) {
      return true;
    }
    return false;
  }

  function filterReport(input: UpdateReport): UpdateReport {
    let dropped = 0;
    const keep = (
      items: any[],
      name: (item: any) => string | null,
      path: (item: any) => string | null,
    ): any[] =>
      items.filter((item) => {
        const filtered = isBuiltinApp(name(item), path(item));
        if (filtered) dropped += 1;
        return !filtered;
      });
    const next: UpdateReport = {
      ...input,
      updatable: keep(input.updatable, (i) => i.display_name || i.local_name, (i) => i.install_path),
      up_to_date: keep(input.up_to_date, (i) => i.display_name || i.local_name, (i) => i.install_path),
      skipped: keep(input.skipped, (i) => i.display_name || i.local_name, (i) => i.install_path),
      unidentified: keep(input.unidentified, (i) => i.local.name, (i) => i.local.exe_path),
    };
    next.filtered = input.filtered + dropped;
    return next;
  }

  async function refresh(force = true) {
    const seq = ++refreshSeq;
    busy = true;
    error = "";
    try {
      const next = sortReport(
        await invoke<UpdateReport>("check_updates", {
          forceCatalogRefresh: force,
        }),
      );
      if (seq !== refreshSeq) return;
      report = filterReport(next);
      await loadCatalogStatus();
      if (settings) {
        settings.last_check_at = new Date().toISOString();
        invoke("save_settings", { settings }).catch((e) => (warning = errorText(e)));
      }
    } catch (e) {
      if (seq === refreshSeq) error = errorText(e);
    } finally {
      if (seq === refreshSeq) busy = false;
    }
  }

  async function download(key: string) {
    downloadStates = { ...downloadStates, [key]: "downloading" };
    try {
      await invoke("download_update", { key });
      return true;
    } catch (e) {
      error = errorText(e);
      const next = { ...downloadStates };
      delete next[key];
      downloadStates = next;
      return false;
    }
  }

  async function install(key: string, portable: boolean) {
    installing = { ...installing, [key]: true };
    try {
      await invoke("install_update", { key, portable });
      return true;
    } catch (e) {
      error = errorText(e);
      const next = { ...installing };
      delete next[key];
      installing = next;
      return false;
    }
  }

  async function downloadAndInstall(item: UpdatableItem) {
    if (item.portable) {
      await download(item.key);
      return;
    }
    if (await download(item.key)) {
      await install(item.key, false);
    }
  }

  function openDownloadDir(key: string) {
    invoke("open_download_dir", { key }).catch((e) => (error = errorText(e)));
  }

  function canUninstallLocal(local: UnidentifiedItem["local"]) {
    return local.source === "registry"
      ? !!local.uninstall_string
      : !!local.install_path;
  }

  function askUninstall(
    localId: string,
    name: string,
    publisher: string | null,
    path: string | null,
    portable: boolean,
  ) {
    uninstallTarget = { localId, name, publisher, path, portable };
  }

  async function confirmUninstall() {
    if (!uninstallTarget) return;
    const target = uninstallTarget;
    uninstallTarget = null;
    uninstalling = { ...uninstalling, [target.localId]: true };
    try {
      await invoke("uninstall_app", { localId: target.localId });
    } catch (e) {
      error = errorText(e);
      const next = { ...uninstalling };
      delete next[target.localId];
      uninstalling = next;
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

  function openSettings() {
    if (!settings) return;
    draftSettings = structuredClone(settings);
    view = "settings";
  }

  async function openBrowse() {
    view = "browse";
    browseError = "";
    browseSearched = false;
    browseLoading = true;
    try {
      browseEntries = await invoke<CatalogEntry[]>("load_catalog");
      browseResults = browseEntries;
    } catch (e) {
      browseError = errorText(e);
      browseResults = browseEntries;
    } finally {
      browseLoading = false;
    }
  }

  function matchCatalog(entry: CatalogEntry, query: string): boolean {
    const needle = query.toLowerCase();
    const haystack = [
      entry.display_name,
      entry.key,
      ...(entry.aliases || []),
      ...(entry.match?.publisher_names || []),
      ...(entry.match?.product_names || []),
      ...(entry.match?.exe_names || []),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(needle);
  }

  function runBrowseSearch() {
    browseSearched = true;
    const query = browseQuery.trim();
    browseResults = query
      ? browseEntries.filter((entry) => matchCatalog(entry, query))
      : browseEntries;
    if (query && settings?.submit_search_keywords) {
      invoke("record_search_keyword", { query }).catch(() => undefined);
    }
  }

  function backToMain() {
    draftSettings = null;
    setLocale(settings?.locale || detectLocale());
    view = "main";
  }

  async function save() {
    if (!draftSettings) return;
    try {
      await invoke("save_settings", { settings: draftSettings });
      settings = draftSettings;
      setLocale(settings.locale || detectLocale());
      draftSettings = null;
      view = "main";
      await refresh(true);
    } catch (e) {
      error = errorText(e);
    }
  }

  function openSubmit(item: UnidentifiedItem) {
    submitTarget = item;
    submitUrl = "";
    notice = "";
  }

  function exeName(path: string | null) {
    if (!path) return null;
    const parts = path.split(/[\\/]/);
    return parts[parts.length - 1] || null;
  }

  async function submitSiteRequest() {
    if (!submitTarget) return;
    if (!submitUrl.trim()) {
      error = "请填写官网地址";
      return;
    }
    submitting = true;
    error = "";
    try {
      const local = submitTarget.local;
      const result = await invoke<{ request_id: string; status: string }>(
        "submit_site_request",
        {
          submission: {
            display_name: local.name,
            publisher: local.publisher,
            product_name: local.product_name,
            exe_name: exeName(local.exe_path),
            version: local.version,
            url: submitUrl.trim(),
          },
        },
      );
      submitTarget = null;
      submitUrl = "";
      notice = `已提交（编号 ${result.request_id}）。后台审核通过后会出现在目录中。`;
    } catch (e) {
      error = errorText(e);
    } finally {
      submitting = false;
    }
  }

  function sourceHost(url: string) {
    try {
      return new URL(url).hostname.replace(/^www\./, "");
    } catch {
      return "";
    }
  }

  function downloadLabel(type: string) {
    if (type === "direct") return "可直下";
    if (type === "landing") return "需到官网";
    return "不可用";
  }

  function catalogStatusLabel(status: string) {
    if (status === "active") return "活跃";
    if (status === "landing") return "落地页";
    if (status === "stale") return "已过期";
    if (status === "unresolved") return "未解析";
    return status;
  }

  function confidenceLabel(value: string) {
    if (value === "low") return "可能不匹配";
    if (value === "medium") return "较可能匹配";
    return "";
  }

  function formatBytes(bytes: number) {
    if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let value = bytes;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) {
      value /= 1024;
      unit += 1;
    }
    return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
  }

  function formatSpeed(bytesPerSecond: number | undefined) {
    if (!bytesPerSecond || bytesPerSecond <= 0) return "";
    return `${formatBytes(bytesPerSecond)}/s`;
  }

  function progressPercent(value: Progress | undefined) {
    if (!value || !value.total || value.total <= 0) return null;
    return Math.min(100, Math.round((value.received / value.total) * 100));
  }

  function formatDate(value: string | null | undefined) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString(get(locale), {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function formatMs(ms: number) {
    if (!ms) return "—";
    return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
  }

  function appName(key: string) {
    if (!report) return key;
    const items = [...report.updatable, ...report.up_to_date, ...report.skipped];
    return items.find((item) => item.key === key)?.display_name ?? key;
  }

  function dismissReportError() {
    report = report ? { ...report, catalog_error: null } : null;
  }

  function focusTrap(node: HTMLElement) {
    const previous = document.activeElement as HTMLElement | null;
    const selector =
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
    const focusables = () =>
      Array.from(node.querySelectorAll<HTMLElement>(selector)).filter(
        (element) => element.getAttribute("aria-hidden") !== "true",
      );
    const preferred = node.querySelector<HTMLElement>("[data-autofocus]");
    (preferred ?? focusables()[0])?.focus();

    function onKeydown(event: KeyboardEvent) {
      if (event.key !== "Tab") return;
      const items = focusables();
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    node.addEventListener("keydown", onKeydown);
    return {
      destroy() {
        node.removeEventListener("keydown", onKeydown);
        previous?.focus();
      },
    };
  }
</script>

<svelte:window
  onclick={(event) => {
    if (!(event.target as Element | null)?.closest(".action-menu")) {
      actionMenuFor = "";
    }
  }}
  onkeydown={(event) => {
    if (event.key !== "Escape") return;
    if (actionMenuFor) {
      actionMenuFor = "";
      return;
    }
    if (uninstallTarget) {
      uninstallTarget = null;
    } else if (submitTarget) {
      submitTarget = null;
    } else if (view !== "main") {
      backToMain();
    }
  }}
/>

<main aria-busy={busy} use:i18n>
  <header class="topbar">
    <div class="brand">
      <div class="brand-mark" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
          <path d="M12 3l7 3.5v5.2c0 4.3-3 7.7-7 9.3-4-1.6-7-5-7-9.3V6.5L12 3z" fill="currentColor" />
          <path d="m8.2 11.4 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
          <path d="m8.2 15.2 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </div>
      <div>
        <span class="brand-eyebrow">WINAPP UPDATER</span>
        <h1>应用更新检查</h1>
        <p class="brand-sub">
          <span class="sub-chip">目录 {formatDate(catalogStatus?.generated_at)}</span>
          <span class="sub-chip">上次检查 {formatDate(settings?.last_check_at)}</span>
        </p>
      </div>
    </div>
    <div class="top-actions">
      {#if view === "main"}
        <button class="btn btn-primary" onclick={() => refresh(true)} disabled={busy}>
          {#if busy}<span class="spinner" aria-hidden="true"></span>{/if}
          {busy ? "检查中…" : "检查更新"}
        </button>
        <button class="btn btn-ghost" onclick={() => void openBrowse()}>浏览</button>
        <button class="btn btn-ghost" type="button" onclick={openSettings}>设置</button>
        <button class="btn btn-ghost" type="button" onclick={() => (view = "about")}>关于</button>
      {:else}
        <button class="btn btn-ghost" onclick={backToMain}>← 返回</button>
      {/if}
    </div>
  </header>

  {#if busy && view === "main"}<div class="checking-line" aria-hidden="true"></div>{/if}

  <div class="banner-stack" aria-live="polite">
    {#if report?.catalog_error}
      <div class="banner banner-warn" role="status">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          <path d="M12 4l9 16H3L12 4z" />
          <path d="M12 9v5M12 17h.01" />
        </svg>
        <span>
          {#if report.catalog_generated_at}
            目录更新失败，正在使用缓存（{formatDate(report.catalog_generated_at)}）：
          {:else}
            目录不可用，当前仅显示已安装应用：
          {/if}
          {report.catalog_error}
        </span>
        <button class="banner-close" aria-label="关闭提示" onclick={dismissReportError}>×</button>
      </div>
    {/if}
    {#if warning}
      <div class="banner banner-warn" role="status">
        <span>{warning}</span>
        <button class="banner-close" aria-label="关闭警告" onclick={() => (warning = "")}>×</button>
      </div>
    {/if}
    {#if error}
      <div class="banner banner-error" role="alert">
        <span>{error}</span>
        <button class="banner-close" aria-label="关闭错误" onclick={() => (error = "")}>×</button>
      </div>
    {/if}
    {#if notice}
      <div class="banner banner-success" role="status">
        <span>{notice}</span>
        <button class="banner-close" aria-label="关闭提示" onclick={() => (notice = "")}>×</button>
      </div>
    {/if}
  </div>

  {#if view === "main"}
  {#if !report && busy}
    <section class="loading-card">
      <span class="spinner large" aria-hidden="true"></span>
      <h2>正在扫描本机应用</h2>
      <p>读取注册表和桌面快捷方式，并与官方应用目录比对版本。</p>
      <div class="loading-steps" aria-hidden="true">
        <span class="step done">扫描已安装应用</span>
        <span class="step active">拉取官方目录</span>
        <span class="step">比对版本与签名</span>
      </div>
    </section>
  {:else if !report}
    <section class="welcome-card">
      <div class="hero-copy">
        <span class="hero-badge">
          <span class="hero-dot" aria-hidden="true"></span>
          官方目录 · 只读校验
        </span>
        <h2>扫描本机应用，<br />检查官方更新</h2>
        <p>
          只从官方来源下载安装包。版本、SHA-256 与目录要求的数字签名校验通过后才会启动安装器。
        </p>
        <div class="hero-actions">
          <button class="btn btn-primary" onclick={() => refresh(true)}>开始检查</button>
          <span class="hero-note">通常需要 3–10 秒</span>
        </div>
        <ul class="trust-list">
          <li>
            <span class="trust-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M5 12.5l4 4L19 7" />
              </svg>
            </span>
            官方域名白名单
          </li>
          <li>
            <span class="trust-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M5 12.5l4 4L19 7" />
              </svg>
            </span>
            SHA-256 完整性
          </li>
          <li>
            <span class="trust-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M5 12.5l4 4L19 7" />
              </svg>
            </span>
            数字签名验证
          </li>
        </ul>
      </div>
      <div class="hero-visual" aria-hidden="true">
        <span class="orbit orbit-one"></span>
        <span class="orbit orbit-two"></span>
        <span class="orbit orbit-three"></span>
        <span class="hero-shield">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
            <path d="M12 3l7 3.5v5.2c0 4.3-3 7.7-7 9.3-4-1.6-7-5-7-9.3V6.5L12 3z" fill="currentColor" />
            <path d="m8.2 11.4 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
            <path d="m8.2 15.2 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </span>
        <span class="float-chip chip-hash">SHA-256</span>
        <span class="float-chip chip-sign">签名有效</span>
        <span class="float-chip chip-source">官方来源</span>
      </div>
    </section>
  {:else}
    <div class="summary-strip" aria-label="检查结果概览">
      <div class="summary-chip tone-blue">
        <span class="summary-dot" aria-hidden="true"></span>
        <span class="summary-label">可更新</span>
        <strong>{report.updatable.length}</strong>
      </div>
      <div class="summary-chip tone-green">
        <span class="summary-dot" aria-hidden="true"></span>
        <span class="summary-label">已是最新</span>
        <strong>{report.up_to_date.length}</strong>
      </div>
      <div class="summary-chip tone-amber">
        <span class="summary-dot" aria-hidden="true"></span>
        <span class="summary-label">未识别</span>
        <strong>{report.unidentified.length}</strong>
      </div>
      <div class="summary-chip tone-gray">
        <span class="summary-dot" aria-hidden="true"></span>
        <span class="summary-label">已跳过</span>
        <strong>{report.skipped.length}</strong>
      </div>
      <span class="summary-meta">
        扫描 {report.scanned} · 过滤 {report.filtered} · {formatMs(report.scan_ms)}
      </span>
    </div>

    <details class="group" open>
      <summary>
        <span class="group-title"><span class="group-dot blue"></span>可更新</span>
        <span class="count">{report.updatable.length}</span>
        <span class="chevron" aria-hidden="true">›</span>
      </summary>
      <div class="group-body">
        {#if report.updatable.length === 0}
          <div class="empty-state">
            <div class="empty-icon" aria-hidden="true">✓</div>
            <strong>所有识别到的应用都是最新版本</strong>
            <span>目录中没有可用于当前应用的更新。</span>
          </div>
        {:else}
          {#each report.updatable as item (item.instance_id)}
            <article class="app-row">
              <AppIcon
                name={item.display_name}
                path={item.icon_path}
                site={item.official_site}
              />
              <div class="app-body">
                <div class="app-title">
                  <strong>{item.display_name}</strong>
                  {#if item.confidence === "low"}
                    <span class="tag warn">{confidenceLabel(item.confidence)}</span>
                  {/if}
                  <span class="tag" class:ok={item.download_type === "direct"}>
                    {downloadLabel(item.download_type)}
                  </span>
                  {#if item.arch}<span class="tag">{item.arch}</span>{/if}
                  {#if item.size}<span class="tag">{formatBytes(item.size)}</span>{/if}
                  {#if item.portable}
                    <span class="tag">便携版</span>
                  {/if}
                  {#if item.portable && !item.can_uninstall}
                    <span class="tag warn" title="该目录包含其他便携应用，无法自动卸载">
                      共享目录
                    </span>
                  {/if}
                  {#if item.download_type === "direct" && !item.signature_required}
                    <span
                      class="tag warn"
                      title="目录声明该官方安装包未签名，将使用 SHA-256 校验完整性"
                    >
                      官方未签名
                    </span>
                  {/if}
                </div>
                <div class="app-meta">
                  <span>{item.local_name}</span>
                  {#if sourceHost(item.official_site)}
                    <span class="dot">·</span>
                    <span>{sourceHost(item.official_site)}</span>
                  {/if}
                  {#if item.install_path}
                    <span class="dot">·</span>
                    <span class="app-path" title={item.install_path}>{item.install_path}</span>
                  {/if}
                </div>
                <div class="version-line">
                  <span class="version">{item.local_version ?? "未知"}</span>
                  <span class="version-arrow">→</span>
                  <span class="version latest">{item.latest_version ?? "需到官网查看"}</span>
                </div>
                {#if progress[item.key]}
                  {@const current = progress[item.key]}
                  {@const percent = progressPercent(current)}
                  <div class="progress-wrap">
                    <div class="progress-info">
                      <span>{percent != null ? `${percent}%` : "下载中"}</span>
                      <span>
                        {formatBytes(current.received)} / {current.total
                          ? formatBytes(current.total)
                          : "未知大小"}
                        {#if formatSpeed(speeds[item.key])}
                          · {formatSpeed(speeds[item.key])}
                        {/if}
                      </span>
                    </div>
                    <div class="progress-track" class:indeterminate={percent == null}>
                      <div class="progress-bar" style={`width: ${percent ?? 35}%`}></div>
                    </div>
                  </div>
                {/if}
              </div>
              <div class="app-actions">
                {#if downloadStates[item.key] === "verifying"}
                  <span class="installing"><span class="spinner" aria-hidden="true"></span>校验中…</span>
                {:else if downloadStates[item.key] === "downloading" || progress[item.key]}
                  {#if progress[item.key]}
                    <button class="btn btn-ghost" onclick={() => cancelDownload(item.key)}>取消</button>
                  {:else}
                    <span class="installing"><span class="spinner" aria-hidden="true"></span>准备下载…</span>
                    <button class="btn btn-ghost" onclick={() => cancelDownload(item.key)}>
                      取消
                    </button>
                  {/if}
                {:else if installing[item.key]}
                  <span class="installing"><span class="spinner" aria-hidden="true"></span>安装中…</span>
                {:else if uninstalling[item.local_id]}
                  <span class="installing"><span class="spinner" aria-hidden="true"></span>卸载中…</span>
                {:else}
                  {#if item.portable}
                    {#if item.download_url}
                      <button class="btn btn-primary" onclick={() => download(item.key)}>
                        下载安装包
                      </button>
                      {#if downloadedKeys[item.key]}
                        <button class="btn btn-secondary" onclick={() => openDownloadDir(item.key)}>
                          打开下载目录
                        </button>
                      {/if}
                    {:else}
                      <button
                        class="btn btn-primary"
                        onclick={() => openSite(item.download_page || item.official_site)}
                      >
                        打开下载页
                      </button>
                    {/if}
                  {:else if item.download_url}
                    <button
                      class="btn btn-primary"
                      onclick={() => downloadAndInstall(item)}
                      disabled={installing[item.key]}
                    >
                      下载并安装
                    </button>
                    <button class="btn btn-secondary" onclick={() => download(item.key)}>
                      仅下载
                    </button>
                  {:else}
                    <button
                      class="btn btn-primary"
                      onclick={() => openSite(item.download_page || item.official_site)}
                    >
                      {item.latest_version ? "打开下载页" : "打开官网"}
                    </button>
                  {/if}

                  <div class="action-menu">
                    <button
                      class="btn btn-ghost menu-btn"
                      type="button"
                      aria-label="更多操作"
                      aria-expanded={actionMenuFor === item.instance_id}
                      onclick={(event) => {
                        event.stopPropagation();
                        actionMenuFor =
                          actionMenuFor === item.instance_id ? "" : item.instance_id;
                      }}
                    >
                      ⋯
                    </button>
                    {#if actionMenuFor === item.instance_id}
                      <div class="menu-pop" role="menu">
                        {#if item.latest_version}
                          <button
                            type="button"
                            role="menuitem"
                            onclick={() => {
                              actionMenuFor = "";
                              skipVersion(item.key, item.latest_version);
                            }}
                          >
                            跳过此版本
                          </button>
                        {/if}
                        {#if item.download_page && item.download_url}
                          <button
                            type="button"
                            role="menuitem"
                            onclick={() => {
                              actionMenuFor = "";
                              openSite(item.download_page);
                            }}
                          >
                            打开下载页
                          </button>
                        {/if}
                        {#if item.official_site && item.official_site !== item.download_page}
                          <button
                            type="button"
                            role="menuitem"
                            onclick={() => {
                              actionMenuFor = "";
                              openSite(item.official_site);
                            }}
                          >
                            打开官网
                          </button>
                        {/if}
                        {#if downloadedKeys[item.key] && !item.portable}
                          <button
                            type="button"
                            role="menuitem"
                            onclick={() => {
                              actionMenuFor = "";
                              openDownloadDir(item.key);
                            }}
                          >
                            打开下载目录
                          </button>
                        {/if}
                        <button
                          type="button"
                          role="menuitem"
                          class="danger-text"
                          disabled={!item.can_uninstall ||
                            !!downloadStates[item.key] ||
                            !!progress[item.key] ||
                            !!installing[item.key]}
                          title={item.can_uninstall ? undefined : "没有可用的卸载信息"}
                          onclick={() => {
                            actionMenuFor = "";
                            askUninstall(
                              item.local_id,
                              item.display_name,
                              null,
                              item.install_path,
                              item.portable,
                            );
                          }}
                        >
                          卸载
                        </button>
                      </div>
                    {/if}
                  </div>
                {/if}
              </div>
            </article>
          {/each}
        {/if}
      </div>
    </details>

    {#if report.up_to_date.length}
      <details class="group">
        <summary>
          <span class="group-title"><span class="group-dot green"></span>已是最新</span>
          <span class="count">{report.up_to_date.length}</span>
          <span class="chevron" aria-hidden="true">›</span>
        </summary>
        <div class="group-body">
          {#each report.up_to_date as item (item.instance_id)}
            <div class="compact-row">
              <span class="status-dot" aria-hidden="true"></span>
              <span class="compact-name">
                <span>
                  {item.display_name}
                  {#if item.portable}<span class="tag">便携版</span>{/if}
                </span>
                {#if item.install_path}
                  <span class="compact-path" title={item.install_path}>{item.install_path}</span>
                {/if}
              </span>
              <span class="compact-version">{item.local_version ?? "未知"}</span>
              {#if uninstalling[item.local_id]}
                <span class="compact-actions">
                  <span class="installing"><span class="spinner" aria-hidden="true"></span>卸载中…</span>
                </span>
              {:else}
                <span class="compact-actions">
                  <button class="link-btn" onclick={() => openSite(item.official_site)}>官网</button>
                  <button
                    class="link-btn danger-text"
                    disabled={!item.can_uninstall}
                    title={item.can_uninstall ? undefined : "没有可用的卸载信息"}
                    onclick={() =>
                      askUninstall(
                        item.local_id,
                        item.display_name,
                        null,
                        item.install_path,
                        item.portable,
                      )}
                  >
                    卸载
                  </button>
                </span>
              {/if}
            </div>
          {/each}
        </div>
      </details>
    {/if}

    {#if report.unidentified.length}
      <details class="group" open>
        <summary>
          <span class="group-title"><span class="group-dot amber"></span>未识别</span>
          <span class="count">{report.unidentified.length}</span>
          <span class="chevron" aria-hidden="true">›</span>
        </summary>
        <div class="group-body">
          {#each report.unidentified as item (item.local.local_id)}
            <article class="app-row">
              <AppIcon
                name={item.local.name}
                path={item.local.exe_path ?? item.local.install_path}
                muted
              />
              <div class="app-body">
                <div class="app-title">
                  <strong>{item.local.name}</strong>
                  {#if item.local.source === "shortcut"}
                    <span class="tag">便携版</span>
                  {/if}
                </div>
                <div class="app-meta">
                  <span>{item.local.version ?? "未知版本"}</span>
                  {#if item.local.publisher}
                    <span class="dot">·</span>
                    <span>{item.local.publisher}</span>
                  {/if}
                </div>
                {#if item.local.install_path}
                  <div class="app-path-line" title={item.local.install_path}>
                    {item.local.install_path}
                  </div>
                {/if}
                <div class="reason">{item.reason}</div>
              </div>
              <div class="app-actions">
                {#if uninstalling[item.local.local_id]}
                  <span class="installing">
                    <span class="spinner" aria-hidden="true"></span>卸载中…
                  </span>
                {:else}
                  <button class="btn btn-secondary" onclick={() => searchSite(item.local.name)}>
                    搜索官网
                  </button>
                  <button class="btn btn-ghost" onclick={() => openSubmit(item)}>
                    提交官网
                  </button>
                  <button
                    class="btn btn-ghost danger-text"
                    disabled={!canUninstallLocal(item.local)}
                    title={canUninstallLocal(item.local) ? undefined : "没有可用的卸载信息"}
                    onclick={() =>
                      askUninstall(
                        item.local.local_id,
                        item.local.name,
                        item.local.publisher,
                        item.local.install_path,
                        item.local.source === "shortcut",
                      )}
                  >
                    卸载
                  </button>
                {/if}
              </div>
            </article>
          {/each}
        </div>
      </details>
    {/if}

    {#if report.skipped.length}
      <details class="group">
        <summary>
          <span class="group-title"><span class="group-dot gray"></span>已跳过</span>
          <span class="count">{report.skipped.length}</span>
          <span class="chevron" aria-hidden="true">›</span>
        </summary>
        <div class="group-body">
          {#each report.skipped as item (item.instance_id)}
            <div class="compact-row">
              <span class="compact-name">
                <span>
                  {item.display_name}
                  {#if item.portable}<span class="tag">便携版</span>{/if}
                </span>
                {#if item.install_path}
                  <span class="compact-path" title={item.install_path}>{item.install_path}</span>
                {/if}
              </span>
              <span class="compact-version">
                {item.local_version ?? "未知"} → {item.latest_version ?? "未知"}
              </span>
              {#if uninstalling[item.local_id]}
                <span class="compact-actions">
                  <span class="installing"><span class="spinner" aria-hidden="true"></span>卸载中…</span>
                </span>
              {:else}
                <span class="compact-actions">
                  <button class="link-btn" onclick={() => unskipVersion(item.key)}>取消跳过</button>
                  <button
                    class="link-btn danger-text"
                    disabled={!item.can_uninstall}
                    title={item.can_uninstall ? undefined : "没有可用的卸载信息"}
                    onclick={() =>
                      askUninstall(
                        item.local_id,
                        item.display_name,
                        null,
                        item.install_path,
                        item.portable,
                      )}
                  >
                    卸载
                  </button>
                </span>
              {/if}
            </div>
          {/each}
        </div>
      </details>
    {/if}

    <footer class="statusbar">
      <span>扫描 {report.scanned} 个应用</span>
      <span class="dot">·</span>
      <span>过滤 {report.filtered} 个</span>
      <span class="dot">·</span>
      <span>耗时 {formatMs(report.scan_ms)}</span>
      {#if report.catalog_generated_at}
        <span class="dot">·</span>
        <span>目录 {formatDate(report.catalog_generated_at)}</span>
      {/if}
    </footer>
  {/if}

  {:else if view === "browse"}
    <section class="page-card browse-page">
      <header class="page-head browse-head">
        <div>
          <span class="page-kicker">Catalog</span>
          <h2>浏览与搜索</h2>
          <p>搜索服务端已收录的目录；未收录时可在设置中开启关键字上报，帮助后续收录。</p>
        </div>
        <span class="catalog-pill">
          {browseEntries.length} 个收录
        </span>
      </header>

      <div class="browse-toolbar">
        <div class="search-box">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" aria-hidden="true">
            <circle cx="10.5" cy="10.5" r="6.5" />
            <path d="M15.2 15.2 21 21" />
          </svg>
          <input
            bind:value={browseQuery}
            placeholder="搜索应用名、key、别名或厂商"
            aria-label="搜索应用目录"
            onkeydown={(event) => {
              if (event.key === "Enter") runBrowseSearch();
            }}
          />
        </div>
        <button class="btn btn-primary" onclick={runBrowseSearch}>搜索</button>
      </div>

      {#if browseLoading}
        <div class="loading-card browse-loading">
          <span class="spinner large" aria-hidden="true"></span>
          <h2>正在加载目录…</h2>
          <p>读取签名目录并建立本地索引。</p>
        </div>
      {:else if browseError}
        <div class="banner banner-warn" role="status">
          <span>目录加载失败：{browseError}</span>
        </div>
      {:else if browseSearched && browseResults.length === 0}
        <div class="browse-empty">
          <span class="browse-empty-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6">
              <circle cx="10.5" cy="10.5" r="6.5" />
              <path d="M15.2 15.2 21 21" />
              <path d="M8 10.5h5" />
            </svg>
          </span>
          <strong>未收录「{browseQuery.trim()}」</strong>
          {#if !settings?.submit_search_keywords}
            <p>可在设置中打开「提交搜索关键字」，帮助服务端收录新应用。</p>
            <button class="btn btn-secondary" onclick={openSettings}>去设置</button>
          {:else}
            <p>已记录本次搜索，夜间任务会尝试发现它的官方网站。</p>
          {/if}
        </div>
      {:else if browseResults.length === 0}
        <div class="browse-empty">
          <span class="browse-empty-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6">
              <path d="M4 7.5 12 3l8 4.5v9L12 21l-8-4.5v-9Z" />
              <path d="M4 7.5 12 12l8-4.5" />
            </svg>
          </span>
          <strong>目录中暂无可显示的应用</strong>
          <p>等待服务端发布目录后再试。</p>
        </div>
      {:else}
        <div class="browse-result-meta">
          <span>
            {browseSearched ? `找到 ${browseResults.length} 个结果` : `全部 ${browseResults.length} 个应用`}
          </span>
          {#if browseSearched}
            <button class="link-btn" onclick={() => { browseQuery = ""; runBrowseSearch(); }}>
              清除搜索
            </button>
          {/if}
        </div>
        <ul class="browse-grid">
          {#each browseResults as entry (entry.key)}
            <li class="browse-card">
              <div class="browse-card-head">
                <AppIcon name={entry.display_name} site={entry.official_site} size={34} />
                <span class="browse-status" class:active={entry.status === "active"}>
                  {catalogStatusLabel(entry.status)}
                </span>
              </div>
              <strong class="browse-name">{entry.display_name}</strong>
              <span class="browse-key">{entry.key}</span>
              <div class="browse-meta">
                <span>版本 {entry.latest?.version ?? "—"}</span>
                {#if entry.aliases?.length}
                  <span class="browse-alias">{entry.aliases.slice(0, 2).join(" · ")}</span>
                {/if}
              </div>
              <div class="browse-links">
                {#if entry.official_site}
                  <button class="link-btn" onclick={() => openSite(entry.official_site)}>
                    官网
                  </button>
                {/if}
                {#if entry.download_page}
                  <button class="link-btn" onclick={() => openSite(entry.download_page)}>
                    下载页
                  </button>
                {/if}
              </div>
            </li>
          {/each}
        </ul>
      {/if}
    </section>
  {:else if view === "settings"}
    {#if draftSettings}
      <section class="page-card settings-page">
        <header class="page-head">
          <span class="page-kicker">Preferences</span>
          <h2>设置</h2>
          <p>网络、目录和检查行为。修改后点击“保存并检查”。</p>
        </header>
        <div class="settings-grid">
          <section class="settings-group">
            <h3>语言</h3>
            <label class="field">
              <span>界面语言</span>
              <select
                bind:value={draftSettings.locale}
                onchange={() => setLocale(draftSettings?.locale || detectLocale())}
              >
                <option value="">跟随系统</option>
                {#each localeOptions as option (option.code)}
                  <option value={option.code}>{option.name}</option>
                {/each}
              </select>
            </label>
            <p class="hint">
              自定义语言包可放入数据目录下的 <code>lang</code> 文件夹；下次启动自动加载。
              从右到左书写的语言可能显示不完整。
            </p>
          </section>

          <section class="settings-group">
            <h3>网络</h3>
            <label class="field">
              <span>代理地址</span>
              <input bind:value={draftSettings.proxy_url} placeholder="http://proxy:8080" />
            </label>
            <p class="hint">
              留空表示直连；只支持 HTTP/HTTPS 代理，不支持 PAC 或 SOCKS。
            </p>
            <label class="field">
              <span>API 地址</span>
              <input bind:value={draftSettings.api_url} placeholder="http://localhost:8000" />
            </label>
            <p class="hint">
              用于提交未识别应用的官网；非本机地址必须使用 HTTPS。
            </p>
          </section>

          <section class="settings-group">
            <h3>目录</h3>
            <label class="field">
              <span>目录地址</span>
              <input bind:value={draftSettings.catalog_url} spellcheck="false" />
            </label>
            <p class="hint">
              当前目录：{formatDate(catalogStatus?.generated_at)}
              {#if catalogStatus?.apps} · {catalogStatus.apps} 个应用{/if}
            </p>
          </section>

          <section class="settings-group">
            <h3>行为</h3>
            <label class="toggle-row">
              <span>启动时自动检查</span>
              <input type="checkbox" bind:checked={draftSettings.auto_check_on_start} />
            </label>
            <label class="toggle-row">
              <span>校验目录要求的数字签名</span>
              <input type="checkbox" bind:checked={draftSettings.require_signature} />
            </label>
            <p class="hint">
              目录标记为未签名的官方安装包（如 7-Zip）不会强制验签，但仍须通过 SHA-256；缺少 SHA-256 时不允许直链下载。
            </p>
            <label class="toggle-row">
              <span>允许官方下载跳转到 CDN <span class="tag">需 SHA-256</span></span>
              <input type="checkbox" bind:checked={draftSettings.allow_hash_redirects} />
            </label>
            <p class="hint">
              目录提供 SHA-256 时，允许官方链接跳转到公网 HTTPS CDN 并强制校验哈希；无哈希时仍按域名白名单。
            </p>
            <label class="toggle-row">
              <span>提交搜索关键字 <span class="tag">帮助收录新应用</span></span>
              <input type="checkbox" bind:checked={draftSettings.submit_search_keywords} />
            </label>
            <p class="hint">
              默认关闭；开启后仅在浏览页主动搜索时静默上报关键字，关闭时不会发起任何上报请求。
            </p>
            <label class="field-row">
              <span>下载并发</span>
              <input type="number" min="1" max="4" bind:value={draftSettings.download_concurrency} />
            </label>
            <label class="toggle-row">
              <span>匿名上报未识别应用 <span class="tag">预留</span></span>
              <input type="checkbox" bind:checked={draftSettings.opt_in_report} />
            </label>
          </section>

          {#if Object.keys(draftSettings.skip_versions).length}
            <section class="settings-group">
              <h3>已跳过版本</h3>
              {#each Object.entries(draftSettings.skip_versions) as [key, versions] (key)}
                <div class="skip-row">
                  <span>{appName(key)}</span>
                  <span class="muted">{versions.join("、")}</span>
                  <button class="link-btn" onclick={() => unskipVersion(key)}>取消</button>
                </div>
              {/each}
            </section>
          {/if}
        </div>
        <footer class="page-foot">
          <button class="btn btn-ghost" onclick={backToMain}>取消</button>
          <button class="btn btn-primary" onclick={save}>保存并检查</button>
        </footer>
      </section>
    {:else}
      <section class="loading-card">
        <span class="spinner large" aria-hidden="true"></span>
        <h2>正在读取设置…</h2>
      </section>
    {/if}
  {:else}
    <section class="page-card">
      <header class="page-head">
        <span class="page-kicker">About</span>
        <h2>关于</h2>
        <p>版本、安全策略和运行信息。</p>
      </header>
      <div class="about-hero">
        <div class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path d="M12 3l7 3.5v5.2c0 4.3-3 7.7-7 9.3-4-1.6-7-5-7-9.3V6.5L12 3z" fill="currentColor" />
            <path d="m8.2 11.4 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
            <path d="m8.2 15.2 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </div>
        <div>
          <h3>winapp-updater</h3>
          <p>Windows 应用更新检查器</p>
        </div>
      </div>
      <div class="about-grid wide">
        <span>客户端版本</span>
        <span>{appInfo ? `${appInfo.name} ${appInfo.version}` : "未知"}</span>
        <span>目录版本</span>
        <span>{formatDate(catalogStatus?.generated_at)}</span>
        <span>目录应用数</span>
        <span>{catalogStatus?.apps ?? "未知"}</span>
        <span>公钥 ID</span>
        <span>{catalogStatus?.key_id ?? "未知"}</span>
        <span>代理</span>
        <span>{settings?.proxy_url ? settings.proxy_url : "直连"}</span>
        <span>API 地址</span>
        <span>{settings?.api_url || "未配置"}</span>
        <span>数据目录</span>
        <span>%LOCALAPPDATA%\winapp-updater</span>
        <span>日志目录</span>
        <span>%LOCALAPPDATA%\winapp-updater\logs</span>
      </div>
      <div class="security-note">
        <strong>安全策略</strong>
        <p>只从目录声明的官方域名下载；校验 size、SHA-256 和 Authenticode 签名；用户提交的官网由服务端隔离解析，管理员审核通过后才会进入目录。</p>
      </div>
      <footer class="page-foot">
        <button class="btn btn-secondary" onclick={() => openSite("https://apps.mibcxb.org/WinappUpdater/")}>打开部署站点</button>
        <button class="btn btn-secondary" onclick={openLogDir}>打开日志目录</button>
        <button class="btn btn-ghost" onclick={() => (view = "main")}>返回</button>
      </footer>
    </section>
  {/if}

  {#if submitTarget}
    <div class="drawer-backdrop" role="presentation">
      <div class="modal" role="dialog" aria-modal="true" aria-label="提交官网" use:focusTrap>
        <header class="drawer-head">
          <h2>提交官网</h2>
          <button class="icon-btn" aria-label="关闭提交" onclick={() => (submitTarget = null)}>×</button>
        </header>
        <div class="modal-body">
          <p class="hint">
            应用：<strong>{submitTarget.local.name}</strong>
            {#if submitTarget.local.publisher} · {submitTarget.local.publisher}{/if}
          </p>
          <label class="field">
            <span>官网或官方下载页 URL</span>
            <input
              bind:value={submitUrl}
              placeholder="https://example.com/download"
              spellcheck="false"
              data-autofocus
            />
          </label>
          <p class="hint">
            提交后由服务端在隔离环境静态解析，管理员审核通过后才会进入目录。请勿提交网盘、论坛或软件下载站链接。
          </p>
        </div>
        <footer class="drawer-foot">
          <button class="btn btn-ghost" onclick={() => (submitTarget = null)}>取消</button>
          <button class="btn btn-primary" onclick={submitSiteRequest} disabled={submitting}>
            {submitting ? "提交中…" : "提交"}
          </button>
        </footer>
      </div>
    </div>
  {/if}

  {#if uninstallTarget}
    <div class="drawer-backdrop" role="presentation">
      <div class="modal" role="dialog" aria-modal="true" aria-label="确认卸载" use:focusTrap>
        <header class="drawer-head">
          <h2>卸载应用</h2>
          <button
            class="icon-btn"
            aria-label="关闭卸载"
            onclick={() => (uninstallTarget = null)}
          >
            ×
          </button>
        </header>
        <div class="modal-body">
          <p class="hint">
            应用：<strong>{uninstallTarget.name}</strong>
            {#if uninstallTarget.publisher} · {uninstallTarget.publisher}{/if}
          </p>
          {#if uninstallTarget.portable}
            <p class="danger-note">
              将把 <code>{uninstallTarget.path ?? "未知目录"}</code> 整个目录和指向它的桌面快捷方式移到回收站，可从回收站恢复。
            </p>
          {:else}
            <p class="hint">
              将启动应用登记的官方卸载程序，可能需要管理员权限；取消 UAC 不会卸载，应用不会使用静默参数。
            </p>
          {/if}
        </div>
        <footer class="drawer-foot">
          <button class="btn btn-ghost" onclick={() => (uninstallTarget = null)}>取消</button>
          <button class="btn btn-danger" onclick={confirmUninstall} data-autofocus>确认卸载</button>
        </footer>
      </div>
    </div>
  {/if}
</main>

<style>
  :global(:root) {
    color-scheme: light dark;
    --bg: #f4f8f5;
    --bg-deep: #eaf3ee;
    --surface: #ffffff;
    --surface-2: #f7fbf9;
    --surface-3: #edf6f1;
    --border: #deeae4;
    --border-strong: #c7dbd1;
    --text: #10231c;
    --text-soft: #344b43;
    --muted: #5f7268;
    --primary: #0b7a57;
    --primary-hover: #086747;
    --primary-soft: #e4f6ee;
    --primary-deep: #065f46;
    --on-primary: #ffffff;
    --success: #0f7a52;
    --success-soft: #e3f6ec;
    --warn: #a16207;
    --warn-soft: #fdf3dc;
    --danger: #b42318;
    --danger-soft: #fdeceb;
    --shadow: 0 18px 44px -24px rgba(10, 60, 42, 0.28);
    --shadow-sm: 0 1px 2px rgba(16, 40, 32, 0.04), 0 10px 26px -22px rgba(6, 95, 70, 0.3);
    --ring: 0 0 0 3px rgba(11, 122, 87, 0.18);
    --radius: 18px;
  }

  @media (prefers-color-scheme: dark) {
    :global(:root) {
      --bg: #08120f;
      --bg-deep: #0b1a15;
      --surface: #0f211b;
      --surface-2: #0c1b16;
      --surface-3: #16302a;
      --border: #1e3a31;
      --border-strong: #2d5145;
      --text: #e8f5ef;
      --text-soft: #c2ddd2;
      --muted: #90afa3;
      --primary: #5ee0b0;
      --primary-hover: #7ff0c6;
      --primary-soft: #123a2e;
      --primary-deep: #34d399;
      --on-primary: #06251b;
      --success: #6ee7b7;
      --success-soft: #0f3a2c;
      --warn: #fcd34d;
      --warn-soft: #3d2c0d;
      --danger: #fca5a5;
      --danger-soft: #43181a;
      --shadow: 0 18px 44px rgba(0, 0, 0, 0.45);
      --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.28), 0 12px 30px -22px rgba(0, 0, 0, 0.7);
      --ring: 0 0 0 3px rgba(94, 224, 176, 0.22);
    }
  }

  :global(body) {
    margin: 0;
    background:
      radial-gradient(1100px 620px at 8% -12%, rgba(16, 185, 129, 0.12), transparent 62%),
      radial-gradient(900px 560px at 96% 0%, rgba(6, 95, 70, 0.08), transparent 58%),
      linear-gradient(180deg, var(--bg) 0%, var(--bg-deep) 100%);
    background-attachment: fixed;
    color: var(--text);
    font-family:
      "Segoe UI Variable Text",
      "Segoe UI",
      "Microsoft YaHei UI",
      "Microsoft YaHei",
      "PingFang SC",
      system-ui,
      -apple-system,
      sans-serif;
    -webkit-font-smoothing: antialiased;
    -moz-osx-font-smoothing: grayscale;
  }

  @media (prefers-color-scheme: dark) {
    :global(body) {
      background:
        radial-gradient(1000px 560px at 8% -10%, rgba(52, 211, 153, 0.14), transparent 62%),
        radial-gradient(820px 520px at 96% 0%, rgba(16, 185, 129, 0.08), transparent 58%),
        linear-gradient(180deg, var(--bg) 0%, var(--bg-deep) 100%);
      background-attachment: fixed;
    }
  }

  :global(*),
  :global(*::before),
  :global(*::after) {
    box-sizing: border-box;
  }

  main {
    width: 100%;
    max-width: 1120px;
    min-height: 100vh;
    margin: 0 auto;
    padding: 26px 26px 36px;
  }

  button,
  input {
    font: inherit;
  }

  button {
    cursor: pointer;
  }

  button:disabled {
    cursor: not-allowed;
    opacity: 0.55;
  }

  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 20px;
  }

  .brand {
    display: flex;
    align-items: center;
    gap: 13px;
    min-width: 0;
  }

  .brand-mark {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 46px;
    height: 46px;
    flex: 0 0 auto;
    border-radius: 14px;
    background: linear-gradient(140deg, #34d399, #10b981 60%, #047857);
    color: #fff;
    box-shadow:
      0 10px 22px -10px rgba(16, 185, 129, 0.65),
      inset 0 1px 0 rgba(255, 255, 255, 0.35);
  }

  .brand-mark svg {
    width: 23px;
    height: 23px;
  }

  .brand-eyebrow {
    display: block;
    margin-bottom: 1px;
    color: var(--primary);
    font-size: 9.5px;
    font-weight: 700;
    letter-spacing: 0.16em;
  }

  h1 {
    margin: 0;
    font-size: 20px;
    font-weight: 700;
    letter-spacing: -0.02em;
    line-height: 1.25;
  }

  .brand-sub {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin: 5px 0 0;
    color: var(--muted);
    font-size: 11.5px;
  }

  .sub-chip {
    display: inline-flex;
    align-items: center;
    padding: 1px 8px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: color-mix(in srgb, var(--surface) 72%, transparent);
    white-space: nowrap;
  }

  .top-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex: 0 0 auto;
  }

  .btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 9px 14px;
    border: 1px solid transparent;
    border-radius: 10px;
    font-size: 13px;
    font-weight: 600;
    white-space: nowrap;
    transition:
      background 0.16s ease,
      border-color 0.16s ease,
      color 0.16s ease,
      box-shadow 0.16s ease,
      transform 0.16s ease;
  }

  .btn:active:not(:disabled) {
    transform: translateY(1px);
  }

  .btn-primary {
    background: linear-gradient(135deg, #0f7f5c 0%, var(--primary) 55%, var(--primary-deep) 100%);
    color: var(--on-primary);
    box-shadow: 0 12px 24px -14px rgba(6, 95, 70, 0.9), inset 0 1px 0 rgba(255, 255, 255, 0.18);
  }

  .btn-primary:hover:not(:disabled) {
    filter: brightness(1.05);
    box-shadow: 0 14px 28px -14px rgba(6, 95, 70, 0.95), inset 0 1px 0 rgba(255, 255, 255, 0.2);
  }

  .btn-secondary {
    background: var(--surface);
    border-color: var(--border);
    color: var(--text-soft);
    box-shadow: 0 1px 2px rgba(16, 24, 40, 0.03);
  }

  .btn-secondary:hover:not(:disabled) {
    border-color: var(--border-strong);
    background: var(--surface-2);
  }

  .btn-ghost {
    border-color: var(--border);
    background: var(--surface-2);
    color: var(--text-soft);
    box-shadow: 0 1px 2px rgba(16, 24, 40, 0.03);
  }

  .btn-ghost:hover:not(:disabled) {
    border-color: var(--border-strong);
    background: var(--surface-3);
    color: var(--text);
  }

  .btn-ghost.danger-text:hover:not(:disabled) {
    border-color: #f0c4c0;
    background: var(--danger-soft);
    color: var(--danger);
  }

  .icon-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    padding: 0;
    border: 1px solid var(--border);
    border-radius: 11px;
    background: var(--surface);
    color: var(--text-soft);
    font-size: 20px;
    line-height: 1;
    box-shadow: 0 1px 2px rgba(16, 24, 40, 0.03);
  }

  .icon-btn:hover:not(:disabled) {
    border-color: var(--border-strong);
    background: var(--surface-2);
  }

  .btn:focus-visible,
  .icon-btn:focus-visible,
  .link-btn:focus-visible,
  summary:focus-visible {
    outline: 2px solid var(--primary);
    outline-offset: 2px;
  }

  .spinner {
    width: 14px;
    height: 14px;
    border: 2px solid currentColor;
    border-right-color: transparent;
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
  }

  .spinner.large {
    width: 28px;
    height: 28px;
    border-width: 3px;
    color: var(--primary);
  }

  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }

  .checking-line {
    height: 2px;
    margin: -8px 0 12px;
    border-radius: 2px;
    background: linear-gradient(90deg, transparent, var(--primary), transparent);
    background-size: 50% 100%;
    animation: sweep 1.1s linear infinite;
  }

  @keyframes sweep {
    from {
      background-position: -50% 0;
    }
    to {
      background-position: 150% 0;
    }
  }

  .banner-stack {
    display: grid;
    gap: 8px;
    margin-bottom: 14px;
  }

  .banner {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    padding: 10px 12px;
    border-radius: 10px;
    font-size: 13px;
    line-height: 1.55;
  }

  .banner svg {
    width: 17px;
    height: 17px;
    flex: 0 0 auto;
    margin-top: 1px;
  }

  .banner-warn {
    background: var(--warn-soft);
    color: var(--warn);
  }

  .banner-error {
    background: var(--danger-soft);
    color: var(--danger);
  }

  .banner-success {
    background: var(--success-soft);
    color: var(--success);
  }

  .banner-close {
    margin-left: auto;
    padding: 0 2px;
    border: 0;
    background: transparent;
    color: inherit;
    font-size: 17px;
    line-height: 1;
  }

  .welcome-card {
    display: grid;
    grid-template-columns: minmax(0, 1.15fr) minmax(260px, 0.85fr);
    align-items: center;
    gap: 24px;
    max-width: 960px;
    margin: 42px auto;
    padding: 46px 44px;
    overflow: hidden;
    border: 1px solid var(--border);
    border-radius: 24px;
    background:
      radial-gradient(560px 320px at 92% 10%, rgba(16, 185, 129, 0.14), transparent 66%),
      radial-gradient(420px 280px at 8% 100%, rgba(6, 95, 70, 0.07), transparent 66%),
      var(--surface);
    box-shadow: var(--shadow);
  }

  .hero-copy {
    position: relative;
    z-index: 1;
  }

  .hero-badge {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 4px 11px;
    border: 1px solid #bfe6d5;
    border-radius: 999px;
    background: var(--primary-soft);
    color: var(--primary);
    font-size: 11px;
    font-weight: 600;
  }

  .hero-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--success);
    box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.14);
  }

  .welcome-card h2 {
    margin: 16px 0 0;
    font-size: clamp(27px, 3.1vw, 36px);
    font-weight: 700;
    line-height: 1.22;
    letter-spacing: -0.03em;
  }

  .welcome-card p {
    max-width: 460px;
    margin: 14px 0 0;
    color: var(--muted);
    font-size: 13.5px;
    line-height: 1.75;
  }

  .hero-actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    margin-top: 24px;
  }

  .hero-note {
    color: var(--muted);
    font-size: 11.5px;
  }

  .trust-list {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin: 26px 0 0;
    padding: 0;
    list-style: none;
  }

  .trust-list li {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 9px 4px 6px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: color-mix(in srgb, var(--surface) 78%, transparent);
    color: var(--text-soft);
    font-size: 11px;
    font-weight: 500;
  }

  .trust-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 17px;
    height: 17px;
    border-radius: 50%;
    background: var(--success-soft);
    color: var(--success);
  }

  .trust-icon svg {
    width: 11px;
    height: 11px;
  }

  .hero-visual {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 260px;
  }

  .orbit {
    position: absolute;
    border: 1px solid var(--border);
    border-radius: 50%;
  }

  .orbit-one {
    width: 220px;
    height: 220px;
    border-color: color-mix(in srgb, var(--primary) 18%, transparent);
  }

  .orbit-two {
    width: 168px;
    height: 168px;
    border-color: color-mix(in srgb, var(--primary) 26%, transparent);
    border-style: dashed;
  }

  .orbit-three {
    width: 116px;
    height: 116px;
    border-color: color-mix(in srgb, var(--primary) 34%, transparent);
  }

  .hero-shield {
    position: relative;
    z-index: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    width: 76px;
    height: 76px;
    border-radius: 22px;
    background: linear-gradient(140deg, #34d399, #10b981 60%, #047857);
    box-shadow:
      0 22px 44px -20px rgba(16, 185, 129, 0.7),
      inset 0 1px 0 rgba(255, 255, 255, 0.35);
    color: #fff;
  }

  .hero-shield svg {
    width: 38px;
    height: 38px;
  }

  .float-chip {
    position: absolute;
    z-index: 2;
    padding: 5px 10px;
    border: 1px solid var(--border);
    border-radius: 9px;
    background: color-mix(in srgb, var(--surface) 92%, transparent);
    box-shadow: var(--shadow-sm);
    color: var(--text-soft);
    font-size: 10.5px;
    font-weight: 600;
    backdrop-filter: blur(8px);
  }

  .chip-hash {
    top: 18px;
    right: 14px;
  }

  .chip-sign {
    right: 4px;
    bottom: 34px;
    color: var(--success);
  }

  .chip-source {
    bottom: 12px;
    left: 10px;
  }

  .loading-card {
    display: grid;
    justify-items: center;
    gap: 10px;
    max-width: 560px;
    margin: 52px auto;
    padding: 42px 34px;
    border: 1px solid var(--border);
    border-radius: 20px;
    background: var(--surface);
    box-shadow: var(--shadow);
    text-align: center;
  }

  .loading-card h2 {
    margin: 0;
    font-size: 20px;
  }

  .loading-card p {
    max-width: 430px;
    margin: 0 auto 8px;
    color: var(--muted);
    font-size: 13.5px;
    line-height: 1.7;
  }

  .loading-steps {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 7px;
    margin-top: 4px;
  }

  .step {
    padding: 4px 10px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface-2);
    color: var(--muted);
    font-size: 11px;
  }

  .step.done {
    border-color: #b7e1c8;
    background: var(--success-soft);
    color: var(--success);
  }

  .step.active {
    border-color: #bfe6d5;
    background: var(--primary-soft);
    color: var(--primary);
    font-weight: 600;
  }

  .summary-strip {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 14px;
  }

  .summary-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 10px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface);
    font-size: 12px;
    box-shadow: 0 1px 2px rgba(16, 24, 40, 0.03);
  }

  .summary-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--muted);
  }

  .summary-label {
    color: var(--muted);
  }

  .summary-chip strong {
    font-size: 13px;
    font-weight: 700;
  }

  .tone-blue .summary-dot {
    background: var(--primary);
  }

  .tone-green .summary-dot {
    background: var(--success);
  }

  .tone-amber .summary-dot {
    background: var(--warn);
  }

  .summary-meta {
    margin-left: auto;
    color: var(--muted);
    font-size: 11.5px;
  }

  .group {
    margin-bottom: 12px;
    overflow: hidden;
    border: 1px solid var(--border);
    border-radius: 16px;
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .group > summary {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 14px 16px;
    list-style: none;
    cursor: pointer;
    user-select: none;
    transition: background 0.15s ease;
  }

  .group > summary:hover {
    background: var(--surface-2);
  }

  .group > summary::-webkit-details-marker {
    display: none;
  }

  .group-title {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 14px;
    font-weight: 700;
  }

  .group-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--primary);
  }

  .group-dot.green {
    background: var(--success);
  }

  .group-dot.amber {
    background: var(--warn);
  }

  .group-dot.gray {
    background: var(--muted);
  }

  .count {
    min-width: 22px;
    padding: 1px 7px;
    border-radius: 999px;
    background: var(--surface-2);
    color: var(--muted);
    font-size: 12px;
    text-align: center;
  }

  .chevron {
    margin-left: auto;
    color: var(--muted);
    font-size: 18px;
    line-height: 1;
    transition: transform 0.15s ease;
  }

  .group[open] .chevron {
    transform: rotate(90deg);
  }

  .group-body {
    border-top: 1px solid var(--border);
  }

  .app-row {
    display: grid;
    grid-template-columns: 40px minmax(0, 1fr) auto;
    gap: 14px;
    align-items: start;
    padding: 14px 16px;
    border-top: 1px solid var(--border);
  }

  .app-row:first-child {
    border-top: 0;
  }

  .app-row:hover {
    background: var(--surface-2);
  }

  .app-body {
    min-width: 0;
  }

  .app-title {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    font-size: 14px;
  }

  .app-title strong {
    font-size: 14.5px;
  }

  .app-meta {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 3px;
    color: var(--muted);
    font-size: 12px;
  }

  .app-path,
  .compact-path,
  .app-path-line {
    color: var(--muted);
    font-size: 12px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .app-path {
    max-width: 28ch;
  }

  .compact-name {
    display: flex;
    flex-direction: column;
    gap: 2px;
    overflow: hidden;
  }

  .compact-path {
    max-width: 100%;
  }

  .app-path-line {
    margin-top: 2px;
    max-width: 100%;
  }

  .btn-danger {
    background: #dc2626;
    border-color: #dc2626;
    color: #fff;
  }

  .btn-danger:hover:not(:disabled) {
    background: #b91c1c;
    border-color: #b91c1c;
  }

  .danger-text {
    color: #dc2626;
  }

  .danger-note {
    color: #b91c1c;
    line-height: 1.6;
  }

  .danger-note code {
    overflow-wrap: anywhere;
  }

  .compact-actions {
    display: flex;
    gap: 6px;
    justify-content: flex-end;
    align-items: center;
  }

  .version-line {
    display: flex;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 7px;
    margin-top: 7px;
    color: var(--muted);
    font-size: 13px;
  }

  .version.latest {
    color: var(--text);
    font-weight: 700;
  }

  .version-arrow {
    color: var(--muted);
  }

  .tag {
    display: inline-flex;
    align-items: center;
    padding: 1px 7px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface-2);
    color: var(--muted);
    font-size: 11px;
    font-weight: 600;
  }

  .tag.ok {
    border-color: transparent;
    background: var(--success-soft);
    color: var(--success);
  }

  .tag.warn {
    border-color: transparent;
    background: var(--warn-soft);
    color: var(--warn);
  }

  .app-actions {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    flex-wrap: wrap;
    gap: 6px;
    padding-top: 2px;
  }

  .app-actions .btn {
    padding: 8px 11px;
    font-size: 12.5px;
  }

  .action-menu {
    position: relative;
    display: inline-flex;
  }

  .menu-btn {
    min-width: 36px;
    padding: 8px 10px;
    font-size: 17px;
    line-height: 1;
  }

  .menu-pop {
    position: absolute;
    top: calc(100% + 6px);
    right: 0;
    z-index: 60;
    display: flex;
    flex-direction: column;
    min-width: 174px;
    padding: 5px;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--surface);
    box-shadow: var(--shadow);
  }

  .menu-pop button {
    padding: 8px 10px;
    border: 0;
    border-radius: 6px;
    background: transparent;
    color: var(--text);
    font-size: 12.5px;
    text-align: left;
  }

  .menu-pop button:hover:not(:disabled) {
    background: var(--surface-2);
  }

  .menu-pop button:disabled {
    opacity: 0.45;
    cursor: default;
  }

  .menu-pop .danger-text {
    color: var(--danger);
  }

  .installing {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--primary);
    font-size: 12.5px;
    font-weight: 600;
  }

  .progress-wrap {
    margin-top: 9px;
  }

  .progress-info {
    display: flex;
    justify-content: space-between;
    gap: 10px;
    margin-bottom: 5px;
    color: var(--muted);
    font-size: 12px;
  }

  .progress-track {
    height: 6px;
    overflow: hidden;
    border-radius: 999px;
    background: var(--surface-2);
  }

  .progress-bar {
    height: 100%;
    border-radius: 999px;
    background: var(--primary);
    transition: width 0.2s linear;
  }

  .progress-track.indeterminate .progress-bar {
    width: 35% !important;
    animation: indeterminate 1.2s ease-in-out infinite;
  }

  @keyframes indeterminate {
    from {
      transform: translateX(-100%);
    }
    to {
      transform: translateX(300%);
    }
  }

  .compact-row {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto auto;
    gap: 10px;
    align-items: center;
    padding: 10px 16px;
    border-top: 1px solid var(--border);
    font-size: 13px;
  }

  .compact-row:first-child {
    border-top: 0;
  }

  .status-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--success);
  }

  .compact-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .compact-version {
    color: var(--muted);
    font-size: 12px;
  }

  .link-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    padding: 4px 9px;
    border: 1px solid var(--border);
    border-radius: 7px;
    background: var(--surface-2);
    color: var(--text-soft);
    font-size: 12px;
    font-weight: 600;
    line-height: 1.4;
    white-space: nowrap;
  }

  .link-btn:hover:not(:disabled) {
    border-color: var(--border-strong);
    background: var(--surface-3);
    color: var(--text);
  }

  .link-btn.danger-text:hover:not(:disabled) {
    border-color: #f0c4c0;
    background: var(--danger-soft);
    color: var(--danger);
  }

  .link-btn:disabled {
    background: var(--surface-2);
    color: var(--muted);
    cursor: not-allowed;
    opacity: 0.55;
  }

  .reason {
    margin-top: 4px;
    color: var(--muted);
    font-size: 12px;
  }

  .empty-state {
    display: grid;
    justify-items: center;
    gap: 7px;
    padding: 30px 16px;
    color: var(--muted);
    font-size: 13px;
    text-align: center;
  }

  .empty-state strong {
    color: var(--text);
    font-size: 14px;
  }

  .empty-icon {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 38px;
    height: 38px;
    border-radius: 50%;
    background: var(--success-soft);
    color: var(--success);
    font-size: 20px;
    font-weight: 700;
  }

  .statusbar {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
    padding: 4px 2px 24px;
    color: var(--muted);
    font-size: 12px;
  }

  .dot {
    color: var(--muted);
  }

  .page-card {
    max-width: 940px;
    margin: 0 auto;
    overflow: hidden;
    border: 1px solid var(--border);
    border-radius: 20px;
    background: var(--surface);
    box-shadow: var(--shadow);
  }

  .browse-page {
    max-width: 1000px;
  }

  .page-head {
    padding: 24px 28px 6px;
  }

  .page-kicker {
    display: block;
    margin-bottom: 5px;
    color: var(--primary);
    font-size: 9.5px;
    font-weight: 700;
    letter-spacing: 0.16em;
    text-transform: uppercase;
  }

  .page-head h2 {
    margin: 0;
    font-size: 23px;
    font-weight: 700;
    letter-spacing: -0.02em;
  }

  .page-head p {
    margin: 7px 0 0;
    color: var(--muted);
    font-size: 13px;
    line-height: 1.65;
  }

  .settings-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
    padding: 20px 28px 28px;
  }

  .settings-group {
    padding: 18px;
    border: 1px solid var(--border);
    border-radius: 14px;
    background: var(--surface-2);
  }

  .page-foot {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    padding: 16px 28px;
    border-top: 1px solid var(--border);
    background: var(--surface-2);
  }

  .about-hero {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 8px 28px 20px;
  }

  .about-hero h3 {
    margin: 0;
    font-size: 18px;
  }

  .about-hero p {
    margin: 3px 0 0;
    color: var(--muted);
    font-size: 13px;
  }

  .about-grid.wide {
    grid-template-columns: 140px minmax(0, 1fr);
    padding: 0 28px 20px;
  }

  .security-note {
    margin: 0 28px 22px;
    padding: 14px 16px;
    border: 1px solid var(--border);
    border-radius: 12px;
    background: var(--surface-2);
    font-size: 13px;
  }

  .security-note strong {
    display: block;
    margin-bottom: 5px;
  }

  .security-note p {
    margin: 0;
    color: var(--muted);
    line-height: 1.65;
  }

  .modal {
    display: flex;
    flex-direction: column;
    width: min(460px, 100%);
    max-height: 90vh;
    margin: auto;
    overflow: hidden;
    border: 1px solid var(--border);
    border-radius: 16px;
    background: var(--surface);
    box-shadow: var(--shadow);
    animation: slide-in 0.18s ease-out;
  }

  .modal-body {
    display: grid;
    gap: 12px;
    padding: 20px;
    overflow: auto;
  }

  .drawer-backdrop {
    position: fixed;
    inset: 0;
    z-index: 50;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px;
    background: rgba(15, 23, 42, 0.45);
  }

  @keyframes slide-in {
    from {
      transform: translateX(24px);
      opacity: 0.5;
    }
    to {
      transform: translateX(0);
      opacity: 1;
    }
  }

  .drawer-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 18px 20px;
    border-bottom: 1px solid var(--border);
  }

  .drawer-head h2 {
    margin: 0;
    font-size: 17px;
  }

  .drawer-foot {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: auto;
    padding: 16px 20px;
    border-top: 1px solid var(--border);
    background: var(--surface);
  }

  .settings-group h3 {
    margin: 0 0 12px;
    color: var(--muted);
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
  }

  .field {
    display: grid;
    gap: 6px;
    font-size: 13px;
  }

  .field input {
    width: 100%;
    padding: 9px 11px;
    border: 1px solid var(--border-strong);
    border-radius: 9px;
    background: var(--surface);
    color: var(--text);
    outline: none;
    transition:
      border-color 0.16s ease,
      box-shadow 0.16s ease;
  }

  .field input:focus {
    border-color: var(--primary);
    box-shadow: var(--ring);
  }

  .hint,
  .muted {
    margin: 8px 0 0;
    color: var(--muted);
    font-size: 12px;
    line-height: 1.6;
  }

  .toggle-row,
  .field-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 0;
    border-bottom: 1px dashed var(--border);
    font-size: 13px;
  }

  .toggle-row:last-child,
  .field-row:last-child {
    border-bottom: 0;
  }

  .toggle-row input[type="checkbox"] {
    position: relative;
    width: 38px;
    height: 22px;
    flex: 0 0 auto;
    margin: 0;
    border: 1px solid var(--border-strong);
    border-radius: 999px;
    background: var(--surface-3);
    appearance: none;
    outline: none;
    cursor: pointer;
    transition:
      background 0.18s ease,
      border-color 0.18s ease;
  }

  .toggle-row input[type="checkbox"]::after {
    content: "";
    position: absolute;
    top: 2px;
    left: 2px;
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: #fff;
    box-shadow: 0 1px 3px rgba(16, 24, 40, 0.28);
    transition: transform 0.18s ease;
  }

  .toggle-row input[type="checkbox"]:checked {
    border-color: var(--primary);
    background: var(--primary);
  }

  .toggle-row input[type="checkbox"]:checked::after {
    transform: translateX(16px);
  }

  .toggle-row input[type="checkbox"]:focus-visible {
    box-shadow: var(--ring);
  }

  .field-row input[type="number"] {
    width: 68px;
    padding: 6px 9px;
    border: 1px solid var(--border-strong);
    border-radius: 8px;
    background: var(--surface);
    color: var(--text);
  }

  .skip-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto auto;
    gap: 8px;
    align-items: center;
    padding: 7px 0;
    border-bottom: 1px dashed var(--border);
    font-size: 13px;
  }

  .skip-row:last-child {
    border-bottom: 0;
  }

  .about-grid {
    display: grid;
    grid-template-columns: 84px minmax(0, 1fr);
    gap: 6px 12px;
    margin-bottom: 14px;
    font-size: 13px;
  }

  .about-grid span:nth-child(odd) {
    color: var(--muted);
  }

  .about-grid span:nth-child(even) {
    overflow: hidden;
    text-overflow: ellipsis;
  }

  @media (prefers-color-scheme: dark) {
    .welcome-card {
      background:
        radial-gradient(560px 320px at 92% 10%, rgba(52, 211, 153, 0.16), transparent 66%),
        radial-gradient(420px 280px at 8% 100%, rgba(6, 95, 70, 0.1), transparent 66%),
        var(--surface);
    }

    .float-chip,
    .trust-list li,
    .sub-chip {
      background: color-mix(in srgb, var(--surface) 88%, transparent);
    }
  }

  @media (max-width: 760px) {
    main {
      padding: 18px 14px 24px;
    }

    .topbar {
      align-items: flex-start;
      flex-direction: column;
    }

    .top-actions {
      width: 100%;
    }

    .top-actions .btn {
      flex: 1;
    }

    .welcome-card {
      grid-template-columns: 1fr;
      gap: 16px;
      margin: 24px auto;
      padding: 30px 22px;
      border-radius: 20px;
      text-align: left;
    }

    .hero-visual {
      display: none;
    }

    .welcome-card h2 {
      font-size: 27px;
    }

    .trust-list {
      margin-top: 20px;
    }

    .settings-grid {
      grid-template-columns: 1fr;
      padding: 16px 16px 20px;
    }

    .page-head {
      padding: 20px 16px 4px;
    }

    .page-foot {
      padding: 14px 16px;
    }

    .about-hero {
      padding: 8px 16px 16px;
    }

    .about-grid.wide {
      grid-template-columns: 110px minmax(0, 1fr);
      padding: 0 16px 16px;
    }

    .security-note {
      margin: 0 16px 16px;
    }

    .drawer-backdrop {
      padding: 10px;
    }

    .app-row {
      grid-template-columns: 36px minmax(0, 1fr);
    }

    .app-actions {
      grid-column: 2;
      justify-content: flex-start;
    }

    .compact-row {
      grid-template-columns: auto minmax(0, 1fr) auto;
    }

    .compact-row .link-btn {
      grid-column: 2 / -1;
      justify-self: start;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .spinner,
    .checking-line,
    .progress-track.indeterminate .progress-bar,
    .modal {
      animation: none;
    }

    .progress-bar,
    .chevron {
      transition: none;
    }
  }
  .browse-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
  }

  .catalog-pill {
    flex: 0 0 auto;
    margin-top: 4px;
    padding: 4px 11px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface-2);
    color: var(--muted);
    font-size: 11.5px;
    font-weight: 600;
  }

  .browse-toolbar {
    display: flex;
    gap: 10px;
    padding: 18px 28px 0;
  }

  .search-box {
    position: relative;
    display: flex;
    align-items: center;
    flex: 1;
    min-width: 0;
  }

  .search-box svg {
    position: absolute;
    left: 12px;
    width: 17px;
    height: 17px;
    color: var(--muted);
    pointer-events: none;
  }

  .search-box input {
    width: 100%;
    padding: 10px 13px 10px 37px;
    border: 1px solid var(--border-strong);
    border-radius: 11px;
    background: var(--surface-2);
    color: var(--text);
    outline: none;
    transition:
      border-color 0.16s ease,
      box-shadow 0.16s ease,
      background 0.16s ease;
  }

  .search-box input:focus {
    border-color: var(--primary);
    background: var(--surface);
    box-shadow: var(--ring);
  }

  .browse-result-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 18px 28px 10px;
    color: var(--muted);
    font-size: 12px;
  }

  .browse-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
    gap: 12px;
    margin: 0;
    padding: 0 28px 28px;
    list-style: none;
  }

  .browse-card {
    display: flex;
    flex-direction: column;
    gap: 5px;
    padding: 14px;
    border: 1px solid var(--border);
    border-radius: 14px;
    background: var(--surface);
    box-shadow: 0 1px 2px rgba(16, 24, 40, 0.03);
    transition:
      border-color 0.16s ease,
      box-shadow 0.16s ease,
      transform 0.16s ease;
  }

  .browse-card:hover {
    border-color: var(--border-strong);
    box-shadow: var(--shadow-sm);
    transform: translateY(-1px);
  }

  .browse-card-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 10px;
    margin-bottom: 4px;
  }

  .browse-status {
    padding: 2px 8px;
    border-radius: 999px;
    background: var(--surface-3);
    color: var(--muted);
    font-size: 10.5px;
    font-weight: 600;
  }

  .browse-status.active {
    background: var(--success-soft);
    color: var(--success);
  }

  .browse-name {
    overflow: hidden;
    font-size: 13.5px;
    font-weight: 650;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .browse-key {
    overflow: hidden;
    color: var(--muted);
    font-family: "Cascadia Code", Consolas, monospace;
    font-size: 11px;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .browse-meta {
    display: flex;
    flex-direction: column;
    gap: 1px;
    margin-top: 2px;
    color: var(--muted);
    font-size: 11.5px;
  }

  .browse-alias {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .browse-links {
    display: flex;
    gap: 8px;
    margin-top: 6px;
    padding-top: 8px;
    border-top: 1px dashed var(--border);
  }

  .browse-empty {
    display: grid;
    justify-items: center;
    gap: 7px;
    margin: 20px 28px 28px;
    padding: 40px 24px;
    border: 1px dashed var(--border-strong);
    border-radius: 16px;
    background: var(--surface-2);
    color: var(--muted);
    text-align: center;
  }

  .browse-empty-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 44px;
    height: 44px;
    margin-bottom: 2px;
    border-radius: 13px;
    background: var(--primary-soft);
    color: var(--primary);
  }

  .browse-empty-icon svg {
    width: 22px;
    height: 22px;
  }

  .browse-empty strong {
    color: var(--text);
    font-size: 14.5px;
  }

  .browse-empty p {
    max-width: 420px;
    margin: 0 0 8px;
    font-size: 12.5px;
    line-height: 1.65;
  }

  .browse-loading {
    margin: 20px 28px 28px;
  }

  @media (max-width: 760px) {
    .browse-page .page-head,
    .browse-toolbar,
    .browse-result-meta {
      padding-left: 16px;
      padding-right: 16px;
    }

    .browse-grid {
      grid-template-columns: 1fr;
      padding: 0 16px 20px;
    }

    .browse-empty,
    .browse-loading {
      margin: 16px;
    }

    .browse-head {
      flex-direction: column;
    }

    .browse-toolbar {
      flex-wrap: wrap;
    }

    .browse-toolbar .btn {
      width: 100%;
    }
  }

  /* 2026 green refresh */
  :global(::selection) {
    background: color-mix(in srgb, var(--primary) 22%, transparent);
  }

  :global(button:focus-visible),
  :global(a:focus-visible),
  :global(input:focus-visible),
  :global(select:focus-visible),
  :global(summary:focus-visible) {
    outline: 2px solid var(--primary);
    outline-offset: 2px;
  }

  main {
    max-width: 1180px;
    padding: 24px 28px 40px;
  }

  .topbar {
    padding: 14px 16px;
    border: 1px solid color-mix(in srgb, var(--border) 92%, transparent);
    border-radius: 22px;
    background: color-mix(in srgb, var(--surface) 88%, transparent);
    box-shadow: var(--shadow-sm);
    backdrop-filter: blur(14px);
  }

  .brand {
    gap: 14px;
  }

  .brand-mark {
    width: 44px;
    height: 44px;
    border-radius: 14px;
    background: linear-gradient(145deg, #34d399 0%, #10b981 52%, #047857 100%);
  }

  .brand-eyebrow {
    letter-spacing: 0.18em;
  }

  h1 {
    font-size: 19px;
    letter-spacing: -0.025em;
  }

  .sub-chip {
    border-color: color-mix(in srgb, var(--border) 85%, var(--primary-soft));
    background: var(--surface-2);
  }

  .top-actions {
    gap: 6px;
    padding: 4px;
    border: 1px solid var(--border);
    border-radius: 14px;
    background: var(--surface-2);
  }

  .top-actions .btn {
    border-radius: 10px;
    box-shadow: none;
  }

  .top-actions .btn-ghost {
    border-color: transparent;
    background: transparent;
    box-shadow: none;
  }

  .top-actions .btn-ghost:hover:not(:disabled) {
    border-color: var(--border);
    background: var(--surface);
    color: var(--primary-deep);
  }

  .btn {
    border-radius: 11px;
    padding: 9px 15px;
    font-weight: 650;
  }

  .btn-secondary {
    background: var(--surface);
    border-color: var(--border);
  }

  .btn-secondary:hover:not(:disabled) {
    border-color: color-mix(in srgb, var(--primary) 35%, var(--border));
    background: var(--primary-soft);
    color: var(--primary-deep);
  }

  .btn-ghost {
    border-color: var(--border);
    background: var(--surface-2);
  }

  .btn-ghost:hover:not(:disabled) {
    border-color: color-mix(in srgb, var(--primary) 30%, var(--border));
    background: var(--primary-soft);
    color: var(--primary-deep);
  }

  .welcome-card {
    max-width: 1000px;
    margin: 36px auto 28px;
    padding: 50px 48px;
    border-radius: 28px;
    border-color: color-mix(in srgb, var(--border) 82%, var(--primary-soft));
    box-shadow: 0 30px 70px -42px rgba(6, 95, 70, 0.42);
  }

  .welcome-card h2 {
    font-size: clamp(32px, 3.4vw, 44px);
    line-height: 1.12;
    letter-spacing: -0.04em;
  }

  .welcome-card p {
    font-size: 14px;
    line-height: 1.8;
  }

  .hero-badge {
    padding: 6px 12px;
    border-color: #bfe6d5;
    font-size: 11.5px;
  }

  .hero-actions .btn-primary {
    padding: 12px 20px;
    font-size: 14px;
  }

  .trust-list li {
    padding: 6px 11px 6px 7px;
    border-color: var(--border);
    background: var(--surface-2);
  }

  .hero-visual {
    min-height: 280px;
  }

  .loading-card {
    padding: 46px 36px;
    border-radius: 26px;
  }

  .summary-strip {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px;
    margin-bottom: 16px;
  }

  .summary-chip {
    position: relative;
    display: grid;
    grid-template-columns: auto 1fr;
    grid-template-areas:
      "dot label"
      "dot value";
    align-items: center;
    column-gap: 11px;
    padding: 15px 16px 15px 18px;
    overflow: hidden;
    border: 1px solid var(--border);
    border-radius: 16px;
    background: var(--surface);
    box-shadow: var(--shadow-sm);
  }

  .summary-chip::before {
    content: "";
    position: absolute;
    inset: 0 auto 0 0;
    width: 4px;
    background: var(--primary);
  }

  .summary-dot {
    grid-area: dot;
    width: 9px;
    height: 9px;
  }

  .summary-label {
    grid-area: label;
    font-size: 11.5px;
    font-weight: 600;
  }

  .summary-chip strong {
    grid-area: value;
    font-size: 24px;
    line-height: 1.1;
    letter-spacing: -0.03em;
  }

  .tone-blue::before {
    background: var(--primary);
  }

  .tone-green::before {
    background: var(--success);
  }

  .tone-amber::before {
    background: var(--warn);
  }

  .tone-gray::before {
    background: var(--muted);
  }

  .summary-meta {
    grid-column: 1 / -1;
    margin-left: 0;
    padding: 2px 4px 0;
  }

  .group {
    margin-bottom: 14px;
    border-radius: 20px;
    border-color: var(--border);
    box-shadow: var(--shadow-sm);
  }

  .group > summary {
    padding: 16px 18px;
  }

  .group-title {
    font-size: 14.5px;
    letter-spacing: -0.01em;
  }

  .count {
    min-width: 24px;
    padding: 2px 8px;
    background: var(--surface-3);
    color: var(--text-soft);
    font-weight: 650;
  }

  .app-row {
    grid-template-columns: 44px minmax(0, 1fr) auto;
    gap: 15px;
    padding: 16px 18px;
    transition: background 0.16s ease;
  }

  .app-row:hover {
    background: color-mix(in srgb, var(--primary-soft) 46%, var(--surface));
  }

  .app-title strong {
    font-size: 15px;
    letter-spacing: -0.01em;
  }

  .version-line {
    margin-top: 8px;
  }

  .version.latest {
    color: var(--primary-deep);
  }

  .tag {
    border-color: transparent;
    background: var(--surface-3);
    color: var(--text-soft);
  }

  .tag.ok {
    background: var(--success-soft);
    color: var(--success);
  }

  .tag.warn {
    background: var(--warn-soft);
    color: var(--warn);
  }

  .page-card {
    max-width: 1000px;
    border-radius: 24px;
    box-shadow: var(--shadow);
  }

  .page-head {
    padding: 28px 30px 8px;
  }

  .page-kicker {
    letter-spacing: 0.18em;
  }

  .page-head h2 {
    font-size: 25px;
    letter-spacing: -0.03em;
  }

  .settings-grid {
    gap: 16px;
    padding: 22px 30px 30px;
  }

  .settings-group {
    border-radius: 16px;
    border-color: var(--border);
    background: var(--surface-2);
  }

  .page-foot {
    padding: 16px 30px;
  }

  .browse-toolbar {
    padding: 20px 30px 0;
  }

  .search-box input {
    border-radius: 12px;
    background: var(--surface-2);
  }

  .browse-result-meta {
    padding: 18px 30px 10px;
  }

  .browse-grid {
    gap: 14px;
    padding: 0 30px 30px;
  }

  .browse-card {
    border-radius: 16px;
  }

  .browse-card:hover {
    border-color: color-mix(in srgb, var(--primary) 40%, var(--border));
  }

  .browse-empty {
    border-radius: 18px;
    background: var(--surface-2);
  }

  .browse-empty-icon {
    background: var(--primary-soft);
    color: var(--primary);
  }

  .modal {
    border-radius: 20px;
  }

  .drawer-backdrop {
    background: rgba(4, 20, 15, 0.52);
    backdrop-filter: blur(3px);
  }

  .drawer-head {
    padding: 20px 22px;
  }

  .drawer-foot {
    padding: 16px 22px;
  }

  @media (prefers-color-scheme: dark) {
    .btn-primary {
      background: linear-gradient(135deg, #7ff0c6 0%, var(--primary) 55%, var(--primary-deep) 100%);
      color: var(--on-primary);
      box-shadow: 0 12px 24px -16px rgba(52, 211, 153, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.25);
    }
  }

  @media (max-width: 900px) {
    .summary-strip {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }

  @media (max-width: 760px) {
    main {
      padding: 18px 14px 28px;
    }

    .topbar {
      padding: 12px;
      border-radius: 18px;
    }

    .welcome-card {
      padding: 32px 22px;
      border-radius: 22px;
    }

    .page-head,
    .browse-result-meta {
      padding-left: 18px;
      padding-right: 18px;
    }

    .settings-grid,
    .browse-toolbar,
    .browse-grid,
    .page-foot {
      padding-left: 18px;
      padding-right: 18px;
    }

    .app-row {
      padding: 14px;
    }
  }
</style>
