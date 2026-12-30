use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use base64::Engine;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tauri::{AppHandle, Emitter, Manager, State};

use crate::catalog;
use crate::download::guard::DownloadPolicy;
use crate::download::registry::DownloadRegistry;
use crate::error::AppError;
use crate::install;
use crate::orchestrate::{build_report, build_scan_only_report, UpdateReport};
use crate::scan::path_key;
use crate::scan::registry::{build_apps, scan_registry};
use crate::scan::shortcuts::{build_portable_apps, scan_desktop_shortcuts};
use crate::state::{data_dir, load_settings, save_settings as persist_settings, Settings};
use crate::types::{Catalog, CatalogEntry, LocalApp};
use crate::verify::{
    signature_policy, signed_by_expected, verify_signature, SignaturePolicy, SignatureStatus,
};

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

fn ensure_install_supported(portable: bool) -> Result<(), AppError> {
    if portable {
        return Err(AppError::new(
            "E_INSTALL_PORTABLE",
            "便携版不支持自动安装，请下载安装包后手动解压覆盖。",
        ));
    }
    Ok(())
}

fn catalog_base_url(value: &str) -> Result<String, AppError> {
    crate::net::validate_catalog_url(value).map_err(|err| AppError::new("E_CATALOG_URL", err))?;
    let trimmed = value.trim().trim_end_matches('/');
    let base = trimmed
        .strip_suffix("/index.json")
        .ok_or_else(|| AppError::new("E_CATALOG_URL", "目录地址必须指向 index.json"))?;
    Ok(base.to_string())
}

fn download_dir(data_dir: &Path, key: &str, version: &str) -> PathBuf {
    data_dir
        .join("downloads")
        .join(sanitize_path_component(&key.replace('/', "_")))
        .join(sanitize_path_component(version))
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
        .map_err(|e| AppError::new("E_DOWNLOAD_IO", e.to_string()))?
        .len();
    if let Some(expected) = entry.download.size {
        if length != expected {
            let _ = std::fs::remove_file(path);
            return Err(AppError::new(
                "E_DOWNLOAD_SIZE",
                format!("size mismatch: expected {expected}, got {length}"),
            ));
        }
    }
    if let Some(expected) = &entry.download.sha256 {
        let digest = match hash_file(path) {
            Ok(digest) => digest,
            Err(err) => {
                let _ = std::fs::remove_file(path);
                return Err(AppError::new("E_DOWNLOAD_IO", err.to_string()));
            }
        };
        if !digest.eq_ignore_ascii_case(expected) {
            let _ = std::fs::remove_file(path);
            return Err(AppError::new("E_DOWNLOAD_HASH", "sha256 mismatch"));
        }
    }
    Ok(())
}

fn enforce_signature(
    path: &Path,
    policy: SignaturePolicy,
    signer_subjects: &[String],
) -> Result<(), AppError> {
    if policy != SignaturePolicy::Required {
        return Ok(());
    }
    match verify_signature(path) {
        Ok(info) if info.status == SignatureStatus::Valid => {
            if signed_by_expected(&info, signer_subjects) {
                Ok(())
            } else {
                let _ = std::fs::remove_file(path);
                Err(AppError::new(
                    "E_DOWNLOAD_SIGNATURE",
                    "数字签名证书主体与目录声明不一致，文件已删除。",
                ))
            }
        }
        Ok(info) => {
            let _ = std::fs::remove_file(path);
            Err(AppError::new(
                "E_DOWNLOAD_SIGNATURE",
                signature_message(info.status),
            ))
        }
        Err(err) => {
            let _ = std::fs::remove_file(path);
            Err(AppError::new(
                "E_DOWNLOAD_SIGNATURE",
                format!("无法校验数字签名：{err}"),
            ))
        }
    }
}

fn signature_preflight(
    require_signature: bool,
    entry: &CatalogEntry,
    action: &str,
) -> Result<SignaturePolicy, AppError> {
    let policy = signature_policy(
        require_signature,
        &entry.download,
        &entry.match_info.signer_subjects,
    );
    if policy == SignaturePolicy::MissingHash {
        return Err(AppError::new(
            "E_DOWNLOAD_UNVERIFIED",
            format!("目录未要求数字签名且缺少 SHA-256，无法安全{action}。请打开官网手动安装。"),
        ));
    }
    Ok(policy)
}

