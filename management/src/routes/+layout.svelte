<script lang="ts">
  import { afterNavigate, goto } from "$app/navigation";
  import { base } from "$app/paths";
  import { page } from "$app/state";
  import { ApiError, getSession, logout } from "$lib/api";
  import "../app.css";

  let { children } = $props();

  const LOGIN_PATH = `${base}/login`;

  type NavItem = { label: string; href: string; paths: string[] };

  const navGroups: { label: string; items: NavItem[] }[] = [
    {
      label: "总览",
      items: [
        {
          label: "仪表盘",
          href: `${base}/`,
          paths: [
            "M3.5 10.5 12 3l8.5 7.5",
            "M5.5 9.5V21h13V9.5",
            "M9.5 21v-6h5v6",
          ],
        },
        {
          label: "收录",
          href: `${base}/apps`,
          paths: [
            "M4 7.5 12 3l8 4.5v9L12 21l-8-4.5v-9Z",
            "M4 7.5 12 12l8-4.5",
            "M12 12v9",
          ],
        },
        {
          label: "AI 分析",
          href: `${base}/analyses`,
          paths: [
            "M12 3v4M12 17v4M3 12h4M17 12h4",
            "M6.3 6.3l2.5 2.5M15.2 15.2l2.5 2.5M17.7 6.3l-2.5 2.5M8.8 15.2l-2.5 2.5",
            "M12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5Z",
          ],
        },
      ],
    },
    {
      label: "内容运营",
      items: [
        {
          label: "关键词研究",
          href: `${base}/keyword-research`,
          paths: [
            "M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13Z",
            "M15.2 15.2 21 21",
            "M8 8.2h5M8 11.2h3.5",
          ],
        },
        {
          label: "用户提交",
          href: `${base}/site-requests`,
          paths: [
            "M4 5h16v12H9l-5 4V5Z",
            "M8 9h8M8 12.5h5",
          ],
        },
        {
          label: "任务",
          href: `${base}/jobs`,
          paths: [
            "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z",
            "M12 7v5l3.2 2",
          ],
        },
        {
          label: "发布",
          href: `${base}/publish`,
          paths: [
            "M12 16V4",
            "m7 9 5-5 5 5",
            "M5 16v3h14v-3",
          ],
        },
      ],
    },
    {
      label: "系统",
      items: [
        {
          label: "过滤名单",
          href: `${base}/filter`,
          paths: [
            "M4 5h16l-6 7v5l-4 2v-7L4 5Z",
          ],
        },
        {
          label: "维护",
          href: `${base}/maintenance`,
          paths: [
            "M14.5 6.5a4 4 0 0 0-5.4 4.9L3.5 17l3 3 5.6-5.6a4 4 0 0 0 4.9-5.4l-2.2 2.2-2.8-2.8 2.5-2.4Z",
          ],
        },
        {
          label: "设置",
          href: `${base}/settings`,
          paths: [
            "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z",
            "M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2.8 2.8-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6v.2h-4V21a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9A1.7 1.7 0 0 0 3 14H2.8v-4H3a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9L4.2 7 7 4.2l.1.1a1.7 1.7 0 0 0 1.9.3A1.7 1.7 0 0 0 10 3V2.8h4V3a1.7 1.7 0 0 0 1 1.6 1.7 1.7 0 0 0 1.9-.3l.1-.1L19.8 7l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.6 1h.2v4H21a1.7 1.7 0 0 0-1.6 1Z",
          ],
        },
        {
          label: "审计",
          href: `${base}/audit`,
          paths: [
            "M6 3h9l4 4v14H6V3Z",
            "M14 3v5h5",
            "M9 12h6M9 15.5h6M9 8.5h2",
          ],
        },
      ],
    },
  ];

  let ready = $state(false);
  let loggingOut = $state(false);
  let navOpen = $state(false);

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
    navOpen = false;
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

<svelte:window
  onkeydown={(event) => {
    if (event.key === "Escape" && navOpen) navOpen = false;
  }}
/>

