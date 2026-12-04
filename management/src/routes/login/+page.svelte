<script lang="ts">
  import { goto } from "$app/navigation";
  import { base } from "$app/paths";
  import { login } from "$lib/api";

  let password = $state("");
  let error = $state("");
  let busy = $state(false);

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
  <form class="card" onsubmit={handleSubmit}>
    <h1>管理台登录</h1>
    <p class="hint">请输入管理密码以继续。</p>

    <label for="password">密码</label>
    <input
      id="password"
      name="password"
      type="password"
      autocomplete="current-password"
      bind:value={password}
      disabled={busy}
      required
    />

    {#if error}
      <p class="error" role="alert">{error}</p>
    {/if}

    <button type="submit" disabled={busy || password.length === 0}>
      {busy ? "登录中…" : "登录"}
    </button>
  </form>
</div>

<style>
  .page {
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 100vh;
    padding: 24px;
  }

  .card {
    display: flex;
    flex-direction: column;
    gap: 10px;
    width: 100%;
    max-width: 360px;
    padding: 30px 28px;
    border: 1px solid var(--border);
    border-radius: 14px;
    background: var(--surface);
    box-shadow: 0 10px 30px rgba(23, 32, 43, 0.08);
  }

  h1 {
    font-size: 20px;
  }

  .hint {
    margin: 0 0 6px;
    color: var(--muted);
  }

  label {
    color: var(--muted);
    font-size: 13px;
  }

  input {
    padding: 10px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #fff;
    outline: none;
  }

  input:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  .error {
    margin: 0;
    color: var(--danger);
    font-size: 13px;
  }

  button {
    margin-top: 6px;
    padding: 10px 12px;
    border: none;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    font-weight: 600;
  }

  button:hover:not(:disabled) {
    filter: brightness(1.05);
  }

  button:disabled {
    opacity: 0.6;
    cursor: default;
  }
</style>
