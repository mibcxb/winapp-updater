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