{#if isLogin}
  {@render children()}
{:else if ready}
  <div class="shell">
    <div class="mobile-bar">
      <div class="mobile-brand">
        <span class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path d="M12 3l7 3.5v5.2c0 4.3-3 7.7-7 9.3-4-1.6-7-5-7-9.3V6.5L12 3z" fill="currentColor" />
            <path d="m8.2 11.4 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
            <path d="m8.2 15.2 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </span>
        <span class="mobile-title">管理台</span>
      </div>
      <button
        class="menu-btn"
        type="button"
        aria-label={navOpen ? "关闭导航" : "打开导航"}
        aria-expanded={navOpen}
        aria-controls="sidebar"
        onclick={() => (navOpen = !navOpen)}
      >
        {#if navOpen}
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path d="M6 6l12 12M18 6 6 18" />
          </svg>
        {:else}
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path d="M4 7h16M4 12h16M4 17h16" />
          </svg>
        {/if}
      </button>
    </div>

    {#if navOpen}
      <button
        class="nav-scrim"
        type="button"
        aria-label="关闭导航"
        onclick={() => (navOpen = false)}
      ></button>
    {/if}

    <aside id="sidebar" class="sidebar" class:open={navOpen}>
      <a class="brand" href={`${base}/`}>
        <span class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path d="M12 3l7 3.5v5.2c0 4.3-3 7.7-7 9.3-4-1.6-7-5-7-9.3V6.5L12 3z" fill="currentColor" />
            <path d="m8.2 11.4 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
            <path d="m8.2 15.2 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </span>
        <span class="brand-copy">
          <span class="brand-eyebrow">WINAPP</span>
          <span class="brand-name">管理台</span>
        </span>
      </a>

      <nav aria-label="主导航">
        {#each navGroups as group}
          <div class="nav-group">
            <p class="nav-label">{group.label}</p>
            {#each group.items as item}
              <a
                class="nav-link"
                class:active={isActive(item.href)}
                href={item.href}
                aria-current={isActive(item.href) ? "page" : undefined}
              >
                <span class="nav-icon" aria-hidden="true">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
                    {#each item.paths as path}
                      <path d={path} />
                    {/each}
                  </svg>
                </span>
                <span>{item.label}</span>
              </a>
            {/each}
          </div>
        {/each}
      </nav>

      <footer class="sidebar-foot">
        <div class="session">
          <span class="session-dot" aria-hidden="true"></span>
          <span class="session-copy">
            <strong>管理会话</strong>
            <span>密码验证通过</span>
          </span>
        </div>
        <button
          class="logout"
          type="button"
          onclick={handleLogout}
          disabled={loggingOut}
          aria-label="退出登录"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
            <path d="M15 5H6v14h9" />
            <path d="M13 12h8M18 9l3 3-3 3" />
          </svg>
          <span>{loggingOut ? "退出中…" : "退出登录"}</span>
        </button>
      </footer>
    </aside>

    <main class="content">
      <div class="content-inner">
        {@render children()}
      </div>
    </main>
  </div>
{:else}
  <div class="boot" role="status">
    <span class="boot-mark" aria-hidden="true"></span>
    <span>正在载入管理台…</span>
  </div>
{/if}

<style>
  .shell {
    display: flex;
    min-height: 100vh;
  }

  .sidebar {
    position: sticky;
    top: 0;
    display: flex;
    flex-direction: column;
    width: 252px;
    height: 100vh;
    flex: 0 0 252px;
    padding: 22px 14px 16px;
    overflow-y: auto;
    background:
      radial-gradient(420px 220px at 20% -8%, rgba(37, 99, 235, 0.36), transparent 70%),
      linear-gradient(180deg, var(--sidebar) 0%, var(--sidebar-2) 58%, #0a1120 100%);
    color: var(--sidebar-text);
    box-shadow: inset -1px 0 0 rgba(255, 255, 255, 0.04);
    z-index: 40;
  }

  .brand {
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 0 8px 22px;
    color: #fff;
    text-decoration: none;
  }

  .brand:hover {
    color: #fff;
  }

  .brand-mark {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 38px;
    height: 38px;
    flex: 0 0 auto;
    border-radius: 12px;
    background: linear-gradient(140deg, #34d399, #10b981 58%, #047857);
    box-shadow:
      0 8px 20px -8px rgba(16, 185, 129, 0.65),
      inset 0 1px 0 rgba(255, 255, 255, 0.35);
    color: #fff;
  }

  .brand-mark svg {
    width: 21px;
    height: 21px;
  }

  .brand-copy {
    display: flex;
    flex-direction: column;
    line-height: 1.2;
  }

  .brand-eyebrow {
    color: #7e93b5;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.18em;
  }

  .brand-name {
    color: #fff;
    font-size: 16px;
    font-weight: 650;
    letter-spacing: 0.01em;
  }

  nav {
    display: flex;
    flex-direction: column;
    gap: 18px;
    flex: 1;
  }

  .nav-group {
    display: flex;
    flex-direction: column;
    gap: 3px;
  }

  .nav-label {
    margin: 0;
    padding: 0 12px 6px;
    color: #64789a;
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.12em;
  }

  .nav-link {
    position: relative;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 9px 12px;
    border-radius: 10px;
    color: var(--sidebar-text);
    font-size: 13.5px;
    font-weight: 500;
    text-decoration: none;
    transition:
      background 0.16s ease,
      color 0.16s ease,
      box-shadow 0.16s ease;
  }

  .nav-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 18px;
    height: 18px;
    flex: 0 0 auto;
    color: #7e93b5;
    transition: color 0.16s ease;
  }

  .nav-icon svg {
    width: 18px;
    height: 18px;
  }

  .nav-link:hover {
    background: rgba(255, 255, 255, 0.06);
    color: #fff;
  }

  .nav-link:hover .nav-icon {
    color: #c9d8ee;
  }

  .nav-link.active {
    background: linear-gradient(90deg, rgba(59, 130, 246, 0.28), rgba(59, 130, 246, 0.1));
    box-shadow:
      inset 0 0 0 1px rgba(96, 165, 250, 0.28),
      0 8px 18px -14px rgba(59, 130, 246, 0.9);
    color: #fff;
    font-weight: 600;
  }

  .nav-link.active::before {
    content: "";
    position: absolute;
    left: -14px;
    top: 9px;
    bottom: 9px;
    width: 3px;
    border-radius: 0 3px 3px 0;
    background: #60a5fa;
    box-shadow: 0 0 12px rgba(96, 165, 250, 0.9);
  }

  .nav-link.active .nav-icon {
    color: #93c5fd;
  }

  .sidebar-foot {
    display: grid;
    gap: 10px;
    margin-top: 18px;
    padding-top: 14px;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
  }

  .session {
    display: flex;
    align-items: center;
    gap: 9px;
    padding: 4px 10px;
  }

  .session-dot {
    width: 8px;
    height: 8px;
    flex: 0 0 auto;
    border-radius: 50%;
    background: #34d399;
    box-shadow: 0 0 0 3px rgba(52, 211, 153, 0.15);
  }

  .session-copy {
    display: flex;
    flex-direction: column;
    line-height: 1.35;
  }

  .session-copy strong {
    color: #dbe6f5;
    font-size: 12px;
    font-weight: 600;
  }

  .session-copy span {
    color: #7186a6;
    font-size: 11px;
  }

  .logout {
    display: flex;
    align-items: center;
    gap: 9px;
    width: 100%;
    padding: 9px 12px;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 10px;
    background: rgba(255, 255, 255, 0.03);
    color: var(--sidebar-text);
    font-size: 13px;
    text-align: left;
  }

  .logout svg {
    width: 17px;
    height: 17px;
    flex: 0 0 auto;
  }

  .logout:hover:not(:disabled) {
    border-color: rgba(248, 113, 113, 0.4);
    background: rgba(248, 113, 113, 0.1);
    color: #fecaca;
  }

  .logout:disabled {
    opacity: 0.6;
  }

  .content {
    flex: 1;
    min-width: 0;
    padding: 32px 36px 48px;
  }

  .content-inner {
    width: 100%;
    max-width: 1280px;
    margin: 0 auto;
    animation: content-in 0.28s ease-out both;
  }

  @keyframes content-in {
    from {
      opacity: 0;
      transform: translateY(6px);
    }
    to {
      opacity: 1;
      transform: translateY(0);
    }
  }

  .mobile-bar {
    display: none;
  }

  .nav-scrim {
    display: none;
  }

  .boot {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 10px;
    min-height: 100vh;
    color: var(--muted);
    font-size: 13px;
  }

  .boot-mark {
    width: 16px;
    height: 16px;
    border: 2px solid var(--accent);
    border-right-color: transparent;
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
  }

  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }

  @media (max-width: 900px) {
    .shell {
      flex-direction: column;
    }

    .mobile-bar {
      position: sticky;
      top: 0;
      z-index: 45;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 10px 14px;
      border-bottom: 1px solid var(--border);
      background: rgba(255, 255, 255, 0.86);
      backdrop-filter: blur(12px);
    }

    .mobile-brand {
      display: flex;
      align-items: center;
      gap: 9px;
    }

    .mobile-brand .brand-mark {
      width: 30px;
      height: 30px;
      border-radius: 9px;
    }

    .mobile-brand .brand-mark svg {
      width: 17px;
      height: 17px;
    }

    .mobile-title {
      font-size: 14px;
      font-weight: 650;
    }

    .menu-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 36px;
      height: 36px;
      padding: 0;
      border: 1px solid var(--border);
      border-radius: 10px;
      background: var(--surface);
      color: var(--text);
    }

    .menu-btn svg {
      width: 19px;
      height: 19px;
    }

    .sidebar {
      position: fixed;
      inset: 0 auto 0 0;
      width: min(288px, 86vw);
      height: 100vh;
      transform: translateX(-102%);
      transition: transform 0.22s ease;
      box-shadow: 24px 0 60px -30px rgba(2, 8, 23, 0.6);
    }

    .sidebar.open {
      transform: translateX(0);
    }

    .nav-scrim {
      position: fixed;
      inset: 0;
      z-index: 39;
      display: block;
      border: 0;
      background: rgba(8, 15, 30, 0.45);
      backdrop-filter: blur(2px);
    }

    .content {
      padding: 20px 16px 36px;
    }
  }

  @media (max-width: 560px) {
    .content {
      padding: 16px 12px 30px;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .content-inner {
      animation: none;
    }

    .sidebar {
      transition: none;
    }
  }
</style>
