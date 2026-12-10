import { get, writable } from "svelte/store";
import en from "./locales/en.json";
import zhCN from "./locales/zh-CN.json";
import zhTW from "./locales/zh-TW.json";

export type LocalePack = {
  code: string;
  name: string;
  base: string;
  translations: Record<string, string>;
};

type BuiltinLocale = { code: string; name: string; map: Record<string, string> };

const builtins: BuiltinLocale[] = [
  { code: "zh-CN", name: "简体中文", map: zhCN as Record<string, string> },
  { code: "zh-TW", name: "繁體中文", map: zhTW as Record<string, string> },
  { code: "en", name: "English", map: en as Record<string, string> },
];

const builtinByCode = new Map(builtins.map((item) => [item.code, item]));
const customPacks = new Map<string, LocalePack>();

const patterns: Record<string, [RegExp, string][]> = {
  en: [
    [/^目录 (.*)$/u, "Catalog $1"],
    [/^当前目录：(.*)$/u, "Current catalog: $1"],
    [/^上次检查 (.*)$/u, "Last checked $1"],
    [/^扫描 (\d+) · 过滤 (\d+) · (.*)$/u, "Scanned $1 · filtered $2 · $3"],
    [/^扫描 (\d+) 个应用$/u, "Scanned $1 apps"],
    [/^过滤 (\d+) 个$/u, "filtered $1"],
    [/^耗时 (.*)$/u, "Time $1"],
    [/^版本 (.*)$/u, "Version $1"],
    [/^未收录「(.*)」$/u, "Not in catalog: “$1”"],
    [/^目录加载失败：(.*)$/u, "Failed to load catalog: $1"],
    [/^目录不可用，当前仅显示已安装应用：(.*)$/u, "Catalog unavailable. Showing installed apps only: $1"],
    [/^目录不可用，仅显示已安装应用$/u, "Catalog unavailable. Showing installed apps only"],
    [/^(\d+) 个应用$/u, "$1 apps"],
    [/^已跳过 (.*)$/u, "Skipped $1"],
    [/^(\d+) 个$/u, "$1"],
  ],
  "zh-TW": [
    [/^目录 (.*)$/u, "目錄 $1"],
    [/^当前目录：(.*)$/u, "目前目錄：$1"],
    [/^上次检查 (.*)$/u, "上次檢查 $1"],
    [/^扫描 (\d+) · 过滤 (\d+) · (.*)$/u, "掃描 $1 · 過濾 $2 · $3"],
    [/^扫描 (\d+) 个应用$/u, "掃描 $1 個應用"],
    [/^过滤 (\d+) 个$/u, "過濾 $1 個"],
    [/^耗时 (.*)$/u, "耗時 $1"],
    [/^版本 (.*)$/u, "版本 $1"],
    [/^未收录「(.*)」$/u, "未收錄「$1」"],
    [/^目录加载失败：(.*)$/u, "目錄載入失敗：$1"],
    [/^目录不可用，当前仅显示已安装应用：(.*)$/u, "目錄不可用，目前僅顯示已安裝應用：$1"],
    [/^目录不可用，仅显示已安装应用$/u, "目錄不可用，僅顯示已安裝應用"],
    [/^(\d+) 个应用$/u, "$1 個應用"],
    [/^已跳过 (.*)$/u, "已跳過 $1"],
    [/^(\d+) 个$/u, "$1 個"],
  ],
};

export const locale = writable<string>("zh-CN");

export function detectLocale(): string {
  const language = (navigator.language || "en").toLowerCase();
  if (language.startsWith("zh")) {
    return /hant|tw|hk|mo/.test(language) ? "zh-TW" : "zh-CN";
  }
  for (const code of customPacks.keys()) {
    if (language === code.toLowerCase() || language.startsWith(`${code.toLowerCase()}-`)) {
      return code;
    }
  }
  return "en";
}

export function registerPacks(packs: LocalePack[]): void {
  customPacks.clear();
  for (const pack of packs) {
    if (!builtinByCode.has(pack.code)) {
      customPacks.set(pack.code, pack);
    }
  }
}

export function availableLocales(): { code: string; name: string }[] {
  return [
    ...builtins.map((item) => ({ code: item.code, name: item.name })),
    ...[...customPacks.values()].map((pack) => ({
      code: pack.code,
      name: pack.name || pack.code,
    })),
  ];
}

function mapFor(code: string): Record<string, string> | undefined {
  const builtin = builtinByCode.get(code);
  if (builtin) return builtin.map;
  return customPacks.get(code)?.translations;
}

function baseMapFor(code: string): Record<string, string> | undefined {
  const custom = customPacks.get(code);
  if (!custom) return undefined;
  return mapFor(custom.base || "en") ?? mapFor("en");
}

