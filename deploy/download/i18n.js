(function () {
  const language = (navigator.language || "en").toLowerCase();
  if (language.startsWith("zh-cn") || language === "zh" || language.startsWith("zh-hans")) {
    return;
  }

  const translations = {
    "客户端只接受 JSON，最大 256 KB、最多 2000 条翻译；单条译文不超过 2000 字符。 文件不会执行脚本，也不会加载 HTML。解析失败的语言包会被跳过，不影响启动。":
      "The client only accepts JSON, up to 256 KB and 2,000 entries; each translation may be at most 2,000 characters. Language packs never execute scripts or load HTML. A pack that fails to parse is skipped and does not affect startup.",
    "支持 Windows 10 / 11 x64。安装包未做代码签名证书签名时，Windows SmartScreen 可能提示“未知发布者”；可先核对上方 SHA-256。":
      "Supports Windows 10 / 11 x64. The installer is not code-signed, so Windows SmartScreen may warn about an unknown publisher. Verify the SHA-256 above first.",
    "本项目主要用于个人使用，不提供任何明示或暗示的保证，也不对使用者负责。 因使用本工具造成的数据丢失、系统异常或更新失败，需自行承担。":
      "This project is mainly for personal use and comes with no warranty, express or implied. You are responsible for any data loss, system issues or failed updates caused by using it.",
    "客户端内置简体中文、繁體中文和 English。你可以下载模板，翻译后放入数据目录， 下次启动即可在设置里选择新语言。":
      "The client includes Simplified Chinese, Traditional Chinese and English. Download a template, translate it, place it in the data folder, and select it in Settings after restarting.",
    "从右到左书写的语言（如阿拉伯语、希伯来语）可以加载，但当前界面没有做 RTL 布局镜像， 显示可能错位或不完整。":
      "Right-to-left languages such as Arabic and Hebrew can be loaded, but the interface has no RTL layout mirroring yet, so they may display incorrectly or incompletely.",
    "用于 Windows 10 / 11。扫描本机应用，按签名目录中的地址检查版本；下载后校验大小、SHA-256 和数字签名。":
      "For Windows 10 / 11. Scans installed apps, checks versions against the signed catalog, then verifies size, SHA-256 and digital signatures after download.",
    "服务端暂时没有启用，整个程序仍在开发阶段，目前还达不到正常使用的程度。当前安装包仅供开发测试，请勿用于生产或重要环境。":
      "The server is not enabled yet and the project is still in development. Current builds are for development testing only; do not use them in production or important environments.",
    "Winapp Updater 是个人维护的工具。如果它节省了你的时间，可以通过下面的方式支持服务器和后续开发。":
      "Winapp Updater is maintained by an individual. If it saves you time, you can support the server and future development below.",
    "捐赠完全自愿，不影响功能和使用。爱发电和 PayPal 链接准备后会补充到本页。":
      "Donations are entirely voluntary and do not affect features or usage. Afdian and PayPal links will be added to this page when available.",
    "Winapp Updater 1.0.0 下载。项目仍在开发中，服务端暂未启用，目前还不适合正常使用。":
      "Download Winapp Updater 1.0.0. The project is still in development and the server is not enabled yet, so it is not ready for normal use.",
    "下载 Winapp Updater 语言包模板，翻译后放入数据目录即可新增界面语言。":
      "Download a Winapp Updater language pack template, translate it and place it in the data folder to add a new interface language.",
    "通过爱发电或 PayPal 支持 Winapp Updater 的后续维护。":
      "Support ongoing Winapp Updater maintenance via Afdian or PayPal.",
    "Winapp Updater 1.0.0 · 个人自用工具": "Winapp Updater 1.0.0 · Personal tool",
    "下载后校验大小和 SHA-256；目录要求时校验数字签名。":
      "Verifies size and SHA-256 after download, plus digital signatures when required by the catalog.",
    "当前仅供开发测试 · NSIS 安装器 · 当前用户安装":
      "Development testing only · NSIS installer · per-user install",
    "Winapp Updater 1.0.0 · 开发中": "Winapp Updater 1.0.0 · In development",
    "。设置、缓存、日志和下载文件都保存在程序目录的":
      ". Settings, cache, logs and downloads are stored beside the program in",
    "应用版本以签名目录为准，只访问目录声明的地址。":
      "Versions come from the signed catalog and only catalog-declared addresses are accessed.",
    "扫描结果分为可更新、已是最新、未识别和已跳过。":
      "Scan results are grouped into updates available, up to date, unidentified and skipped.",
    "下载任意模板，把文件名改成目标语言代码，例如":
      "Download any template and rename it to the target language code, for example",
    "支持项目 · Winapp Updater": "Support · Winapp Updater",
    "支持项目 · apps.mibcxb.org": "Support · apps.mibcxb.org",
    "这些工具由个人维护。如果它们节省了你的时间，可以通过下面的方式支持服务器和后续开发。":
      "These tools are maintained by an individual. If they save you time, you can support the server and future development below.",
    "zh-CN.json · 可作为原文对照": "zh-CN.json · reference source",
    "语言包 / Language packs": "Language packs",
    "语言包 · Winapp Updater": "Language packs · Winapp Updater",
    "重启客户端，在设置 → 界面语言里选择。":
      "Restart the client and choose it under Settings → Interface language.",
    "· 按现状提供，请自行判断是否使用": "· Provided as-is; use at your own discretion",
    "下载 ZIP，解压到可写目录后运行": "Download the ZIP, extract to a writable folder and run",
    "适合境外用户，链接即将补充。": "For international users; link coming soon.",
    "里只改值，不要改中文键名。": "change only the values, not the Chinese keys.",
    "PayPal 链接待补充": "PayPal link coming soon",
    "爱发电链接待补充": "Afdian link coming soon",
    "适合大陆用户，支持微信、支付宝。": "For mainland China users; supports WeChat Pay and Alipay.",
    "适合海外用户。": "For supporters outside mainland China.",
    "爱发电": "Afdian",
    "便携版放到程序旁边的": "For the portable build, place it in",
    "下载免安装 ZIP": "Download portable ZIP",
    "应用更新检查工具。": "app update checker.",
    "打开支付宝扫一扫": "Scan with Alipay",
    "← 返回下载页": "← Back to downloads",
    "打开微信扫一扫": "Scan with WeChat",
    "二维码待补充": "QR code coming soon",
    "一个自用的": "A personal",
    "下载安装包": "Download installer",
    "安装版放到": "For the installed build, place it in",
    "按目录检查": "Catalog-based checks",
    "下载模板": "Download templates",
    "使用方法": "How to use",
    "使用说明": "Usage notes",
    "免安装版": "Portable build",
    "发布日期": "Release date",
    "哈希校验": "Hash verification",
    "支持项目 / Support": "Support",
    "第三方声明 / Third-party notices": "Third-party notices",
    "← 返回首页": "← Back to home",
    "支持项目": "Support the project",
    "文件大小": "File size",
    "文件校验": "File verification",
    "校验规则": "Validation rules",
    "签名校验": "Signature verification",
    "简体中文": "Simplified Chinese",
    "繁體中文": "Traditional Chinese",
    "结果分类": "Result groups",
    "安装包": "Installer",
    "开发中": "In development",
    "支付宝": "Alipay",
    "语言包": "Language packs",
    "下。": ".",
    "下載": "Download",
    "下载": "Download",
    "修改": "Edit",
    "微信": "WeChat",
    "和": "and",
  };

  function normalize(text) {
    return text.replace(/\s+/g, " ").trim();
  }

  function translateText(text) {
    const key = normalize(text);
    if (!key) return text;
    return translations[key] || text;
  }

  function walk(node) {
    if (node.nodeType === Node.TEXT_NODE) {
      const value = translateText(node.nodeValue || "");
      if (value !== node.nodeValue) node.nodeValue = value;
      return;
    }
    if (!(node instanceof Element)) return;
    if (node.matches("script, style")) return;
    for (const attr of ["title", "aria-label", "alt", "content"]) {
      if (node.hasAttribute(attr)) {
        const value = translateText(node.getAttribute(attr) || "");
        if (value) node.setAttribute(attr, value);
      }
    }
    for (const child of node.childNodes) walk(child);
  }

  function apply() {
    document.documentElement.lang = "en";
    document.title = translateText(document.title);
    walk(document.body);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", apply, { once: true });
  } else {
    apply();
  }
})();
