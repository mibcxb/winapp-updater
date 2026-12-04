export interface Session {
  authenticated: boolean;
  csrf_token: string;
  expires_at: number;
}

export interface StorageSize {
  bytes: number;
  files: number;
}

export interface PublishSummary {
  version: string;
  created_at: string;
  stats: Record<string, unknown>;
}

export interface Dashboard {
  apps_total: number;
  by_status: Record<string, number>;
  jobs: Record<string, number>;
  last_publish: PublishSummary | null;
  storage: Record<string, StorageSize>;
  settings_version: number;
}

export interface AppSummary {
  key: string;
  display_name: string;
  status: string;
  official_site: string | null;
  updated_at: string;
  last_run_at: string | null;
  fail_streak: number;
}

export interface AppListResponse {
  total: number;
  items: AppSummary[];
}

export interface Override {
  patch: Record<string, unknown>;
  note: string;
}

export interface ReleaseHistoryEntry {
  version: string;
  consecutive_hits: number;
  verified_at: string | null;
  published: boolean;
}

export interface AppDetail {
  key: string;
  display_name: string;
  status: string;
  tier?: string | null;
  official_site: string | null;
  official_hosts: string[] | null;
  download_page: string | null;
  aliases?: string[] | null;
  publisher_names?: string[] | null;
  product_names?: string[] | null;
  exe_names?: string[] | null;
  fail_streak: number;
  last_run_at: string | null;
  updated_at: string;
  override: Override | null;
  history: ReleaseHistoryEntry[];
}

export interface AnalysisGate {
  publish: boolean;
  status: string;
  reasons: string[];
  persist: boolean;
  download_type: string;
}

export interface AnalysisResult {
  version?: string | null;
  release_date?: string | null;
  download_url?: string | null;
  arch?: string | null;
  kind?: string | null;
  size?: number | null;
  confidence?: number | null;
  sha256?: string | null;
  source_url?: string | null;
  evidence_quote?: string | null;
  gate?: AnalysisGate | null;
  app_key?: string | null;
}

export interface Analysis {
  id: string;
  target_type: "app" | "url" | string;
  app_key: string | null;
  url: string | null;
  status: string;
  adopted_mode: string | null;
  result: AnalysisResult | null;
  error: string | null;
  job_id: number | null;
  created_at: string;
}

export interface AnalysisListResponse {
  items: Analysis[];
}
