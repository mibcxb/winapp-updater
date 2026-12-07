<script lang="ts">
  import { afterNavigate, goto } from "$app/navigation";
  import { base } from "$app/paths";
  import { page } from "$app/state";
  import { ApiError, getSession, logout } from "$lib/api";
  import "../app.css";

  let { children } = $props();

  const LOGIN_PATH = `${base}/login`;

  const navItems = [
    { label: "仪表盘", href: `${base}/` },
    { label: "收录", href: `${base}/apps` },
    { label: "AI 分析", href: `${base}/analyses` },
    { label: "关键词研究", href: `${base}/keyword-research` },
    { label: "用户提交", href: `${base}/site-requests` },
    { label: "任务", href: `${base}/jobs` },
    { label: "发布", href: `${base}/publish` },
    { label: "维护", href: `${base}/maintenance` },
    { label: "设置", href: `${base}/settings` },
    { label: "审计", href: `${base}/audit` },
  ];

  let ready = $state(false);
  let loggingOut = $state(false);

  const isLogin = $derived(
    page.url.pathname === LOGIN_PATH ||
      page.url.pathname === `${LOGIN_PATH}/`,
  );

  function isActive(href: string): boolean {
    const path = page.url.pathname;
    if (href === `${base}/`) {
      return path === href || path === base;
    }
    return path === href || path.startsWith(`${href}/`);
  }

  async function ensureSession() {
    // The login route is exempt from the auth gate.
    if (isLogin) {
      ready = true;
      return;
    }

    try {
      await getSession();
      ready = true;
    } catch (err) {
      ready = false;
      // api() already owns the redirect for 401 responses.
      if (err instanceof ApiError && err.status === 401) return;
      await goto(LOGIN_PATH);
    }
  }

  // The root layout survives client-side navigation, so re-check the session
  // after every navigation — including the post-login redirect back to "/".
  afterNavigate(() => {
    void ensureSession();
  });

  async function handleLogout() {
    loggingOut = true;
    try {
      await logout();
    } catch {
      // The session may already be gone; navigate to the login page anyway.
    } finally {
      loggingOut = false;
      await goto(LOGIN_PATH);
    }
  }
</script>

{#if isLogin}
  {@render children()}
{:else if ready}
  <div class="shell">
    <aside class="sidebar">
      <div class="brand">
        <span class="brand-mark">M</span>
        <span class="brand-name">管理台</span>
      </div>
      <nav>
        {#each navItems as item}
          <a
            class="nav-link"
            class:active={isActive(item.href)}
            href={item.href}
          >
            {item.label}
          </a>
        {/each}
      </nav>
      <button
        class="logout"
        type="button"
        onclick={handleLogout}
        disabled={loggingOut}
      >
        {loggingOut ? "正在退出…" : "退出登录"}
      </button>
    </aside>
    <main class="content">
      {@render children()}
    </main>
  </div>
{:else}
  <div class="boot">正在加载…</div>
{/if}

<style>
  .shell {
    display: flex;
    min-height: 100vh;
  }

  .sidebar {
    display: flex;
    flex-direction: column;
    width: 200px;
    flex: 0 0 200px;
    padding: 20px 12px;
    background: var(--sidebar);
    color: var(--sidebar-text);
  }

  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 0 10px 22px;
  }

  .brand-mark {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 30px;
    height: 30px;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    font-weight: 700;
  }

  .brand-name {
    color: #fff;
    font-size: 16px;
    font-weight: 600;
  }

  nav {
    display: flex;
    flex-direction: column;
    gap: 4px;
    flex: 1;
  }

  .nav-link {
    padding: 9px 12px;
    border-radius: 8px;
    color: var(--sidebar-text);
    text-decoration: none;
    transition: background 0.15s ease, color 0.15s ease;
  }

  .nav-link:hover {
    background: var(--sidebar-active);
    color: #fff;
  }

  .nav-link.active {
    background: var(--accent);
    color: #fff;
  }

  .logout {
    margin-top: 16px;
    padding: 9px 12px;
    border: 1px solid #3a4b60;
    border-radius: 8px;
    background: transparent;
    color: var(--sidebar-text);
    transition: background 0.15s ease, color 0.15s ease;
  }

  .logout:hover:not(:disabled) {
    background: var(--sidebar-active);
    color: #fff;
  }

  .logout:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .content {
    flex: 1;
    min-width: 0;
    padding: 28px 32px;
  }

  .boot {
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 100vh;
    color: var(--muted);
  }

  @media (max-width: 760px) {
    .shell {
      flex-direction: column;
    }

    .sidebar {
      width: 100%;
      flex: none;
      padding: 12px;
    }

    .brand {
      padding-bottom: 10px;
    }

    nav {
      flex-direction: row;
      flex-wrap: wrap;
    }

    .logout {
      margin-top: 10px;
    }

    .content {
      padding: 20px 16px;
    }
  }
</style>
