from __future__ import annotations

import html
import os
from datetime import datetime
from pathlib import Path

_CSS = """
    :root {
      color-scheme: light;
      --bg: #f3f8f6;
      --surface: #ffffff;
      --border: #dfe9e4;
      --text: #101828;
      --muted: #667085;
      --green: #10b981;
      --green-deep: #047857;
      --green-soft: #e7f8f1;
      --shadow: 0 24px 60px -36px rgba(4, 120, 87, 0.3);
      font-family: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", system-ui, sans-serif;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      color: var(--text);
      background:
        radial-gradient(900px 520px at 8% -10%, rgba(16, 185, 129, 0.14), transparent 62%),
        radial-gradient(700px 420px at 96% 0%, rgba(4, 120, 87, 0.08), transparent 58%),
        linear-gradient(180deg, #f8fcfa 0%, var(--bg) 100%);
      min-height: 100vh;
    }
    .shell { width: min(1080px, calc(100% - 48px)); margin: 0 auto; padding: 28px 0 44px; }
    header { display: flex; align-items: center; justify-content: space-between; gap: 20px; }
    .brand { display: flex; align-items: center; gap: 11px; color: var(--text); text-decoration: none; }
    .brand svg { width: 42px; height: 42px; border-radius: 12px; box-shadow: 0 10px 22px -12px rgba(16, 185, 129, 0.8); }
    .brand b { display: block; font-size: 15px; letter-spacing: -0.01em; }
    .brand span { display: block; margin-top: 1px; color: var(--muted); font-size: 11px; letter-spacing: 0.08em; }
    .nav { color: var(--muted); font-size: 12px; text-decoration: none; }
    .nav:hover { color: var(--green-deep); }
    .hero { margin-top: 46px; padding: 38px 40px 30px; border: 1px solid var(--border); border-radius: 24px; background: var(--surface); box-shadow: var(--shadow); }
    .badge { display: inline-flex; align-items: center; gap: 7px; padding: 5px 11px; border: 1px solid #bfe8d8; border-radius: 999px; background: var(--green-soft); color: var(--green-deep); font-size: 11px; font-weight: 700; letter-spacing: 0.02em; }
    .badge i { width: 6px; height: 6px; border-radius: 50%; background: var(--green); box-shadow: 0 0 0 3px rgba(16,185,129,0.14); }
    h1 { margin: 18px 0 0; font-size: clamp(30px, 3.6vw, 44px); line-height: 1.14; letter-spacing: -0.03em; font-weight: 720; }
    .lead { max-width: 660px; margin: 14px 0 0; color: var(--muted); font-size: 14px; line-height: 1.8; }
    .toolbar { display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-top: 26px; }
    .count { color: var(--muted); font-size: 12px; }
    .count strong { color: var(--green-deep); font-size: 18px; }
    .search { width: min(320px, 100%); padding: 10px 13px; border: 1px solid var(--border); border-radius: 10px; background: #fbfdfc; color: var(--text); font: inherit; font-size: 13px; outline: none; }
    .search:focus { border-color: #8fd4b8; box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.12); }
    .table-wrap { margin-top: 20px; overflow-x: auto; border: 1px solid var(--border); border-radius: 16px; background: var(--surface); }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th { padding: 13px 16px; border-bottom: 1px solid var(--border); background: #f7fbf9; color: var(--muted); font-size: 11px; font-weight: 700; letter-spacing: 0.06em; text-align: left; text-transform: uppercase; white-space: nowrap; }
    td { padding: 14px 16px; border-bottom: 1px solid #edf4f0; vertical-align: top; }
    tr:last-child td { border-bottom: 0; }
    tbody tr:hover { background: #fbfdfc; }
    .app-name { display: block; color: var(--text); font-weight: 650; }
    .app-key { display: block; margin-top: 3px; color: #8aa39a; font-family: "Cascadia Code", Consolas, monospace; font-size: 10px; }
    .publisher { color: var(--muted); }
    .version { color: var(--text); font-family: "Cascadia Code", Consolas, monospace; font-size: 12px; white-space: nowrap; }
    .site a { color: var(--green-deep); text-decoration: none; }
    .site a:hover { text-decoration: underline; }
    .empty { padding: 38px 20px; color: var(--muted); text-align: center; }
    footer { display: flex; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-top: 28px; padding-top: 18px; border-top: 1px solid var(--border); color: #8aa39a; font-size: 11px; }
    footer a { color: #5c7a6d; text-decoration: none; }
    html[lang="en"] .zh { display: none; }
    html:not([lang="en"]) .en { display: none; }
    @media (max-width: 700px) {
      .shell { width: min(100% - 28px, 1080px); padding-top: 18px; }
      .hero { padding: 28px 22px 24px; border-radius: 18px; }
      th:nth-child(3), td:nth-child(3) { display: none; }
      .lead { font-size: 13px; }
    }
"""

_LOGO = """
        <svg viewBox="0 0 512 512" aria-hidden="true">
          <defs>
            <linearGradient id="tile" x1="72" y1="48" x2="448" y2="472" gradientUnits="userSpaceOnUse">
              <stop offset="0" stop-color="#34D399"/><stop offset="0.55" stop-color="#10B981"/><stop offset="1" stop-color="#047857"/>
            </linearGradient>
            <linearGradient id="chev" x1="178" y1="184" x2="334" y2="330" gradientUnits="userSpaceOnUse">
              <stop offset="0" stop-color="#059669"/><stop offset="1" stop-color="#0F766E"/>
            </linearGradient>
          </defs>
          <rect x="24" y="24" width="464" height="464" rx="116" fill="url(#tile)"/>
          <path d="M256 92 396 148V252c0 86-60 152-140 180-80-28-140-94-140-180V148Z" fill="#fff"/>
          <path d="m178 262 78-78 78 78" fill="none" stroke="url(#chev)" stroke-width="34" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="m178 330 78-78 78 78" fill="none" stroke="url(#chev)" stroke-width="34" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
"""


