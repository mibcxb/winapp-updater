<script lang="ts" module>
  import { invoke } from "@tauri-apps/api/core";

  const iconCache = new Map<string, Promise<string | null>>();

  function loadIcon(
    key: string,
    name: string,
    path: string | null,
    site: string | null,
  ): Promise<string | null> {
    let pending = iconCache.get(key);
    if (!pending) {
      pending = invoke<string | null>("get_app_icon", { name, path, site }).catch(() => null);
      iconCache.set(key, pending);
    }
    return pending;
  }

  function initial(name: string): string {
    const trimmed = name.trim();
    return (trimmed[0] ?? "?").toUpperCase();
  }

  function hue(seed: string): number {
    let hash = 0;
    for (const ch of seed) {
      hash = (hash * 31 + ch.charCodeAt(0)) % 360;
    }
    return hash;
  }
</script>

<script lang="ts">
  type Props = {
    name: string;
    path?: string | null;
    site?: string | null;
    size?: number;
    muted?: boolean;
  };

  let { name, path = null, site = null, size = 40, muted = false }: Props = $props();

  let icon = $state<string | null>(null);
  let host = $state<HTMLSpanElement | null>(null);

  $effect(() => {
    const target = host;
    if (!target) return;
    const key = path ? `${path}|${name}` : `site:${site ?? ""}`;
    icon = null;
    let active = true;
    let started = false;

    const start = () => {
      if (started) return;
      started = true;
      void loadIcon(key, name, path, site).then((value) => {
        if (active) icon = value;
      });
    };

    if (typeof IntersectionObserver === "undefined") {
      start();
      return () => {
        active = false;
      };
    }

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          start();
          observer.disconnect();
        }
      },
      { rootMargin: "160px" },
    );
    observer.observe(target);
    return () => {
      active = false;
      observer.disconnect();
    };
  });
</script>

<span
  bind:this={host}
  class="app-icon"
  class:loaded={icon !== null}
  class:muted
  style={`--hue:${hue(name)};--size:${size}px`}
  aria-hidden="true"
>
  {#if icon}
    <img src={icon} alt="" draggable="false" onerror={() => (icon = null)} />
  {:else}
    {initial(name)}
  {/if}
</span>

<style>
  .app-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: var(--size, 40px);
    height: var(--size, 40px);
    flex: 0 0 auto;
    overflow: hidden;
    border-radius: 12px;
    background: hsl(var(--hue) 70% 90%);
    color: hsl(var(--hue) 55% 32%);
    font-size: 16px;
    font-weight: 700;
    line-height: 1;
  }

  .app-icon.loaded {
    padding: 2px;
    background: #fff;
    box-shadow: inset 0 0 0 1px rgba(16, 24, 40, 0.1);
  }

  .app-icon.muted {
    opacity: 0.78;
  }

  img {
    width: 100%;
    height: 100%;
    object-fit: contain;
    user-select: none;
  }

  @media (max-width: 760px) {
    .app-icon {
      width: 36px;
      height: 36px;
      border-radius: 11px;
    }
  }

  @media (prefers-color-scheme: dark) {
    .app-icon {
      background: hsl(var(--hue) 38% 22%);
      color: hsl(var(--hue) 72% 82%);
    }

    .app-icon.loaded {
      background: #fff;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .app-icon,
    img {
      transition: none;
    }
  }
</style>
