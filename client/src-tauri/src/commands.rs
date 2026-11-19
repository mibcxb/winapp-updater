use std::collections::{HashMap, HashSet};
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::Serialize;
use sha2::{Digest, Sha256};
use tauri::{AppHandle, Emitter, State};

use crate::catalog;
use crate::download::guard::DownloadPolicy;
use crate::error::AppError;
use crate::install;
use crate::orchestrate::{build_report, UpdateReport};
use crate::scan::registry::{build_apps, scan_registry};
use crate::scan::shortcuts::{build_portable_apps, scan_desktop_shortcuts};
use crate::state::{data_dir, load_settings, save_settings as persist_settings, Settings};
use crate::types::{Catalog, CatalogEntry, LocalApp};
use crate::verify::{verify_signature, SignatureStatus};

fn sanitize_path_component(raw: &str) -> String {
    let mapped: String = raw
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-') {
                c
            } else {
                '_'
            }
        })
        .take(100)
        .collect();
    if mapped.is_empty() || mapped == "." || mapped == ".." {
        "_".to_string()
    } else {
        mapped
    }
}

fn hash_file(path: &Path) -> std::io::Result<String> {
    let mut file = std::fs::File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 64 * 1024];
    loop {
        let read = file.read(&mut buf)?;
        if read == 0 {
            break;
        }
        hasher.update(&buf[..read]);
    }
    Ok(hex::encode(hasher.finalize()))
}

fn verify_downloaded_file(path: &Path, entry: &CatalogEntry) -> Result<(), AppError> {
    let length = std::fs::metadata(path)
        .map_err(|e| AppError::new("E_INSTALL_LAUNCH", e.to_string()))?
        .len();
    if let Some(expected) = entry.download.size {
        if length != expected {
            let _ = std::fs::remove_file(path);
            return Err(AppError::new(
                "E_INSTALL_LAUNCH",
                format!("size mismatch: expected {expected}, got {length}"),
            ));
        }
    }
    if let Some(expected) = &entry.download.sha256 {
        let digest = match hash_file(path) {
            Ok(digest) => digest,
            Err(err) => {
                let _ = std::fs::remove_file(path);
                return Err(AppError::new("E_INSTALL_LAUNCH", err.to_string()));
            }
        };
        if !digest.eq_ignore_ascii_case(expected) {
            let _ = std::fs::remove_file(path);
            return Err(AppError::new("E_INSTALL_LAUNCH", "sha256 mismatch"));
        }
    }
    Ok(())
}

pub struct AppState {
    pub data_dir: PathBuf,
    pub settings: Mutex<Settings>,
    pub catalog: Mutex<Option<Catalog>>,
    pub cancel: Mutex<Option<Arc<AtomicBool>>>,
    pub verified: Mutex<HashMap<String, PathBuf>>,
}

impl AppState {
    pub fn new() -> Self {
        let dir = data_dir();
        let settings = load_settings(&dir);
        Self {
            data_dir: dir,
            settings: Mutex::new(settings),
            catalog: Mutex::new(None),
            cancel: Mutex::new(None),
            verified: Mutex::new(HashMap::new()),
        }
    }
}

impl Default for AppState {
    fn default() -> Self {
        Self::new()
    }
}

#[derive(Serialize)]
pub struct ScanResult {
    pub apps: Vec<LocalApp>,
    pub filtered: usize,
}

#[tauri::command]
pub fn get_settings(state: State<'_, AppState>) -> Settings {
    state.settings.lock().unwrap().clone()
}

#[tauri::command]
pub fn save_settings(state: State<'_, AppState>, settings: Settings) -> Result<(), AppError> {
    let catalog_url_changed = state.settings.lock().unwrap().catalog_url != settings.catalog_url;
    persist_settings(&state.data_dir, &settings)
        .map_err(|e| AppError::new("E_STATE", e.to_string()))?;
    if catalog_url_changed {
        *state.catalog.lock().unwrap() = None;
        let _ = std::fs::remove_dir_all(state.data_dir.join("catalog"));
    }
    *state.settings.lock().unwrap() = settings;
    Ok(())
}

