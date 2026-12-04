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
  };
</script>

<span class="badge {status}">
  {labels[status] ?? status}
</span>

<style>
  .badge {
    display: inline-flex;
    align-items: center;
    padding: 2px 9px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: #f3f4f6;
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
    line-height: 1.6;
    white-space: nowrap;
  }

  .badge.active,
  .badge.adopted,
  .badge.done,
  .badge.approved {
    border-color: #b7e1c8;
    background: #eaf7ef;
    color: var(--success);
  }

  .badge.landing {
    border-color: #f0d9a8;
    background: #fdf6e6;
    color: var(--warning);
  }

  .badge.stale {
    border-color: #f0c4c0;
    background: #fdf1f0;
    color: var(--danger);
  }

  .badge.unresolved {
    border-color: #d9dde3;
    background: #f3f4f6;
    color: var(--muted);
  }

  .badge.queued,
  .badge.running,
  .badge.pending,
  .badge.parsing {
    border-color: #c3d5fb;
    background: var(--accent-soft);
    color: var(--accent);
  }

  .badge.parsed {
    border-color: #d6c9f5;
    background: #f2edfd;
    color: #6d3fc4;
  }

  .badge.saved {
    border-color: #b9e2e2;
    background: #e8f8f8;
    color: #116b6b;
  }

  .badge.rejected,
  .badge.failed {
    border-color: #f0c4c0;
    background: #fdf1f0;
    color: var(--danger);
  }
</style>
