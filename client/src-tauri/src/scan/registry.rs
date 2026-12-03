use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};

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
    let without_index = trimmed
        .rsplit_once(',')
        .filter(|(_, idx)| idx.trim().parse::<i32>().is_ok())
        .map(|(path, _)| path)
        .unwrap_or(trimmed);
    let cleaned = without_index.trim().trim_matches('"');
    if cleaned.is_empty() {
        None
    } else {
        Some(PathBuf::from(cleaned))
    }
}

pub fn build_apps(keys: Vec<RawKey>) -> (Vec<LocalApp>, usize) {
    let mut apps = Vec::new();
    let mut filtered = 0;
    let mut seen_exes: HashSet<String> = HashSet::new();
    let mut seen_names: HashSet<String> = HashSet::new();
    for raw in keys {
        if crate::scan::filter::filter_key(&raw.values).is_some() {
            filtered += 1;
            continue;
        }
        let name = raw.values.get("DisplayName").cloned().unwrap_or_default();
        let normalized_name = crate::matcher::normalize(&name);
        let exe_path = raw
            .values
            .get("DisplayIcon")
            .and_then(|v| clean_icon_path(v))
            .or_else(|| raw.values.get("InstallLocation").map(PathBuf::from));
        let normalized_exe = exe_path
            .as_ref()
            .map(|path| path.to_string_lossy().to_lowercase());
        if normalized_exe
            .as_ref()
            .is_some_and(|path| seen_exes.contains(path))
        {
            continue;
        }
        if !normalized_name.is_empty() && seen_names.contains(&normalized_name) {
            continue;
        }
        if let Some(path) = normalized_exe {
            seen_exes.insert(path);
        }
        if !normalized_name.is_empty() {
            seen_names.insert(normalized_name);
        }
        let install_path = raw
            .values
            .get("InstallLocation")
            .map(|value| value.trim().trim_matches('"'))
            .filter(|value| !value.is_empty())
            .map(|value| PathBuf::from(value.trim_end_matches(['\\', '/'])))
            .or_else(|| {
                exe_path.as_ref().map(|path| {
                    if path.is_dir() {
                        path.clone()
                    } else {
                        path.parent()
                            .map(Path::to_path_buf)
                            .unwrap_or_else(|| path.clone())
                    }
                })
            });
        let uninstall_string = raw
            .values
            .get("UninstallString")
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty());
        let local_id = exe_path
            .as_ref()
            .or(install_path.as_ref())
            .map(|path| crate::scan::path_key(path))
            .unwrap_or_else(|| {
                let normalized = crate::matcher::normalize(&name);
                if normalized.is_empty() {
                    name.to_lowercase()
                } else {
                    normalized
                }
            });
        apps.push(LocalApp {
            name,
            version: raw.values.get("DisplayVersion").cloned(),
            publisher: raw.values.get("Publisher").cloned(),
            product_name: None,
            exe_path,
            install_path,
            uninstall_string,
            local_id,
            source: Source::Registry,
        });
    }
    (apps, filtered)
}

#[cfg(windows)]
fn decode_reg_value(value: &winreg::RegValue) -> Option<String> {
    use winreg::enums::RegType;
    use winreg::types::FromRegValue;

    match value.vtype {
        RegType::REG_SZ | RegType::REG_EXPAND_SZ | RegType::REG_MULTI_SZ => {
            String::from_reg_value(value).ok()
        }
        RegType::REG_DWORD | RegType::REG_DWORD_BIG_ENDIAN => {
            u32::from_reg_value(value).ok().map(|v| v.to_string())
        }
        RegType::REG_QWORD => u64::from_reg_value(value).ok().map(|v| v.to_string()),
        _ => None,
    }
}

#[cfg(windows)]
pub fn scan_registry() -> Result<Vec<RawKey>, ScanError> {
    use winreg::enums::{HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, KEY_READ};
    use winreg::RegKey;

    let mut keys = Vec::new();
    let hives = [(HKEY_LOCAL_MACHINE, "HKLM"), (HKEY_CURRENT_USER, "HKCU")];
    for (hive, label) in hives {
        for path in UNINSTALL_PATHS {
            let root = RegKey::predef(hive);
            let Ok(uninstall) = root.open_subkey_with_flags(path, KEY_READ) else {
                continue;
            };
            for sub in uninstall.enum_keys().flatten() {
                let Ok(key) = uninstall.open_subkey_with_flags(&sub, KEY_READ) else {
                    continue;
                };
                let mut values = BTreeMap::new();
                for (value_name, value) in key.enum_values().flatten() {
                    if let Some(decoded) = decode_reg_value(&value) {
                        values.insert(value_name, decoded);
                    }
                }
                keys.push(RawKey {
                    path: format!(r"{label}\{path}\{sub}"),
                    values,
                });
            }
        }
    }
    Ok(keys)
}

#[cfg(not(windows))]
pub fn scan_registry() -> Result<Vec<RawKey>, ScanError> {
    Err(ScanError::Registry("windows only".into()))
}

#[cfg(all(test, windows))]
mod tests {
    use super::decode_reg_value;
    use winreg::enums::RegType;
    use winreg::RegValue;

    #[test]
    fn decodes_dword_to_string() {
        let value = RegValue {
            bytes: 1u32.to_ne_bytes().to_vec(),
            vtype: RegType::REG_DWORD,
        };
        assert_eq!(decode_reg_value(&value), Some("1".to_string()));
    }
}