#[tauri::command]
pub fn scan_apps() -> Result<ScanResult, AppError> {
    let raw = scan_registry().map_err(|e| AppError::new("E_SCAN_REGISTRY", e.to_string()))?;
    let (mut apps, filtered) = build_apps(raw);
    let seen_exes: HashSet<String> = apps
        .iter()
        .filter_map(|a| a.exe_path.as_ref())
        .map(|p| p.to_string_lossy().to_lowercase())
        .collect();
    let seen_names: HashSet<String> = apps
        .iter()
        .map(|a| crate::matcher::normalize(&a.name))
        .filter(|name| !name.is_empty())
        .collect();
    if let Ok(infos) = scan_desktop_shortcuts() {
        let (portable, skipped) = build_portable_apps(infos, &seen_exes, &seen_names);
        apps.extend(portable);
        Ok(ScanResult {
            apps,
            filtered: filtered + skipped,
        })
    } else {
        Ok(ScanResult { apps, filtered })
    }
}

#[tauri::command]
pub async fn check_updates(
    app: AppHandle,
    state: State<'_, AppState>,
    force_catalog_refresh: bool,
) -> Result<UpdateReport, AppError> {
    let settings = state.settings.lock().unwrap().clone();
    let mut catalog_error = None;
    let cache_dir = state.data_dir.join("catalog");
    let cache_is_fresh = std::fs::metadata(cache_dir.join("index.json"))
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| t.elapsed().ok())
        .map(|age| age < Duration::from_secs(24 * 3600))
        .unwrap_or(false);
    let keyring = catalog::keyring();
    let cached = catalog::load_cached(&cache_dir, &keyring).ok();
    let should_fetch = force_catalog_refresh || !cache_is_fresh || cached.is_none();
    let refreshed = if should_fetch {
        let base = settings
            .catalog_url
            .rsplit_once('/')
            .map(|(base, _)| base.to_string())
            .ok_or_else(|| AppError::new("E_CATALOG_NETWORK", "invalid catalog url"))?;
        match catalog::fetch_catalog(&base, &keyring, &cache_dir).await {
            Ok(catalog) => {
                let _ = app.emit("catalog://updated", &catalog.index.generated_at);
                Some(catalog)
            }
            Err(err) => {
                let message = err.to_string();
                let _ = app.emit("log://warning", &message);
                catalog_error = Some(message);
                cached
                    .clone()
                    .or_else(|| state.catalog.lock().unwrap().clone())
            }
        }
    } else {
        cached.or_else(|| state.catalog.lock().unwrap().clone())
    };

    let Some(catalog) = refreshed else {
        return Err(AppError::new(
            "E_CATALOG_NETWORK",
            catalog_error.clone().unwrap_or_default(),
        ));
    };
    *state.catalog.lock().unwrap() = Some(catalog.clone());

    let scan = scan_apps()?;
    let mut report = build_report(&scan.apps, &catalog, &settings.skip_versions);
    report.catalog_error = catalog_error;
    Ok(report)
}