def _text(value: object) -> str:
    return html.escape(str(value), quote=True) if value is not None else ""


def _publisher(entry: dict) -> str:
    match = entry.get("match")
    names = match.get("publisher_names") if isinstance(match, dict) else None
    if isinstance(names, list) and names:
        return str(names[0])
    return "—"


def _latest_version(entry: dict) -> str:
    latest = entry.get("latest")
    version = latest.get("version") if isinstance(latest, dict) else None
    return str(version) if version else "—"


def render_apps_page(entries: list[dict], generated_at: datetime) -> str:
    active = sorted(
        (entry for entry in entries if entry.get("status") == "active"),
        key=lambda entry: str(entry.get("display_name") or "").casefold(),
    )
    rows = []
    for entry in active:
        name = str(entry.get("display_name") or entry.get("key") or "—")
        key = str(entry.get("key") or "")
        publisher = _publisher(entry)
        version = _latest_version(entry)
        site = entry.get("official_site") if isinstance(entry.get("official_site"), str) else ""
        site_html = (
            f'<a href="{_text(site)}" target="_blank" rel="noreferrer">{_text(site)}</a>'
            if site.startswith("https://")
            else "—"
        )
        search = f"{name} {key} {publisher}".casefold()
        rows.append(
            f'<tr data-search="{_text(search)}">'
            f'<td><span class="app-name">{_text(name)}</span>'
            f'<span class="app-key">{_text(key)}</span></td>'
            f'<td class="publisher">{_text(publisher)}</td>'
            f'<td class="version">{_text(version)}</td>'
            f'<td class="site">{site_html}</td>'
            f"</tr>"
        )
    count = len(active)
    body = (
        "\n".join(rows)
        if rows
        else (
            '<tr><td class="empty" colspan="4">'
            '<span class="zh">暂时没有状态为 active 的应用。</span>'
            '<span class="en">No apps with active status yet.</span>'
            "</td></tr>"
        )
    )
    generated = generated_at.strftime("%Y-%m-%d %H:%M UTC")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>已收录应用 · Winapp Updater</title>
  <meta name="description" content="Winapp Updater 已收录应用列表，只显示状态为 active 的应用。" />
  <style>{_CSS}</style>
</head>
<body>
  <div class="shell">
    <header>
      <a class="brand" href="/" aria-label="Winapp Updater">{_LOGO}<span><b>Winapp Updater</b><span>WINDOWS APP UPDATES</span></span></a>
      <a class="nav" href="/"><span class="zh">返回首页</span><span class="en">Back to home</span></a>
    </header>

    <main>
      <section class="hero">
        <span class="badge"><i></i><span class="zh">签名目录</span><span class="en">Signed catalog</span></span>
        <h1><span class="zh">已收录应用</span><span class="en">Cataloged apps</span></h1>
        <p class="lead">
          <span class="zh">只显示状态为 active 的应用。列表由服务端在发布签名目录时生成，不包含 landing、stale 或 unresolved 条目。</span>
          <span class="en">Only apps with active status are shown. This list is generated by the server when the signed catalog is published and excludes landing, stale and unresolved entries.</span>
        </p>
        <div class="toolbar">
          <div class="count"><strong>{count}</strong> <span class="zh">个应用</span><span class="en">apps</span></div>
          <input class="search" id="search" type="search" autocomplete="off" placeholder="搜索应用 / Search apps" />
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th><span class="zh">应用</span><span class="en">App</span></th>
                <th><span class="zh">发布者</span><span class="en">Publisher</span></th>
                <th><span class="zh">版本</span><span class="en">Version</span></th>
                <th><span class="zh">官网</span><span class="en">Official site</span></th>
              </tr>
            </thead>
            <tbody id="apps">
{body}
            </tbody>
          </table>
        </div>
      </section>
    </main>

    <footer>
      <span>Winapp Updater · <span class="zh">更新于</span><span class="en">Updated</span> {generated}</span>
      <span><a href="/"><span class="zh">首页</span><span class="en">Home</span></a> · <a href="/download/"><span class="zh">下载</span><span class="en">Download</span></a></span>
    </footer>
  </div>
  <script>
    (function () {{
      var language = (navigator.language || "en").toLowerCase();
      var chinese = language.indexOf("zh-cn") === 0 || language === "zh" || language.indexOf("zh-hans") === 0;
      if (!chinese) {{
        document.documentElement.lang = "en";
        document.title = "Cataloged apps · Winapp Updater";
      }}
      var input = document.getElementById("search");
      var rows = Array.prototype.slice.call(document.querySelectorAll("#apps tr[data-search]"));
      if (!input) {{ return; }}
      input.addEventListener("input", function () {{
        var query = input.value.trim().toLowerCase();
        rows.forEach(function (row) {{
          row.style.display = !query || row.getAttribute("data-search").indexOf(query) >= 0 ? "" : "none";
        }});
      }});
    }})();
  </script>
</body>
</html>
"""


def write_apps_page(storage_root: Path, entries: list[dict], generated_at: datetime) -> Path:
    target_dir = Path(storage_root) / "apps"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "index.html"
    temp = target_dir / ".index.html.tmp"
    temp.write_text(render_apps_page(entries, generated_at), encoding="utf-8")
    os.replace(temp, target)
    return target
