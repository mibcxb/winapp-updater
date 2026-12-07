<script lang="ts">
  import { goto } from "$app/navigation";
  import { base } from "$app/paths";
  import { login } from "$lib/api";

  let password = $state("");
  let error = $state("");
  let busy = $state(false);
  let showPassword = $state(false);

  async function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (busy) return;
    busy = true;
    error = "";
    try {
      await login(password);
      await goto(`${base}/`);
    } catch (err) {
      error = err instanceof Error ? err.message : "登录失败";
    } finally {
      busy = false;
    }
  }
</script>

<svelte:head>
  <title>登录 · 管理台</title>
</svelte:head>

<div class="page">
  <section class="intro" aria-label="管理台简介">
    <div class="intro-top">
      <span class="brand-mark" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
          <path d="M12 3l7 3.5v5.2c0 4.3-3 7.7-7 9.3-4-1.6-7-5-7-9.3V6.5L12 3z" fill="currentColor" />
          <path d="m8.2 11.4 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
          <path d="m8.2 15.2 3.8-3.8 3.8 3.8" stroke="#047857" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </span>
      <div>
        <span class="brand-eyebrow">WINAPP UPDATER</span>
        <span class="brand-name">管理台</span>
      </div>
    </div>

    <div class="intro-copy">
      <p class="eyebrow">Operations console</p>
      <h1>收录、发布与运营，<br />收进一个控制台。</h1>
      <p class="lead">
        审核用户提交，跟踪 AI 分析任务，发布签名目录，并管理夜间关键词研究。
        所有变更都会写入审计日志。
      </p>

      <ul class="features">
        <li>
          <span class="feature-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
              <path d="M5 12.5l4 4L19 7" />
            </svg>
          </span>
          <span><strong>签名发布</strong>目录由固定密钥签名，客户端验签后才会采用。</span>
        </li>
        <li>
          <span class="feature-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
              <path d="M5 12.5l4 4L19 7" />
            </svg>
          </span>
          <span><strong>人工复核</strong>AI 结果先进入待审队列，批准后才创建应用。</span>
        </li>
        <li>
          <span class="feature-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
              <path d="M5 12.5l4 4L19 7" />
            </svg>
          </span>
          <span><strong>完整审计</strong>发布、审核、配置变更都有可追溯记录。</span>
        </li>
      </ul>
    </div>

    <p class="intro-foot">仅限授权管理员访问 · 会话通过服务端校验</p>
  </section>

  <section class="panel">
    <form class="card" onsubmit={handleSubmit}>
      <div class="card-head">
        <span class="lock-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <rect x="4.5" y="10" width="15" height="10.5" rx="2.5" />
            <path d="M8 10V7.8a4 4 0 0 1 8 0V10" />
            <path d="M12 14v2.5" />
          </svg>
        </span>
        <h2>登录管理台</h2>
        <p>请输入管理密码以继续。</p>
      </div>

      <div class="field">
        <label for="password">管理密码</label>
        <div class="input-wrap">
          <input
            id="password"
            name="password"
            type={showPassword ? "text" : "password"}
            autocomplete="current-password"
            bind:value={password}
            disabled={busy}
            aria-invalid={error ? "true" : undefined}
            aria-describedby={error ? "login-error" : undefined}
            required
          />
          <button
            class="reveal"
            type="button"
            aria-label={showPassword ? "隐藏密码" : "显示密码"}
            aria-pressed={showPassword}
            onclick={() => (showPassword = !showPassword)}
          >
            {#if showPassword}
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                <path d="M3 3l18 18" />
                <path d="M10.6 10.7a2 2 0 0 0 2.7 2.7" />
                <path d="M9.9 5.2A10.4 10.4 0 0 1 12 5c5 0 8.5 4.4 9.5 7-.3.8-.9 1.8-1.7 2.8M6.4 6.6C4.6 7.9 3.2 9.8 2.5 12c1 2.6 4.5 7 9.5 7 1.3 0 2.4-.3 3.4-.7" />
              </svg>
            {:else}
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                <path d="M2.5 12C3.5 9.4 7 5 12 5s8.5 4.4 9.5 7c-1 2.6-4.5 7-9.5 7s-8.5-4.4-9.5-7Z" />
                <circle cx="12" cy="12" r="2.7" />
              </svg>
            {/if}
          </button>
        </div>
      </div>

      {#if error}
        <p class="error" id="login-error" role="alert">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <circle cx="12" cy="12" r="9" />
            <path d="M12 7.5v5.5M12 16.5h.01" />
          </svg>
          {error}
        </p>
      {/if}

      <button class="submit" type="submit" disabled={busy || password.length === 0}>
        {#if busy}<span class="spinner" aria-hidden="true"></span>{/if}
        {busy ? "正在验证…" : "进入管理台"}
      </button>

      <p class="secure-note">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
          <path d="M12 3l7 3.5v5.2c0 4.3-3 7.7-7 9.3-4-1.6-7-5-7-9.3V6.5L12 3z" />
        </svg>
        密码经 HTTPS 提交，仅用于建立管理会话。
      </p>
    </form>

    <p class="copyright">winapp-updater · management</p>
  </section>
</div>

<style>
  .page {
    display: grid;
    grid-template-columns: minmax(0, 1.08fr) minmax(0, 1fr);
    min-height: 100vh;
  }

  .intro {
    position: relative;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    padding: 46px 54px;
    overflow: hidden;
    background:
      radial-gradient(720px 460px at 12% 0%, rgba(37, 99, 235, 0.45), transparent 66%),
      radial-gradient(620px 480px at 92% 96%, rgba(124, 58, 237, 0.3), transparent 64%),
      linear-gradient(155deg, #0a1324 0%, #0e1b32 52%, #0a1120 100%);
    color: #fff;
  }

  .intro::before {
    content: "";
    position: absolute;
    inset: 0;
    background-image:
      linear-gradient(rgba(148, 180, 230, 0.07) 1px, transparent 1px),
      linear-gradient(90deg, rgba(148, 180, 230, 0.07) 1px, transparent 1px);
    background-size: 44px 44px;
    mask-image: radial-gradient(80% 70% at 30% 20%, #000 20%, transparent 72%);
    pointer-events: none;
  }

  .intro-top,
  .intro-copy,
  .intro-foot {
    position: relative;
  }

  .intro-top {
    display: flex;
    align-items: center;
    gap: 11px;
  }

  .brand-mark {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    border-radius: 13px;
    background: linear-gradient(140deg, #34d399, #10b981 58%, #047857);
    box-shadow:
      0 10px 24px -8px rgba(16, 185, 129, 0.7),
      inset 0 1px 0 rgba(255, 255, 255, 0.35);
  }

  .brand-mark svg {
    width: 22px;
    height: 22px;
  }

  .brand-eyebrow {
    display: block;
    color: #7e93b5;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.18em;
    line-height: 1.3;
  }

  .brand-name {
    display: block;
    font-size: 15px;
    font-weight: 650;
  }

  .intro-copy {
    max-width: 560px;
    margin: 44px 0;
  }

  .eyebrow {
    margin: 0 0 14px;
    color: #93c5fd;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.16em;
    text-transform: uppercase;
  }

  h1 {
    margin: 0;
    font-size: clamp(30px, 3.4vw, 46px);
    font-weight: 700;
    line-height: 1.18;
    letter-spacing: -0.03em;
  }

  .lead {
    max-width: 470px;
    margin: 18px 0 0;
    color: #a8b8cf;
    font-size: 14.5px;
    line-height: 1.8;
  }

  .features {
    display: grid;
    gap: 14px;
    margin: 34px 0 0;
    padding: 0;
    list-style: none;
  }

  .features li {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    color: #9fb1c9;
    font-size: 13px;
    line-height: 1.65;
  }

  .features strong {
    display: block;
    margin-bottom: 1px;
    color: #e6eefb;
    font-size: 13.5px;
    font-weight: 600;
  }

  .feature-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 24px;
    height: 24px;
    flex: 0 0 auto;
    margin-top: 1px;
    border: 1px solid rgba(96, 165, 250, 0.35);
    border-radius: 8px;
    background: rgba(59, 130, 246, 0.15);
    color: #93c5fd;
  }

  .feature-icon svg {
    width: 14px;
    height: 14px;
  }

  .intro-foot {
    margin: 0;
    color: #5f7494;
    font-size: 11.5px;
    letter-spacing: 0.02em;
  }

  .panel {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 20px;
    padding: 40px 28px;
  }

  .card {
    display: flex;
    flex-direction: column;
    width: 100%;
    max-width: 392px;
    padding: 34px 32px 28px;
    border: 1px solid rgba(225, 231, 242, 0.9);
    border-radius: 20px;
    background: rgba(255, 255, 255, 0.92);
    box-shadow:
      0 1px 2px rgba(16, 24, 40, 0.04),
      0 30px 70px -40px rgba(16, 24, 40, 0.35);
    backdrop-filter: blur(10px);
  }

  .card-head {
    margin-bottom: 22px;
  }

  .lock-mark {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 42px;
    height: 42px;
    margin-bottom: 16px;
    border-radius: 13px;
    background: var(--accent-soft);
    color: var(--accent);
  }

  .lock-mark svg {
    width: 21px;
    height: 21px;
  }

  h2 {
    margin: 0;
    font-size: 21px;
    font-weight: 700;
    letter-spacing: -0.02em;
  }

  .card-head p {
    margin: 6px 0 0;
    color: var(--muted);
    font-size: 13px;
  }

  .field {
    display: grid;
    gap: 7px;
  }

  label {
    color: var(--text-soft);
    font-size: 12.5px;
    font-weight: 600;
  }

  .input-wrap {
    position: relative;
    display: flex;
    align-items: center;
  }

  input {
    width: 100%;
    padding: 11px 44px 11px 13px;
    border: 1px solid var(--border-strong);
    border-radius: 11px;
    background: #fbfcff;
    color: var(--text);
    outline: none;
    transition:
      border-color 0.16s ease,
      box-shadow 0.16s ease,
      background 0.16s ease;
  }

  input:hover:not(:disabled) {
    border-color: #b9c6dc;
  }

  input:focus {
    border-color: var(--accent);
    background: #fff;
    box-shadow: var(--focus-ring);
  }

  input[aria-invalid="true"] {
    border-color: #e0a29b;
  }

  .reveal {
    position: absolute;
    right: 6px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 32px;
    height: 32px;
    padding: 0;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--muted);
  }

  .reveal:hover {
    background: var(--surface-2);
    color: var(--text);
  }

  .reveal svg {
    width: 18px;
    height: 18px;
  }

  .error {
    display: flex;
    align-items: flex-start;
    gap: 7px;
    margin: 14px 0 0;
    padding: 9px 11px;
    border: 1px solid #f0c4c0;
    border-radius: 10px;
    background: var(--danger-soft);
    color: var(--danger);
    font-size: 12.5px;
    line-height: 1.55;
  }

  .error svg {
    width: 16px;
    height: 16px;
    flex: 0 0 auto;
    margin-top: 1px;
  }

  .submit {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    width: 100%;
    margin-top: 20px;
    padding: 11px 16px;
    border: 0;
    border-radius: 11px;
    background: linear-gradient(135deg, var(--accent), #4f46e5);
    box-shadow:
      0 10px 22px -12px rgba(37, 99, 235, 0.9),
      inset 0 1px 0 rgba(255, 255, 255, 0.22);
    color: #fff;
    font-size: 14px;
    font-weight: 600;
  }

  .submit:hover:not(:disabled) {
    filter: brightness(1.06);
  }

  .submit:disabled {
    opacity: 0.55;
    box-shadow: none;
  }

  .spinner {
    width: 14px;
    height: 14px;
    border: 2px solid currentColor;
    border-right-color: transparent;
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
  }

  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }

  .secure-note {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    margin: 18px 0 0;
    color: var(--muted);
    font-size: 11.5px;
  }

  .secure-note svg {
    width: 14px;
    height: 14px;
    flex: 0 0 auto;
  }

  .copyright {
    margin: 0;
    color: #98a2b3;
    font-size: 11px;
    letter-spacing: 0.06em;
    text-transform: uppercase;
  }

  @media (max-width: 900px) {
    .page {
      grid-template-columns: 1fr;
    }

    .intro {
      min-height: auto;
      padding: 30px 24px 34px;
    }

    .intro-copy {
      margin: 30px 0 0;
    }

    h1 {
      font-size: 30px;
    }

    .features {
      display: none;
    }

    .intro-foot {
      display: none;
    }

    .panel {
      padding: 28px 18px 40px;
    }

    .card {
      max-width: 440px;
    }
  }

  @media (max-width: 480px) {
    .intro {
      padding: 22px 18px 26px;
    }

    .intro-copy {
      margin-top: 22px;
    }

    h1 {
      font-size: 25px;
    }

    .lead {
      font-size: 13px;
    }

    .card {
      padding: 26px 20px 22px;
      border-radius: 16px;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .spinner {
      animation: none;
    }
  }
</style>
