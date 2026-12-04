<script lang="ts">
  export let value: string;
  export let onSave: (parsed: unknown) => Promise<void>;
  export let saveLabel = "保存";

  let draft = value;
  let lastValue = value;
  let error = "";
  let saving = false;

  // Re-sync when the parent replaces the underlying value (e.g. after a save
  // or when navigating between apps) without clobbering the user's edits.
  $: if (value !== lastValue) {
    draft = value;
    lastValue = value;
  }

  async function handleSave() {
    if (saving) return;
    error = "";

    let parsed: unknown;
    try {
      parsed = JSON.parse(draft);
    } catch (err) {
      error = `JSON 解析失败：${err instanceof Error ? err.message : String(err)}`;
      return;
    }

    saving = true;
    try {
      await onSave(parsed);
    } catch (err) {
      error = err instanceof Error ? err.message : "保存失败";
    } finally {
      saving = false;
    }
  }
</script>

<div class="editor">
  <textarea
    bind:value={draft}
    spellcheck="false"
    rows="14"
    aria-label="覆盖配置 JSON"
    class:invalid={error.length > 0}
  ></textarea>

  <div class="footer">
    {#if error}
      <p class="error" role="alert">{error}</p>
    {:else}
      <p class="hint">仅接受合法的 JSON；保存前会在浏览器内校验。</p>
    {/if}
    <button type="button" onclick={handleSave} disabled={saving}>
      {saving ? "保存中…" : saveLabel}
    </button>
  </div>
</div>

<style>
  .editor {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  textarea {
    width: 100%;
    min-height: 180px;
    padding: 12px 14px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #fbfcfd;
    color: var(--text);
    font-family: "Cascadia Code", Consolas, "Courier New", monospace;
    font-size: 13px;
    line-height: 1.5;
    outline: none;
    resize: vertical;
  }

  textarea:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  textarea.invalid {
    border-color: #e0a29b;
  }

  .footer {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
  }

  .hint,
  .error {
    margin: 0;
    font-size: 13px;
  }

  .hint {
    color: var(--muted);
  }

  .error {
    color: var(--danger);
  }

  button {
    flex: none;
    padding: 8px 18px;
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
