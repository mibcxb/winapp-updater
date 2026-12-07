use serde::{Deserialize, Serialize};
use std::path::PathBuf;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Source {
    Registry,
    Shortcut,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LocalApp {
    pub name: String,
    pub version: Option<String>,
    pub publisher: Option<String>,
    pub product_name: Option<String>,
    pub exe_path: Option<PathBuf>,
    pub install_path: Option<PathBuf>,
    pub uninstall_string: Option<String>,
    pub local_id: String,
    pub source: Source,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Signature {
    pub alg: String,
    pub key_id: String,
    pub value: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct KeyEntry {
    pub key_id: String,
    pub public_key_b64: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Stats {
    pub apps: u64,
    pub updatable: u64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Sharding {
    pub algo: String,
    pub count: u32,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CatalogIndex {
    pub schema_version: u32,
    pub generated_at: String,
    pub sharding: Sharding,
    pub stats: Stats,
    pub shards: Vec<String>,
    pub signature: Signature,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MatchInfo {
    pub publisher_names: Vec<String>,
    pub product_names: Vec<String>,
    #[serde(default)]
    pub exe_names: Vec<String>,
    #[serde(default)]
    pub signer_subjects: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Latest {
    pub version: Option<String>,
    pub release_date: Option<String>,
    pub confidence: f64,
    pub source_url: String,
    pub verified_at: String,
    pub consecutive_hits: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DownloadInfo {
    #[serde(rename = "type")]
    pub kind: String,
    pub url: Option<String>,
    pub arch: Option<String>,
    #[serde(rename = "kind")]
    pub file_kind: Option<String>,
    pub size: Option<u64>,
    pub sha256: Option<String>,
    pub signature_required: bool,
    pub install_args: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CatalogEntry {
    pub key: String,
    pub display_name: String,
    #[serde(default)]
    pub aliases: Vec<String>,
    #[serde(rename = "match")]
    pub match_info: MatchInfo,
    pub official_site: String,
    pub download_page: String,
    pub latest: Latest,
    pub download: DownloadInfo,
    pub allowed_hosts: Vec<String>,
    pub fallback_url: String,
    pub status: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CatalogShard {
    pub schema_version: u32,
    pub generated_at: String,
    pub apps: Vec<CatalogEntry>,
    pub signature: Signature,
}

#[derive(Debug, Clone)]
pub struct Catalog {
    pub index: CatalogIndex,
    pub entries: Vec<CatalogEntry>,
}