fn signature_message(status: SignatureStatus) -> &'static str {
    match status {
        SignatureStatus::NotSigned => {
            "安装包没有数字签名，且目录未允许此应用豁免验签；文件已删除。请打开官网手动安装。"
        }
        SignatureStatus::Invalid => "安装包数字签名无效，文件已删除。",
        SignatureStatus::Valid => "",
    }
}

pub struct AppState {
    pub data_dir: PathBuf,
    pub settings: Mutex<Settings>,
    pub catalog: Mutex<Option<Catalog>>,
    pub apps: Mutex<Vec<LocalApp>>,
    pub downloads: DownloadRegistry,
    pub download_slots: Arc<tokio::sync::Semaphore>,
    pub verified: Mutex<HashMap<String, PathBuf>>,
}

impl AppState {
    pub fn new() -> Self {
        let dir = data_dir();
        let settings = load_settings(&dir);
        let concurrency = settings.download_concurrency.clamp(1, 8) as usize;
        Self {
            data_dir: dir,
            settings: Mutex::new(settings),
            catalog: Mutex::new(None),
            apps: Mutex::new(Vec::new()),
            downloads: DownloadRegistry::new(),
            download_slots: Arc::new(tokio::sync::Semaphore::new(concurrency)),
            verified: Mutex::new(HashMap::new()),
        }
    }
}

impl Default for AppState {
    fn default() -> Self {
        Self::new()
    }
}

fn resize_download_slots(slots: &tokio::sync::Semaphore, old: u32, new: u32) {
    let old = old.clamp(1, 8);
    let new = new.clamp(1, 8);
    if new > old {
        slots.add_permits((new - old) as usize);
    } else if new < old {
        for _ in 0..(old - new) {
            match slots.try_acquire() {
                Ok(permit) => permit.forget(),
                Err(_) => break,
            }
        }
    }
}