export function lookup(source: string, code = get(locale)): string | undefined {
  if (code === "zh-CN") return source;
  const direct = mapFor(code)?.[source];
  if (direct !== undefined) return direct;
  const base = baseMapFor(code)?.[source];
  return base;
}

export function t(source: string): string {
  return lookup(source) ?? source;
}

export function setLocale(code: string): void {
  const next = builtinByCode.has(code) || customPacks.has(code) ? code : "zh-CN";
  locale.set(next);
  if (typeof document !== "undefined") {
    document.documentElement.lang = next;
  }
}

const TRANSLATABLE_ATTRS = ["placeholder", "title", "aria-label", "alt"];

export function i18n(node: HTMLElement) {
  const textOriginals = new WeakMap<Node, string>();
  const textRendered = new WeakMap<Node, string>();
  const attrOriginals = new WeakMap<Element, Map<string, string>>();
  const attrRendered = new WeakMap<Element, Map<string, string>>();
  const textNodes = new Set<Node>();
  const attrElements = new Set<Element>();
  let applying = false;

  function shouldSkip(node: Node): boolean {
    let element = node.nodeType === Node.ELEMENT_NODE ? (node as Element) : node.parentElement;
    while (element) {
      if (element.matches?.("script, style, [data-no-i18n]")) return true;
      element = element.parentElement;
    }
    return false;
  }

  function translateText(text: string): string {
    const core = text.trim();
    if (!core) return text;
    const translated = lookup(core);
    if (translated !== undefined && translated !== core) {
      return text.replace(core, translated);
    }
    for (const [pattern, replacement] of patterns[get(locale)] ?? []) {
      if (pattern.test(core)) {
        return text.replace(core, core.replace(pattern, replacement));
      }
    }
    return text;
  }

  function applyText(node: Node): void {
    if (shouldSkip(node)) return;
    const current = node.nodeValue ?? "";
    let original = textOriginals.get(node);
    const rendered = textRendered.get(node);
    if (original === undefined || (current !== rendered && current !== original)) {
      original = current;
      textOriginals.set(node, original);
    }
    textNodes.add(node);
    const next = translateText(original);
    textRendered.set(node, next);
    if (current !== next) {
      applying = true;
      node.nodeValue = next;
      applying = false;
    }
  }

  function applyAttr(element: Element, name: string): void {
    if (shouldSkip(element)) return;
    const current = element.getAttribute(name);
    if (current === null) return;
    let originals = attrOriginals.get(element);
    if (!originals) {
      originals = new Map();
      attrOriginals.set(element, originals);
    }
    let renderedMap = attrRendered.get(element);
    if (!renderedMap) {
      renderedMap = new Map();
      attrRendered.set(element, renderedMap);
    }
    const rendered = renderedMap.get(name);
    const original = originals.get(name);
    if (original === undefined || (current !== rendered && current !== original)) {
      originals.set(name, current);
    }
    attrElements.add(element);
    const source = originals.get(name) ?? current;
    const core = source.trim();
    const translated = lookup(core);
    const next = translated === undefined ? source : translated;
    renderedMap.set(name, next);
    if (current !== next) {
      applying = true;
      element.setAttribute(name, next);
      applying = false;
    }
  }

  function walk(root: Node): void {
    if (root.nodeType === Node.TEXT_NODE) {
      applyText(root);
      return;
    }
    if (!(root instanceof Element)) return;
    if (root.matches("script, style, [data-no-i18n]")) return;
    for (const name of TRANSLATABLE_ATTRS) {
      if (root.hasAttribute(name)) applyAttr(root, name);
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let current = walker.nextNode();
    while (current) {
      applyText(current);
      current = walker.nextNode();
    }
    for (const child of root.querySelectorAll("*")) {
      for (const name of TRANSLATABLE_ATTRS) {
        if (child.hasAttribute(name)) applyAttr(child, name);
      }
    }
  }

  function retranslateAll(): void {
    for (const node of textNodes) applyText(node);
    for (const element of attrElements) {
      for (const name of TRANSLATABLE_ATTRS) {
        if (element.hasAttribute(name)) applyAttr(element, name);
      }
    }
  }

  const observer = new MutationObserver((mutations) => {
    if (applying) return;
    for (const mutation of mutations) {
      if (mutation.type === "characterData") {
        applyText(mutation.target);
      } else if (mutation.type === "attributes" && mutation.attributeName) {
        applyAttr(mutation.target as Element, mutation.attributeName);
      } else {
        for (const child of mutation.addedNodes) walk(child);
      }
    }
  });

  walk(node);
  observer.observe(node, {
    subtree: true,
    childList: true,
    characterData: true,
    attributes: true,
    attributeFilter: TRANSLATABLE_ATTRS,
  });
  const unsubscribe = locale.subscribe(() => retranslateAll());

  return {
    destroy() {
      observer.disconnect();
      unsubscribe();
      textNodes.clear();
      attrElements.clear();
    },
  };
}
