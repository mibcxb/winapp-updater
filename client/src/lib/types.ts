export type Source = "registry" | "shortcut";

export interface Settings {
  schema_version: number;
  catalog_url: string;
  auto_check_on_start: boolean;
  require_signature: boolean;
  download_concurrency: number;
  skip_versions: Record<string, string[]>;
  opt_in_report: boolean;
  last_check_at: string | null;
  proxy_url: string;
  api_url: string;
  allow_hash_redirects: boolean;
  submit_search_keywords: boolean;
  locale: string;
}

export interface LocalApp {
  name: string;
  version: string | null;
  publisher: string | null;
  product_name: string | null;
  exe_path: string | null;
  install_path: string | null;
  uninstall_string: string | null;
  local_id: string;
  source: Source;
}

export interface UpdatableItem {
  key: string;
  display_name: string;
  local_name: string;
  local_version: string | null;
  latest_version: string | null;
  download_type: "direct" | "landing" | "unavailable";
  download_url: string | null;
  arch: string | null;
  size: number | null;
  signature_required: boolean;
  install_path: string | null;
  icon_path: string | null;
  portable: boolean;
  instance_id: string;
  local_id: string;
  can_uninstall: boolean;
  official_site: string;
  download_page: string;
  fallback_url: string;
  confidence: "high" | "medium" | "low";
}

export interface UnidentifiedItem {
  local: LocalApp;
  reason: string;
}

export interface CatalogEntry {
  key: string;
  display_name: string;
  aliases: string[];
  official_site: string;
  download_page: string;
  latest: { version: string | null };
  status: string;
  match: {
    publisher_names: string[];
    product_names: string[];
    exe_names: string[];
  };
}

export interface UpdateReport {
  updatable: UpdatableItem[];
  up_to_date: UpdatableItem[];
  unidentified: UnidentifiedItem[];
  skipped: UpdatableItem[];
  catalog_generated_at: string | null;
  catalog_error: string | null;
  scanned: number;
  filtered: number;
  scan_ms: number;
}
