use std::collections::{BTreeMap, HashSet};
use std::path::PathBuf;

use crate::error::ScanError;
use crate::types::{LocalApp, Source};

pub const UNINSTALL_PATHS: &[&str] = &[
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
];

#[derive(Debug, Clone)]
pub struct RawKey {
    pub path: String,
    pub values: BTreeMap<String, String>,
}

pub fn clean_icon_path(raw: &str) -> Option<PathBuf> {
    let trimmed = raw.trim().trim_matches('"');
    let without_index = trimmed.rsplit_once(',')
        .filter(|(_, idx)| idx.trim().parse::<i32>().is_ok())
        .map(|(path, _)| path)
        .unwrap_or(trimmed);
    let cleaned = without_index.trim().trim_matches('"');
    if cleaned.is_empty() { None } else { Some(PathBuf::from(cleaned)) }
}

pub fn build_apps(keys: Vec<RawKey>) -> (Vec<LocalApp>, usize) {
    let mut apps = Vec::new();
    let mut filtered = 0;
    let mut seen_exes: HashSet<String> = HashSet::new();
    for raw in keys {
        if crate::scan::filter::filter_key(&raw.values).is_some() {
            filtered += 1;
            continue;
        }
        let name = raw.values.get("DisplayName").cloned().unwrap_or_default();
        let exe_path = raw
            .values
            .get("DisplayIcon")
            .and_then(|v| clean_icon_path(v))
            .or_else(|| raw.values.get("InstallLocation").map(PathBuf::from));
        if let Some(path) = &exe_path {
            let normalized = path.to_string_lossy().to_lowercase();
            if !seen_exes.insert(normalized) {
                continue;
            }
        }
        apps.push(LocalApp {
            name,
            version: raw.values.get("DisplayVersion").cloned(),
            publisher: raw.values.get("Publisher").cloned(),
            product_name: None,
            exe_path,
            source: Source::Registry,
        });
    }
    (apps, filtered)
}

#[cfg(windows)]
pub fn scan_registry() -> Result<Vec<RawKey>, ScanError> {
    use winreg::enums::{HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, KEY_READ};
    use winreg::RegKey;

    let mut keys = Vec::new();
    let hives = [
        (HKEY_LOCAL_MACHINE, "HKLM"),
        (HKEY_CURRENT_USER, "HKCU"),
    ];
    for (hive, label) in hives {
        for path in UNINSTALL_PATHS {
            let root = RegKey::predef(hive);
            let Ok(uninstall) = root.open_subkey_with_flags(path, KEY_READ) else { continue; };
            for sub in uninstall.enum_keys().flatten() {
                let Ok(key) = uninstall.open_subkey_with_flags(&sub, KEY_READ) else { continue; };
                let mut values = BTreeMap::new();
                for (value_name, _) in key.enum_values().flatten() {
                    if let Ok(value) = key.get_value::<String, _>(&value_name) {
                        values.insert(value_name, value);
                    }
                }
                keys.push(RawKey { path: format!(r"{label}\{path}\{sub}"), values });
            }
        }
    }
    Ok(keys)
}

#[cfg(not(windows))]
pub fn scan_registry() -> Result<Vec<RawKey>, ScanError> {
    Err(ScanError::Registry("windows only".into()))
}
