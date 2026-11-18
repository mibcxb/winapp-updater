use std::collections::BTreeMap;

const SYSTEM_PUBLISHERS: &[&str] = &["microsoft", "microsoft corporation", "windows", "oem"];
const BUILTIN_NAMES: &[&str] = &[
    "microsoft visual c++",
    ".net framework",
    "windows sdk",
    "windows software development kit",
    "microsoft edge update",
    "microsoft edge webview2 runtime",
    "windows driver package",
];

pub fn is_kb_name(name: &str) -> bool {
    let upper = name.to_uppercase();
    upper.starts_with("KB") && upper[2..].chars().all(|c| c.is_ascii_digit()) && upper.len() >= 8
}

fn publisher_is_system(value: &str) -> bool {
    let lower = value.trim().to_lowercase();
    SYSTEM_PUBLISHERS.contains(&lower.as_str())
}

fn path_is_system(value: &str) -> bool {
    let lower = value.to_lowercase();
    lower.contains(r"\windows\")
        || lower.contains(r"\windowsapps")
        || lower.contains(r"\common files")
}

pub fn filter_key(values: &BTreeMap<String, String>) -> Option<&'static str> {
    if values
        .get("SystemComponent")
        .map(|v| v == "1")
        .unwrap_or(false)
    {
        return Some("system_component");
    }
    if values.get("ParentKeyName").is_some() {
        return Some("parent_key");
    }
    if let Some(release) = values.get("ReleaseType") {
        let lower = release.to_lowercase();
        if ["update", "hotfix", "security update", "servicepack"]
            .iter()
            .any(|r| lower.contains(r))
        {
            return Some("release_type");
        }
    }
    let name = values.get("DisplayName").map(|s| s.as_str()).unwrap_or("");
    if name.is_empty() {
        return Some("missing_name");
    }
    if is_kb_name(name) {
        return Some("kb_update");
    }
    let lower_name = name.to_lowercase();
    if BUILTIN_NAMES.iter().any(|n| lower_name.contains(n)) {
        return Some("builtin_name");
    }
    let publisher = values.get("Publisher").map(|s| s.as_str()).unwrap_or("");
    if publisher_is_system(publisher) {
        let path = values
            .get("InstallLocation")
            .map(|s| s.as_str())
            .or_else(|| values.get("DisplayIcon").map(|s| s.as_str()))
            .unwrap_or("");
        if path.is_empty() || path_is_system(path) {
            return Some("microsoft_system");
        }
    }
    None
}
