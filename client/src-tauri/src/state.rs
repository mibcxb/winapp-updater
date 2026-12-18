use std::collections::BTreeMap;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use tempfile::NamedTempFile;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Settings {
    pub schema_version: u32,
    pub catalog_url: String,
    pub auto_check_on_start: bool,
    pub require_signature: bool,
    pub download_concurrency: u32,
    pub skip_versions: BTreeMap<String, Vec<String>>,
    pub opt_in_report: bool,
    pub last_check_at: Option<String>,
    #[serde(default)]
    pub proxy_url: String,
    #[serde(default = "default_api_url")]
    pub api_url: String,
    #[serde(default = "default_true")]
    pub allow_hash_redirects: bool,
    #[serde(default)]
    pub submit_search_keywords: bool,
    #[serde(default)]
    pub locale: String,
}

fn default_api_url() -> String {
    "http://localhost:8000".into()
}

fn default_true() -> bool {
    true
}

#[cfg(debug_assertions)]
const DEFAULT_CATALOG_URL: &str = "http://127.0.0.1:18081/index.json";
#[cfg(not(debug_assertions))]
const DEFAULT_CATALOG_URL: &str = match option_env!("WINAPP_CATALOG_URL") {
    Some(url) => url,
    None => "",
};

impl Default for Settings {
    fn default() -> Self {
        Self {
            schema_version: 1,
            catalog_url: DEFAULT_CATALOG_URL.into(),
            auto_check_on_start: true,
            require_signature: true,
            download_concurrency: 2,
            skip_versions: BTreeMap::new(),
            opt_in_report: false,
            last_check_at: None,
            proxy_url: String::new(),
            api_url: default_api_url(),
            allow_hash_redirects: true,
            submit_search_keywords: false,
            locale: String::new(),
        }
    }
}

fn portable_dir_for(exe: &Path) -> Option<PathBuf> {
    let base = exe.parent()?;
    base.join("portable.flag")
        .is_file()
        .then(|| base.join("data"))
}

pub fn data_dir() -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = portable_dir_for(&exe) {
            return dir;
        }
    }
    dirs::data_local_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join("winapp-updater")
}

pub fn load_settings(dir: &Path) -> Settings {
    let path = dir.join("settings.json");
    fs::read_to_string(path)
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

pub fn save_json<T: Serialize>(dir: &Path, name: &str, value: &T) -> io::Result<()> {
    fs::create_dir_all(dir)?;
    let mut tmp = NamedTempFile::new_in(dir)?;
    serde_json::to_writer_pretty(tmp.as_file_mut(), value).map_err(io::Error::other)?;
    tmp.as_file_mut().sync_all()?;
    tmp.persist(dir.join(name)).map_err(|e| e.error)?;
    Ok(())
}

pub fn save_settings(dir: &Path, settings: &Settings) -> io::Result<()> {
    save_json(dir, "settings.json", settings)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn portable_marker_uses_data_beside_the_executable() {
        let dir = tempfile::tempdir().unwrap();
        let exe = dir.path().join("winapp-updater.exe");
        std::fs::write(&exe, b"").unwrap();
        std::fs::write(dir.path().join("portable.flag"), b"").unwrap();
        assert_eq!(portable_dir_for(&exe), Some(dir.path().join("data")));
    }

    #[test]
    fn without_marker_no_portable_dir_is_used() {
        let dir = tempfile::tempdir().unwrap();
        let exe = dir.path().join("winapp-updater.exe");
        std::fs::write(&exe, b"").unwrap();
        assert!(portable_dir_for(&exe).is_none());
    }
}