#[tauri::command]
pub async fn download_update(
    app: AppHandle,
    state: State<'_, AppState>,
    key: String,
) -> Result<String, AppError> {
    let settings = state.settings.lock().unwrap().clone();
    let catalog = state
        .catalog
        .lock()
        .unwrap()
        .clone()
        .ok_or_else(|| AppError::new("E_CATALOG_NETWORK", "catalog not loaded"))?;
    let entry = catalog
        .entries
        .iter()
        .find(|e| e.key == key)
        .ok_or_else(|| AppError::new("E_DOWNLOAD_HOST", "entry not found"))?
        .clone();
    let version = entry
        .latest
        .version
        .clone()
        .unwrap_or_else(|| "unknown".into());
    let dir = state
        .data_dir
        .join("downloads")
        .join(sanitize_path_component(&entry.key.replace('/', "_")))
        .join(sanitize_path_component(&version));
    state.verified.lock().unwrap().remove(&key);
    let cancel = Arc::new(AtomicBool::new(false));
    *state.cancel.lock().unwrap() = Some(Arc::clone(&cancel));
    let policy = DownloadPolicy {
        allowed_hosts: entry.allowed_hosts.clone(),
        allow_loopback: false,
    };
    let handle = app.clone();
    let state_key = entry.key.clone();
    let event_key = key.clone();
    let result =
        crate::download::download(&entry, &policy, &dir, &cancel, move |received, total| {
            let _ = handle.emit(
                "download://progress",
                serde_json::json!({
                    "key": state_key, "received": received, "total": total
                }),
            );
        })
        .await;
    *state.cancel.lock().unwrap() = None;
    let path = match result {
        Ok(path) => path,
        Err(err) => {
            let _ = app.emit(
                "download://state",
                serde_json::json!({ "key": event_key, "state": "failed" }),
            );
            return Err(AppError::new("E_DOWNLOAD", err.to_string()));
        }
    };
    if settings.require_signature || entry.download.signature_required {
        match verify_signature(&path) {
            Ok(SignatureStatus::Valid) => {}
            Ok(status) => {
                let _ = std::fs::remove_file(&path);
                let _ = app.emit(
                    "download://state",
                    serde_json::json!({ "key": key, "state": "failed" }),
                );
                return Err(AppError::new("E_DOWNLOAD_SIGNATURE", format!("{status:?}")));
            }
            Err(err) => {
                let _ = std::fs::remove_file(&path);
                let _ = app.emit(
                    "download://state",
                    serde_json::json!({ "key": key, "state": "failed" }),
                );
                return Err(AppError::new("E_DOWNLOAD_SIGNATURE", err.to_string()));
            }
        }
    }
    let _ = app.emit(
        "download://state",
        serde_json::json!({ "key": key, "state": "downloaded" }),
    );
    state
        .verified
        .lock()
        .unwrap()
        .insert(entry.key.clone(), path.clone());
    Ok(path.to_string_lossy().to_string())
}

#[tauri::command]
pub async fn install_update(state: State<'_, AppState>, key: String) -> Result<(), AppError> {
    let (entry, file, kind) = {
        let catalog = state
            .catalog
            .lock()
            .unwrap()
            .clone()
            .ok_or_else(|| AppError::new("E_INSTALL_LAUNCH", "catalog not loaded"))?;
        let entry = catalog
            .entries
            .iter()
            .find(|e| e.key == key)
            .ok_or_else(|| AppError::new("E_INSTALL_LAUNCH", "entry not found"))?
            .clone();
        let kind = entry
            .download
            .file_kind
            .clone()
            .unwrap_or_else(|| "exe".into());
        let file = state
            .verified
            .lock()
            .unwrap()
            .get(&key)
            .cloned()
            .ok_or_else(|| AppError::new("E_INSTALL_LAUNCH", "installer not downloaded"))?;
        (entry, file, kind)
    };
    tokio::task::spawn_blocking(move || {
        verify_downloaded_file(&file, &entry)?;
        install::launch_installer(&file, &kind)
            .map_err(|e| AppError::new("E_INSTALL_LAUNCH", e.to_string()))
    })
    .await
    .map_err(|e| AppError::new("E_INSTALL_LAUNCH", e.to_string()))?
}

#[tauri::command]
pub fn cancel_download(state: State<'_, AppState>) -> Result<(), AppError> {
    if let Some(flag) = state.cancel.lock().unwrap().as_ref() {
        flag.store(true, Ordering::Relaxed);
    }
    Ok(())
}

#[tauri::command]
pub fn skip_version(
    state: State<'_, AppState>,
    key: String,
    version: String,
) -> Result<(), AppError> {
    let mut settings = state.settings.lock().unwrap();
    settings.skip_versions.entry(key).or_default().push(version);
    persist_settings(&state.data_dir, &settings)
        .map_err(|e| AppError::new("E_STATE", e.to_string()))
}

#[tauri::command]
pub fn unskip_version(state: State<'_, AppState>, key: String) -> Result<(), AppError> {
    let mut settings = state.settings.lock().unwrap();
    settings.skip_versions.remove(&key);
    persist_settings(&state.data_dir, &settings)
        .map_err(|e| AppError::new("E_STATE", e.to_string()))
}

#[tauri::command]
pub fn open_url(url: String) -> Result<(), AppError> {
    let parsed = url::Url::parse(&url).map_err(|_| AppError::new("E_SCHEME", "invalid url"))?;
    if parsed.scheme() != "https" {
        return Err(AppError::new("E_SCHEME", "only https allowed"));
    }
    open::that(parsed.as_str()).map_err(|e| AppError::new("E_OPEN", e.to_string()))
}