#[derive(Serialize)]
pub struct ScanResult {
    pub apps: Vec<LocalApp>,
    pub filtered: usize,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct SiteSubmission {
    pub display_name: String,
    pub url: String,
    pub publisher: Option<String>,
    pub product_name: Option<String>,
    pub exe_name: Option<String>,
    pub version: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct SiteSubmissionResult {
    pub request_id: String,
    pub status: String,
}

#[tauri::command]
pub fn get_settings(state: State<'_, AppState>) -> Settings {
    state.settings.lock().unwrap().clone()
}

#[derive(Debug, Clone, Serialize)]
pub struct LanguagePack {
    pub code: String,
    pub name: String,
    pub base: String,
    pub translations: BTreeMap<String, String>,
}

fn valid_locale_code(code: &str) -> bool {
    let len = code.len();
    (2..=32).contains(&len)
        && code.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')
        && !code.starts_with('-')
        && !code.ends_with('-')
}

fn parse_language_pack(text: &str) -> Option<LanguagePack> {
    let value: serde_json::Value = serde_json::from_str(text).ok()?;
    let object = value.as_object()?;
    if object.get("schema_version")?.as_u64()? != 1 {
        return None;
    }
    let code = object.get("code")?.as_str()?.to_string();
    if !valid_locale_code(&code) {
        return None;
    }
    let name = object.get("name")?.as_str()?.trim().to_string();
    if name.is_empty() || name.chars().count() > 120 {
        return None;
    }
    let base = object
        .get("base")
        .and_then(|value| value.as_str())
        .unwrap_or("en")
        .to_string();
    if !base.is_empty() && !valid_locale_code(&base) {
        return None;
    }
    let translations = object.get("translations")?.as_object()?;
    if translations.len() > 2000 {
        return None;
    }
    let mut map = BTreeMap::new();
    for (key, value) in translations {
        if key.is_empty()
            || key.chars().count() > 200
            || matches!(key.as_str(), "__proto__" | "constructor" | "prototype")
        {
            return None;
        }
        let text = value.as_str()?;
        if text.chars().count() > 2000 || text.contains('\u{0}') {
            return None;
        }
        map.insert(key.clone(), text.to_string());
    }
    Some(LanguagePack {
        code,
        name,
        base,
        translations: map,
    })
}

fn load_language_packs_from(dir: &Path) -> Vec<LanguagePack> {
    let Ok(entries) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut packs = Vec::new();
    let mut seen = HashSet::new();
    for entry in entries.flatten() {
        let path = entry.path();
        if path.extension().and_then(|ext| ext.to_str()) != Some("json") {
            continue;
        }
        if fs::metadata(&path).map(|meta| meta.len()).unwrap_or(0) > 256 * 1024 {
            continue;
        }
        let Ok(text) = fs::read_to_string(&path) else {
            continue;
        };
        let Some(pack) = parse_language_pack(&text) else {
            continue;
        };
        if !seen.insert(pack.code.clone()) {
            continue;
        }
        packs.push(pack);
    }
    packs.sort_by(|a, b| a.code.cmp(&b.code));
    packs
}

#[tauri::command]
pub fn load_language_packs(state: State<'_, AppState>) -> Vec<LanguagePack> {
    load_language_packs_from(&state.data_dir.join("lang"))
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct AppFilter {
    #[serde(default)]
    pub path_prefixes: Vec<String>,
    #[serde(default)]
    pub exe_names: Vec<String>,
    #[serde(default)]
    pub name_patterns: Vec<String>,
}

fn bundled_app_filter() -> AppFilter {
    serde_json::from_str(include_str!("../default_filter.json")).unwrap_or_default()
}

#[tauri::command]
pub async fn load_app_filter(state: State<'_, AppState>) -> Result<AppFilter, String> {
    let settings = state.settings.lock().unwrap().clone();
    let cache_path = state.data_dir.join("filter.json");
    let cached = fs::read_to_string(&cache_path)
        .ok()
        .and_then(|text| serde_json::from_str::<AppFilter>(&text).ok());
    if settings.api_url.trim().is_empty() {
        return Ok(cached.unwrap_or_else(bundled_app_filter));
    }
    let url = format!(
        "{}/api/filter-list",
        settings.api_url.trim().trim_end_matches('/')
    );
    let client = match crate::net::build_client(&settings.proxy_url, Duration::from_secs(8)) {
        Ok(client) => client,
        Err(_) => return Ok(cached.unwrap_or_else(bundled_app_filter)),
    };
    match client.get(url).send().await {
        Ok(response) if response.status().is_success() => {
            match response.json::<AppFilter>().await {
                Ok(filter) => {
                    let _ = fs::write(
                        &cache_path,
                        serde_json::to_vec_pretty(&filter).unwrap_or_default(),
                    );
                    Ok(filter)
                }
                Err(_) => Ok(cached.unwrap_or_else(bundled_app_filter)),
            }
        }
        _ => Ok(cached.unwrap_or_else(bundled_app_filter)),
    }
}

#[cfg(test)]
mod language_pack_tests {
    use super::parse_language_pack;

    #[test]
    fn accepts_valid_pack() {
        let pack = parse_language_pack(
            r#"{"schema_version":1,"code":"fr","name":"Français","base":"en","translations":{"设置":"Paramètres"}}"#,
        )
        .expect("valid pack");
        assert_eq!(pack.code, "fr");
        assert_eq!(pack.translations.get("设置").unwrap(), "Paramètres");
    }

    #[test]
    fn rejects_bad_locale_code() {
        assert!(parse_language_pack(
            r#"{"schema_version":1,"code":"../evil","name":"Bad","translations":{}}"#
        )
        .is_none());
    }

    #[test]
    fn rejects_prototype_keys() {
        assert!(parse_language_pack(
            r#"{"schema_version":1,"code":"fr","name":"Bad","translations":{"__proto__":"x"}}"#
        )
        .is_none());
    }

    #[test]
    fn rejects_wrong_schema() {
        assert!(parse_language_pack(
            r#"{"schema_version":2,"code":"fr","name":"Bad","translations":{}}"#
        )
        .is_none());
    }
}

#[tauri::command]
pub fn save_settings(state: State<'_, AppState>, settings: Settings) -> Result<(), AppError> {
    if !settings.proxy_url.trim().is_empty() {
        crate::net::validate_proxy_url(settings.proxy_url.trim())
            .map_err(|e| AppError::new("E_PROXY", e))?;
    }
    crate::net::validate_api_url(settings.api_url.trim())
        .map_err(|e| AppError::new("E_API_URL", e))?;
    crate::net::validate_catalog_url(&settings.catalog_url)
        .map_err(|e| AppError::new("E_CATALOG_URL", e))?;
    let previous = state.settings.lock().unwrap().clone();
    let catalog_url_changed = previous.catalog_url != settings.catalog_url;
    persist_settings(&state.data_dir, &settings)
        .map_err(|e| AppError::new("E_STATE", e.to_string()))?;
    if catalog_url_changed {
        *state.catalog.lock().unwrap() = None;
        let _ = std::fs::remove_dir_all(state.data_dir.join("catalog"));
    }
    resize_download_slots(
        &state.download_slots,
        previous.download_concurrency,
        settings.download_concurrency,
    );
    *state.settings.lock().unwrap() = settings;
    Ok(())
}

fn scan_local_apps() -> Result<ScanResult, AppError> {
    let raw = scan_registry().map_err(|e| AppError::new("E_SCAN_REGISTRY", e.to_string()))?;
    let (mut apps, filtered) = build_apps(raw);
    let seen_exes: HashSet<String> = apps
        .iter()
        .filter_map(|a| a.exe_path.as_ref())
        .map(|p| path_key(p))
        .filter(|key| !key.is_empty())
        .collect();
    let seen_locations: HashSet<String> = apps
        .iter()
        .filter_map(|a| a.install_path.as_ref())
        .map(|p| path_key(p))
        .filter(|key| !key.is_empty())
        .collect();
    if let Ok(infos) = scan_desktop_shortcuts() {
        let (portable, skipped) = build_portable_apps(infos, &seen_exes, &seen_locations);
        apps.extend(portable);
        Ok(ScanResult {
            apps,
            filtered: filtered + skipped,
        })
    } else {
        Ok(ScanResult { apps, filtered })
    }
}

async fn scan_local_apps_async() -> Result<ScanResult, AppError> {
    tauri::async_runtime::spawn_blocking(scan_local_apps)
        .await
        .map_err(|err| AppError::new("E_SCAN_REGISTRY", err.to_string()))?
}

#[tauri::command]
pub async fn scan_apps(state: State<'_, AppState>) -> Result<ScanResult, AppError> {
    let scan = scan_local_apps_async().await?;
    *state.apps.lock().unwrap() = scan.apps.clone();
    Ok(scan)
}

#[tauri::command]
pub async fn check_updates(
    app: AppHandle,
    state: State<'_, AppState>,
    force_catalog_refresh: bool,
) -> Result<UpdateReport, AppError> {
    let settings = state.settings.lock().unwrap().clone();
    let mut catalog_error = None;
    let catalog_base = if settings.catalog_url.trim().is_empty() {
        catalog_error = Some("请先在设置中填写目录地址".into());
        None
    } else {
        match catalog_base_url(&settings.catalog_url) {
            Ok(base) => Some(base),
            Err(err) => {
                catalog_error = Some(err.message);
                None
            }
        }
    };
    let cache_dir = state.data_dir.join("catalog");
    let cache_is_fresh = catalog::cache_timestamp(&cache_dir)
        .and_then(|time| time.elapsed().ok())
        .map(|age| age < Duration::from_secs(24 * 3600))
        .unwrap_or(false);
    let keyring = catalog::keyring();
    let cached = if catalog_base.is_some() {
        catalog::load_cached(&cache_dir, &keyring).ok()
    } else {
        None
    };
    let should_fetch =
        catalog_base.is_some() && (force_catalog_refresh || !cache_is_fresh || cached.is_none());
    let anchor_path = catalog::anchor_file(&state.data_dir);
    let refreshed = if should_fetch {
        let base = catalog_base.clone().unwrap();
        match catalog::fetch_catalog(
            &base,
            &keyring,
            &cache_dir,
            &anchor_path,
            &settings.proxy_url,
        )
        .await
        {
            Ok(catalog) => {
                let _ = app.emit("catalog://updated", &catalog.index.generated_at);
                Some(catalog)
            }
            Err(err) => {
                let message = err.to_string();
                let _ = app.emit("log://warning", &message);
                catalog_error = Some(message);
                cached.clone().or_else(|| {
                    if catalog_base.is_some() {
                        state.catalog.lock().unwrap().clone()
                    } else {
                        None
                    }
                })
            }
        }
    } else if catalog_base.is_some() {
        cached.or_else(|| state.catalog.lock().unwrap().clone())
    } else {
        None
    };

    let Some(catalog) = refreshed else {
        let started = Instant::now();
        let scan = scan_local_apps_async().await?;
        *state.apps.lock().unwrap() = scan.apps.clone();
        let mut report = build_scan_only_report(&scan.apps, catalog_error);
        report.scanned = scan.apps.len();
        report.filtered = scan.filtered;
        report.scan_ms = started.elapsed().as_millis() as u64;
        return Ok(report);
    };
    *state.catalog.lock().unwrap() = Some(catalog.clone());

    let started = Instant::now();
    let scan = scan_local_apps_async().await?;
    *state.apps.lock().unwrap() = scan.apps.clone();
    let mut report = build_report(&scan.apps, &catalog, &settings.skip_versions);
    report.scanned = scan.apps.len();
    report.filtered = scan.filtered;
    report.scan_ms = started.elapsed().as_millis() as u64;
    report.catalog_error = catalog_error;
    Ok(report)
}

#[tauri::command]
pub async fn load_catalog(state: State<'_, AppState>) -> Result<Vec<CatalogEntry>, AppError> {
    let settings = state.settings.lock().unwrap().clone();
    let url = settings.catalog_url.trim();
    if url.is_empty() {
        return Err(AppError::new(
            "E_CATALOG_CONFIG",
            "请先在设置中填写目录地址",
        ));
    }
    let base = catalog_base_url(url)?;
    let cache_dir = state.data_dir.join("catalog");
    let keyring = catalog::keyring();
    let cached = catalog::load_cached(&cache_dir, &keyring).ok();
    let cache_is_fresh = catalog::cache_timestamp(&cache_dir)
        .and_then(|time| time.elapsed().ok())
        .map(|age| age < Duration::from_secs(24 * 3600))
        .unwrap_or(false);
    let anchor_path = catalog::anchor_file(&state.data_dir);
    let catalog = if cache_is_fresh {
        cached.ok_or_else(|| AppError::new("E_CATALOG_CACHE", "目录缓存不可用"))?
    } else {
        match catalog::fetch_catalog(
            &base,
            &keyring,
            &cache_dir,
            &anchor_path,
            &settings.proxy_url,
        )
        .await
        {
            Ok(catalog) => catalog,
            Err(err) => {
                cached.ok_or_else(|| AppError::new("E_CATALOG_NETWORK", err.to_string()))?
            }
        }
    };
    *state.catalog.lock().unwrap() = Some(catalog.clone());
    Ok(catalog.entries)
}

#[tauri::command]
pub async fn record_search_keyword(
    state: State<'_, AppState>,
    query: String,
) -> Result<(), AppError> {
    let settings = state.settings.lock().unwrap().clone();
    if !settings.submit_search_keywords {
        return Ok(());
    }
    let base = settings.api_url.trim().trim_end_matches('/');
    let query = query.trim().to_string();
    if base.is_empty() || query.is_empty() {
        return Ok(());
    }
    let client = crate::net::build_client(&settings.proxy_url, Duration::from_secs(20))
        .map_err(|e| AppError::new("E_PROXY", e))?;
    let response = client
        .post(format!("{base}/api/search-keywords"))
        .json(&serde_json::json!({ "query": query }))
        .send()
        .await
        .map_err(|e| AppError::new("E_KEYWORD_REPORT", e.to_string()))?;
    if response.status().is_success() {
        Ok(())
    } else {
        Err(AppError::new(
            "E_KEYWORD_REPORT",
            format!("{}", response.status()),
        ))
    }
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
    let dir = download_dir(&state.data_dir, &entry.key, &version);
    let Some(task) = state.downloads.start(&entry.key) else {
        return Err(AppError::new(
            "E_DOWNLOAD_BUSY",
            "a download for this app is already running",
        ));
    };
    let cancel = task.cancel_flag();
    let _task = task;
    let _permit = state
        .download_slots
        .clone()
        .acquire_owned()
        .await
        .map_err(|_| AppError::new("E_DOWNLOAD_BUSY", "download queue closed"))?;
    if cancel.load(Ordering::Relaxed) {
        return Err(AppError::new("E_DOWNLOAD_CANCELLED", "download cancelled"));
    }
    state.verified.lock().unwrap().remove(&key);
    let download_policy = DownloadPolicy {
        allowed_hosts: entry.allowed_hosts.clone(),
        allow_loopback: false,
        allow_public_redirects: settings.allow_hash_redirects && entry.download.sha256.is_some(),
    };
    let policy = signature_preflight(settings.require_signature, &entry, "下载")?;
    let handle = app.clone();
    let state_key = entry.key.clone();
    let event_key = key.clone();
    let _ = app.emit(
        "download://state",
        serde_json::json!({ "key": event_key, "state": "downloading" }),
    );
    let result = crate::download::download(
        &entry,
        &download_policy,
        &dir,
        &settings.proxy_url,
        &cancel,
        move |received, total| {
            let _ = handle.emit(
                "download://progress",
                serde_json::json!({
                    "key": state_key, "received": received, "total": total
                }),
            );
        },
    )
    .await;
    let path = match result {
        Ok(path) => path,
        Err(err) => {
            let code = err.code();
            let _ = app.emit(
                "download://state",
                serde_json::json!({ "key": event_key, "state": "failed" }),
            );
            let message = if code == "E_DOWNLOAD_HOST" {
                format!("{err}。请打开官网手动下载，或联系维护者补充官方 CDN 域名。")
            } else {
                err.to_string()
            };
            return Err(AppError::new(code, message));
        }
    };
    if policy == SignaturePolicy::Required {
        let _ = app.emit(
            "download://state",
            serde_json::json!({ "key": key, "state": "verifying" }),
        );
        let verify_path = path.clone();
        let signer_subjects = entry.match_info.signer_subjects.clone();
        let verification = tauri::async_runtime::spawn_blocking(move || {
            enforce_signature(&verify_path, policy, &signer_subjects)
        })
        .await;
        let verification = match verification {
            Ok(result) => result,
            Err(err) => {
                let _ = std::fs::remove_file(&path);
                let _ = app.emit(
                    "download://state",
                    serde_json::json!({ "key": key, "state": "failed" }),
                );
                return Err(AppError::new(
                    "E_DOWNLOAD_SIGNATURE",
                    format!("数字签名校验任务失败：{err}"),
                ));
            }
        };
        if let Err(err) = verification {
            let _ = app.emit(
                "download://state",
                serde_json::json!({ "key": key, "state": "failed" }),
            );
            return Err(err);
        }
    }
    if let Some(key_dir) = dir.parent() {
        if let Err(err) = crate::download::prune_other_versions(key_dir, &dir) {
            tracing::warn!(?err, "failed to prune old downloads");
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
pub fn install_update(
    app: AppHandle,
    state: State<'_, AppState>,
    key: String,
    portable: bool,
) -> Result<(), AppError> {
    ensure_install_supported(portable)?;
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
    let require_signature = state.settings.lock().unwrap().require_signature;

    let handle = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let result = (|| -> Result<(), AppError> {
            verify_downloaded_file(&file, &entry)?;
            let policy = match signature_preflight(require_signature, &entry, "安装") {
                Ok(policy) => policy,
                Err(err) => {
                    let _ = std::fs::remove_file(&file);
                    return Err(err);
                }
            };
            enforce_signature(&file, policy, &entry.match_info.signer_subjects)?;
            install::launch_installer(&file, &kind).map_err(|err| {
                let code = err.code();
                AppError::new(code, err.to_string())
            })
        })();

        if result.is_err() {
            if let Some(state) = handle.try_state::<AppState>() {
                state.verified.lock().unwrap().remove(&key);
            }
        }
        let payload = match result {
            Ok(()) => serde_json::json!({
                "key": key,
                "ok": true,
                "code": null,
                "message": null,
                "rescan": true,
            }),
            Err(err) => serde_json::json!({
                "key": key,
                "ok": false,
                "code": err.code,
                "message": err.message,
                "rescan": false,
            }),
        };
        let _ = handle.emit("install://result", payload);
    });

    Ok(())
}

#[tauri::command]
pub fn uninstall_app(
    app: AppHandle,
    state: State<'_, AppState>,
    local_id: String,
) -> Result<(), AppError> {
    let (target, registry_installs, data_dir, portable_dir) = {
        let apps = state.apps.lock().unwrap();
        let target = apps
            .iter()
            .find(|item| item.local_id == local_id)
            .cloned()
            .ok_or_else(|| AppError::new("E_UNINSTALL_MISSING", "请先重新扫描应用列表"))?;
        let registry_installs: Vec<PathBuf> = apps
            .iter()
            .filter(|item| item.source == crate::types::Source::Registry)
            .filter_map(|item| item.install_path.clone())
            .collect();
        let portable_dir = if target.source == crate::types::Source::Shortcut {
            let Some(dir) = target.install_path.as_deref() else {
                return Err(AppError::new(
                    "E_UNINSTALL_MISSING",
                    "找不到便携版安装目录，请重新扫描",
                ));
            };
            if crate::uninstall::portable_dir_is_shared(&target.local_id, dir, &apps) {
                return Err(AppError::new(
                    "E_UNINSTALL_UNSAFE",
                    "该目录包含其他便携应用，已阻止自动删除，请手动处理。",
                ));
            }
            Some(
                crate::uninstall::canonicalize_portable_dir(dir)
                    .map_err(|reason| AppError::new("E_UNINSTALL_UNSAFE", reason))?,
            )
        } else {
            None
        };
        (
            target,
            registry_installs,
            state.data_dir.clone(),
            portable_dir,
        )
    };

    let handle = app.clone();
    let event_id = local_id.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let result = match target.source {
            crate::types::Source::Registry => target
                .uninstall_string
                .as_deref()
                .and_then(crate::uninstall::parse_uninstall_command)
                .map(|command| {
                    crate::uninstall::launch_uninstaller(&command.program, command.args.as_deref())
                })
                .unwrap_or(Err(crate::error::UninstallError::Missing)),
            crate::types::Source::Shortcut => {
                let Some(dir) = portable_dir.as_deref() else {
                    return emit_uninstall_result(
                        &handle,
                        event_id,
                        Err(crate::error::UninstallError::Missing),
                    );
                };
                match crate::uninstall::is_safe_portable_path(dir, &registry_installs, &data_dir) {
                    Ok(()) if dir.is_dir() => crate::uninstall::run_portable_uninstall(dir),
                    Ok(()) => Err(crate::error::UninstallError::Io("安装目录不存在".into())),
                    Err(reason) => Err(crate::error::UninstallError::Unsafe(reason)),
                }
            }
        };
        emit_uninstall_result(&handle, event_id, result);
    });
    Ok(())
}

fn emit_uninstall_result(
    app: &AppHandle,
    local_id: String,
    result: Result<(), crate::error::UninstallError>,
) {
    let payload = match result {
        Ok(()) => serde_json::json!({
            "local_id": local_id,
            "ok": true,
            "code": null,
            "message": null,
            "rescan": true,
        }),
        Err(err) => serde_json::json!({
            "local_id": local_id,
            "ok": false,
            "code": err.code(),
            "message": err.to_string(),
            "rescan": false,
        }),
    };
    let _ = app.emit("uninstall://result", payload);
}

#[tauri::command]
pub fn cancel_download(state: State<'_, AppState>, key: String) -> Result<(), AppError> {
    state.downloads.cancel(&key);
    Ok(())
}

#[tauri::command]
pub async fn submit_site_request(
    state: State<'_, AppState>,
    submission: SiteSubmission,
) -> Result<SiteSubmissionResult, AppError> {
    let settings = state.settings.lock().unwrap().clone();
    let base = settings.api_url.trim().trim_end_matches('/');
    if base.is_empty() {
        return Err(AppError::new(
            "E_SUBMIT_CONFIG",
            "请先在设置中填写 API 地址",
        ));
    }
    if !submission.url.trim().starts_with("https://") {
        return Err(AppError::new("E_SUBMIT_INVALID", "官网地址必须使用 HTTPS"));
    }
    let client = crate::net::build_client(&settings.proxy_url, Duration::from_secs(20))
        .map_err(|e| AppError::new("E_PROXY", e))?;
    let response = client
        .post(format!("{base}/api/site-requests"))
        .json(&submission)
        .send()
        .await
        .map_err(|e| AppError::new("E_SUBMIT_NETWORK", e.to_string()))?;
    let status = response.status();
    if status.is_success() {
        return response
            .json::<SiteSubmissionResult>()
            .await
            .map_err(|e| AppError::new("E_SUBMIT_NETWORK", e.to_string()));
    }
    let code = match status.as_u16() {
        400 => "E_SUBMIT_INVALID",
        429 => "E_SUBMIT_RATE_LIMIT",
        503 => "E_SUBMIT_BUSY",
        _ => "E_SUBMIT_NETWORK",
    };
    let message = response.text().await.unwrap_or_default();
    Err(AppError::new(code, format!("{status}: {message}")))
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
pub fn open_download_dir(state: State<'_, AppState>, key: String) -> Result<(), AppError> {
    let catalog = state
        .catalog
        .lock()
        .unwrap()
        .clone()
        .ok_or_else(|| AppError::new("E_OPEN", "catalog not loaded"))?;
    let entry = catalog
        .entries
        .iter()
        .find(|entry| entry.key == key)
        .ok_or_else(|| AppError::new("E_OPEN", "entry not found"))?;
    let version = entry
        .latest
        .version
        .clone()
        .unwrap_or_else(|| "unknown".into());
    let dir = download_dir(&state.data_dir, &entry.key, &version);
    if !dir.exists() {
        return Err(AppError::new("E_OPEN", "下载目录不存在，请先下载安装包。"));
    }
    open::that(dir).map_err(|err| AppError::new("E_OPEN", err.to_string()))
}

#[tauri::command]
pub async fn get_app_icon(
    state: State<'_, AppState>,
    name: Option<String>,
    path: Option<String>,
    site: Option<String>,
) -> Result<Option<String>, AppError> {
    let data_dir = state.data_dir.clone();
    let proxy_url = state.settings.lock().unwrap().proxy_url.clone();
    let bytes = crate::icons::load_icon(
        &data_dir,
        name.as_deref(),
        path.as_deref(),
        site.as_deref(),
        &proxy_url,
    )
    .await;
    Ok(bytes.map(|png| {
        format!(
            "data:image/png;base64,{}",
            base64::engine::general_purpose::STANDARD.encode(png)
        )
    }))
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

    pub(super) fn entry(size: Option<u64>, sha256: Option<String>) -> CatalogEntry {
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

    #[tokio::test]
    async fn resizes_download_slots() {
        let slots = tokio::sync::Semaphore::new(2);
        resize_download_slots(&slots, 2, 4);
        assert_eq!(slots.available_permits(), 4);
        resize_download_slots(&slots, 4, 1);
        assert_eq!(slots.available_permits(), 1);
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

    #[test]
    fn catalog_base_requires_https_index_url() {
        assert_eq!(
            catalog_base_url("https://apps.mibcxb.org/current/index.json").unwrap(),
            "https://apps.mibcxb.org/current"
        );
        assert_eq!(
            catalog_base_url("http://127.0.0.1:8080/index.json").unwrap(),
            "http://127.0.0.1:8080"
        );
        assert!(catalog_base_url("").is_err());
        assert!(catalog_base_url("http://apps.mibcxb.org/current/index.json").is_err());
        assert!(catalog_base_url("https://apps.mibcxb.org/current").is_err());
        assert!(catalog_base_url("not a url").is_err());
    }
}

#[cfg(test)]
mod signature_policy_tests {
    use super::tests::entry;
    use super::*;

    #[test]
    fn exempt_policy_keeps_file_without_running_authenticode() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("setup.exe");
        std::fs::write(&path, b"demo").unwrap();
        assert!(enforce_signature(&path, SignaturePolicy::Exempt, &[]).is_ok());
        assert!(path.exists());
    }

    #[test]
    fn skipped_policy_keeps_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("setup.exe");
        std::fs::write(&path, b"demo").unwrap();
        assert!(enforce_signature(&path, SignaturePolicy::Skipped, &[]).is_ok());
        assert!(path.exists());
    }

    #[test]
    fn preflight_refuses_exempt_entry_without_hash() {
        let e = entry(None, None);
        let err = signature_preflight(true, &e, "下载").unwrap_err();
        assert_eq!(err.code, "E_DOWNLOAD_UNVERIFIED");
    }

    #[test]
    fn rejects_portable_install() {
        let err = ensure_install_supported(true).unwrap_err();
        assert_eq!(err.code, "E_INSTALL_PORTABLE");
        assert!(ensure_install_supported(false).is_ok());
    }

    #[test]
    fn preflight_allows_exempt_entry_with_hash() {
        let e = entry(Some(10), Some("abc".into()));
        assert_eq!(
            signature_preflight(true, &e, "下载").unwrap(),
            SignaturePolicy::Exempt
        );
    }
}
