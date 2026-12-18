use std::cmp::Ordering;
use std::collections::{BTreeMap, HashMap};

use serde::Serialize;

use crate::matcher::{Confidence, Matcher};
use crate::types::{Catalog, LocalApp, Source};
use crate::version::compare_str;

#[derive(Debug, Clone, Serialize)]
pub struct UpdatableItem {
    pub key: String,
    pub display_name: String,
    pub local_name: String,
    pub local_version: Option<String>,
    pub latest_version: Option<String>,
    pub download_type: String,
    pub download_url: Option<String>,
    pub arch: Option<String>,
    pub size: Option<u64>,
    pub signature_required: bool,
    pub install_path: Option<String>,
    pub icon_path: Option<String>,
    pub portable: bool,
    pub instance_id: String,
    pub local_id: String,
    pub can_uninstall: bool,
    pub official_site: String,
    pub download_page: String,
    pub fallback_url: String,
    pub confidence: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct UnidentifiedItem {
    pub local: LocalApp,
    pub reason: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct UpdateReport {
    pub updatable: Vec<UpdatableItem>,
    pub up_to_date: Vec<UpdatableItem>,
    pub unidentified: Vec<UnidentifiedItem>,
    pub skipped: Vec<UpdatableItem>,
    pub catalog_generated_at: Option<String>,
    pub catalog_error: Option<String>,
    pub scanned: usize,
    pub filtered: usize,
    pub scan_ms: u64,
}

fn to_item(
    app: &LocalApp,
    entry: &crate::types::CatalogEntry,
    confidence: Confidence,
    shared_portable: bool,
) -> UpdatableItem {
    let install_path = app
        .install_path
        .as_ref()
        .or(app.exe_path.as_ref())
        .map(|path| path.to_string_lossy().to_string());
    let instance_identity = app
        .exe_path
        .as_ref()
        .or(app.install_path.as_ref())
        .map(|path| path.to_string_lossy().to_string())
        .unwrap_or_else(|| app.name.clone());
    let instance_id = format!("{}@{}", entry.key, instance_identity.to_lowercase());
    UpdatableItem {
        key: entry.key.clone(),
        display_name: entry.display_name.clone(),
        local_name: app.name.clone(),
        local_version: app.version.clone(),
        latest_version: entry.latest.version.clone(),
        download_type: entry.download.kind.clone(),
        download_url: entry.download.url.clone(),
        arch: entry.download.arch.clone(),
        size: entry.download.size,
        signature_required: entry.download.signature_required,
        install_path,
        icon_path: app
            .exe_path
            .as_ref()
            .or(app.install_path.as_ref())
            .map(|path| path.to_string_lossy().to_string()),
        portable: app.source == Source::Shortcut,
        instance_id,
        local_id: app.local_id.clone(),
        can_uninstall: app.uninstall_string.is_some()
            || (app.source == Source::Shortcut && app.install_path.is_some() && !shared_portable),
        official_site: entry.official_site.clone(),
        download_page: entry.download_page.clone(),
        fallback_url: entry.fallback_url.clone(),
        confidence: match confidence {
            Confidence::High => "high",
            Confidence::Medium => "medium",
            Confidence::Low => "low",
        }
        .to_string(),
    }
}

pub fn build_scan_only_report(apps: &[LocalApp], error: Option<String>) -> UpdateReport {
    UpdateReport {
        updatable: Vec::new(),
        up_to_date: Vec::new(),
        unidentified: apps
            .iter()
            .map(|app| UnidentifiedItem {
                local: app.clone(),
                reason: "目录不可用，仅显示已安装应用".into(),
            })
            .collect(),
        skipped: Vec::new(),
        catalog_generated_at: None,
        catalog_error: error,
        scanned: apps.len(),
        filtered: 0,
        scan_ms: 0,
    }
}

pub fn build_report(
    apps: &[LocalApp],
    catalog: &Catalog,
    skip_versions: &BTreeMap<String, Vec<String>>,
) -> UpdateReport {
    let mut updatable = Vec::new();
    let mut up_to_date = Vec::new();
    let mut unidentified = Vec::new();
    let mut skipped = Vec::new();

    let mut portable_dirs: HashMap<String, usize> = HashMap::new();
    for app in apps {
        if app.source == Source::Shortcut {
            if let Some(dir) = &app.install_path {
                *portable_dirs.entry(crate::scan::path_key(dir)).or_default() += 1;
            }
        }
    }

    let matcher = Matcher::new(&catalog.entries);
    for app in apps {
        let Some(result) = matcher.match_app(app) else {
            unidentified.push(UnidentifiedItem {
                local: app.clone(),
                reason: "未在官方应用目录中找到匹配项".into(),
            });
            continue;
        };
        let entry = result.entry;
        let shared_portable = app.source == Source::Shortcut
            && app
                .install_path
                .as_ref()
                .map(|dir| {
                    portable_dirs
                        .get(&crate::scan::path_key(dir))
                        .copied()
                        .unwrap_or(0)
                        > 1
                })
                .unwrap_or(false);
        let item = to_item(app, entry, result.confidence, shared_portable);
        let Some(latest) = entry.latest.version.clone() else {
            if entry.download.kind == "landing" {
                updatable.push(item);
            } else {
                unidentified.push(UnidentifiedItem {
                    local: app.clone(),
                    reason: "目录条目缺少版本信息".into(),
                });
            }
            continue;
        };
        let Some(local_version) = app.version.clone() else {
            unidentified.push(UnidentifiedItem {
                local: app.clone(),
                reason: "本机应用缺少版本信息".into(),
            });
            continue;
        };
        match compare_str(&local_version, &latest) {
            None => unidentified.push(UnidentifiedItem {
                local: app.clone(),
                reason: format!("版本格式无法比较：{local_version} vs {latest}"),
            }),
            Some(Ordering::Less) => {
                let is_skipped = skip_versions
                    .get(&entry.key)
                    .map(|list| list.iter().any(|v| v == &latest))
                    .unwrap_or(false);
                if is_skipped {
                    skipped.push(item);
                } else {
                    updatable.push(item);
                }
            }
            Some(_) => up_to_date.push(item),
        }
    }

    UpdateReport {
        updatable,
        up_to_date,
        unidentified,
        skipped,
        catalog_generated_at: Some(catalog.index.generated_at.clone()),
        catalog_error: None,
        scanned: apps.len(),
        filtered: 0,
        scan_ms: 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::types::{DownloadInfo, Latest, MatchInfo};

    fn local_app(exe: Option<&str>, install: Option<&str>) -> LocalApp {
        LocalApp {
            name: "Example".into(),
            version: Some("1.0.0".into()),
            publisher: None,
            product_name: None,
            exe_path: exe.map(Into::into),
            install_path: install.map(Into::into),
            uninstall_string: None,
            local_id: "example".into(),
            source: Source::Registry,
        }
    }

    fn catalog_entry() -> crate::types::CatalogEntry {
        crate::types::CatalogEntry {
            key: "example".into(),
            display_name: "Example".into(),
            aliases: Vec::new(),
            match_info: MatchInfo {
                publisher_names: Vec::new(),
                product_names: Vec::new(),
                exe_names: Vec::new(),
                signer_subjects: Vec::new(),
            },
            official_site: "https://example.com".into(),
            download_page: "https://example.com/download".into(),
            latest: Latest {
                version: Some("1.1.0".into()),
                release_date: None,
                confidence: 1.0,
                source_url: "https://example.com".into(),
                verified_at: "2026-12-07T00:00:00Z".into(),
                consecutive_hits: 2,
            },
            download: DownloadInfo {
                kind: "landing".into(),
                url: None,
                arch: None,
                file_kind: None,
                size: None,
                sha256: None,
                signature_required: false,
                install_args: None,
            },
            allowed_hosts: Vec::new(),
            fallback_url: "https://example.com".into(),
            status: "active".into(),
            updated_at: "2026-12-07T00:00:00Z".into(),
        }
    }

    #[test]
    fn item_uses_executable_path_for_icon() {
        let app = local_app(
            Some(r"C:\Apps\Example\example.exe"),
            Some(r"C:\Apps\Example"),
        );
        let item = to_item(&app, &catalog_entry(), Confidence::High, false);
        assert_eq!(
            item.icon_path.as_deref(),
            Some(r"C:\Apps\Example\example.exe")
        );
    }

    #[test]
    fn item_falls_back_to_install_path_for_icon() {
        let app = local_app(None, Some(r"C:\Apps\Example"));
        let item = to_item(&app, &catalog_entry(), Confidence::High, false);
        assert_eq!(item.icon_path.as_deref(), Some(r"C:\Apps\Example"));
    }
}
