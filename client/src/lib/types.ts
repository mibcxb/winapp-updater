export type Source = "registry" | "shortcut";

export interface LocalApp {
  name: string;
  version: string | null;
  publisher: string | null;
  product_name: string | null;
  exe_path: string | null;
  source: Source;
}

export interface UpdatableItem {
  key: string;
  display_name: string;
  local_name: string;
  local_version: string | null;
  latest_version: string | null;
  download_type: "direct" | "landing" | "unavailable";
  arch: string | null;
  size: number | null;
  official_site: string;
  download_page: string;
  fallback_url: string;
  confidence: "high" | "medium" | "low";
}

export interface UnidentifiedItem {
  local: LocalApp;
  reason: string;
}

export interface UpdateReport {
  updatable: UpdatableItem[];
  up_to_date: UpdatableItem[];
  unidentified: UnidentifiedItem[];
  skipped: UpdatableItem[];
  catalog_generated_at: string | null;
  catalog_error: string | null;
}