#[tauri::command]
pub fn open_log_dir() -> Result<(), AppError> {
    let dir = data_dir().join("logs");
    std::fs::create_dir_all(&dir).map_err(|e| AppError::new("E_OPEN", e.to_string()))?;
    open::that(dir).map_err(|e| AppError::new("E_OPEN", e.to_string()))
}

#[tauri::command]
pub fn get_catalog_status(state: State<'_, AppState>) -> serde_json::Value {
    let catalog = state.catalog.lock().unwrap();
    match catalog.as_ref() {
        Some(c) => serde_json::json!({
            "generated_at": c.index.generated_at,
            "apps": c.index.stats.apps,
            "key_id": c.index.signature.key_id,
        }),
        None => serde_json::json!({ "generated_at": null }),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::types::{DownloadInfo, Latest, MatchInfo};

    fn entry(size: Option<u64>, sha256: Option<String>) -> CatalogEntry {
        CatalogEntry {
            key: "demo/app".into(),
            display_name: "Demo".into(),
            aliases: vec![],
            match_info: MatchInfo {
                publisher_names: vec![],
                product_names: vec![],
                exe_names: vec![],
                signer_subjects: vec![],
            },
            official_site: "https://demo.com/".into(),
            download_page: "https://demo.com/".into(),
            latest: Latest {
                version: Some("1.0".into()),
                release_date: None,
                confidence: 1.0,
                source_url: "https://demo.com/".into(),
                verified_at: "2026-11-18T00:00:00Z".into(),
                consecutive_hits: 1,
            },
            download: DownloadInfo {
                kind: "direct".into(),
                url: Some("https://demo.com/app".into()),
                arch: None,
                file_kind: None,
                size,
                sha256,
                signature_required: false,
                install_args: None,
            },
            allowed_hosts: vec!["demo.com".into()],
            fallback_url: "https://demo.com/".into(),
            status: "active".into(),
            updated_at: "2026-11-18T00:00:00Z".into(),
        }
    }

    #[test]
    fn sanitizes_path_components() {
        assert_eq!(sanitize_path_component("google_chrome"), "google_chrome");
        assert_eq!(sanitize_path_component("1.2.3-beta"), "1.2.3-beta");
        assert_eq!(sanitize_path_component(""), "_");
        assert_eq!(sanitize_path_component("."), "_");
        assert_eq!(sanitize_path_component(".."), "_");
        assert_eq!(sanitize_path_component("../../evil"), ".._.._evil");
        assert_eq!(sanitize_path_component("/absolute/path"), "_absolute_path");
        assert_eq!(sanitize_path_component("a/b\\c:d"), "a_b_c_d");
        assert_eq!(sanitize_path_component(&"x".repeat(200)).len(), 100);
    }

    #[test]
    fn install_verification_accepts_matching_size_and_hash() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("setup.exe");
        let payload = b"installer-bytes";
        std::fs::write(&path, payload).unwrap();
        let expected = hex::encode(Sha256::digest(payload));
        let e = entry(Some(payload.len() as u64), Some(expected));
        assert!(verify_downloaded_file(&path, &e).is_ok());
        assert!(path.exists());
    }

    #[test]
    fn install_verification_rejects_size_mismatch_and_removes_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("setup.exe");
        std::fs::write(&path, b"short").unwrap();
        let e = entry(Some(10), None);
        assert!(verify_downloaded_file(&path, &e).is_err());
        assert!(!path.exists());
    }

    #[test]
    fn install_verification_rejects_hash_mismatch_and_removes_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("setup.exe");
        std::fs::write(&path, b"short").unwrap();
        let e = entry(None, Some("0".repeat(64)));
        assert!(verify_downloaded_file(&path, &e).is_err());
        assert!(!path.exists());
    }

    #[test]
    fn install_verification_compares_hash_case_insensitively() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("setup.exe");
        let payload = b"case-test";
        std::fs::write(&path, payload).unwrap();
        let expected = hex::encode(Sha256::digest(payload)).to_uppercase();
        let e = entry(Some(payload.len() as u64), Some(expected));
        assert!(verify_downloaded_file(&path, &e).is_ok());
    }
}
