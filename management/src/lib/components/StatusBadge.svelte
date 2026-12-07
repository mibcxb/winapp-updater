<script lang="ts">
  let { status }: { status: string } = $props();

  const labels: Record<string, string> = {
    active: "活跃",
    landing: "落地页",
    stale: "过期",
    unresolved: "未解析",
    pending: "待处理",
    parsing: "解析中",
    queued: "排队中",
    running: "运行中",
    done: "已完成",
    parsed: "已解析",
    saved: "已保存",
    adopted: "已采纳",
    approved: "已批准",
    rejected: "已拒绝",
    failed: "失败",
    pending_review: "待审核",
  };
</script>

<span class="badge" data-status={status}>
  <span class="badge-dot" aria-hidden="true"></span>
  {labels[status] ?? status}
</span>

<style>
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 2px 9px 2px 7px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface-2);
    color: var(--muted);
    font-size: 11.5px;
    font-weight: 600;
    line-height: 1.65;
    white-space: nowrap;
  }

  .badge-dot {
    width: 5px;
    height: 5px;
    flex: 0 0 auto;
    border-radius: 50%;
    background: currentColor;
    opacity: 0.75;
  }

  .badge[data-status="active"],
  .badge[data-status="adopted"],
  .badge[data-status="done"],
  .badge[data-status="approved"] {
    border-color: #b7e1c8;
    background: var(--success-soft);
    color: var(--success);
  }

  .badge[data-status="landing"] {
    border-color: #f0d9a8;
    background: var(--warning-soft);
    color: var(--warning);
  }

  .badge[data-status="stale"],
  .badge[data-status="rejected"],
  .badge[data-status="failed"] {
    border-color: #f0c4c0;
    background: var(--danger-soft);
    color: var(--danger);
  }

  .badge[data-status="unresolved"] {
    border-color: var(--border);
    background: var(--surface-2);
    color: var(--muted);
  }

  .badge[data-status="queued"],
  .badge[data-status="running"],
  .badge[data-status="pending"],
  .badge[data-status="pending_review"],
  .badge[data-status="parsing"] {
    border-color: #c3d5fb;
    background: var(--accent-soft);
    color: var(--accent);
  }

  .badge[data-status="parsed"] {
    border-color: #d6c9f5;
    background: #f2edfd;
    color: #6d3fc4;
  }

  .badge[data-status="saved"] {
    border-color: #b9e2e2;
    background: #e8f8f8;
    color: #116b6b;
  }
</style>
