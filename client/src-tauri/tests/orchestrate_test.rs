use std::collections::BTreeMap;
use std::path::PathBuf;

use client_lib::orchestrate::{build_report, build_scan_only_report};
use client_lib::types::*;

fn entry(key: &str, product: &str, publisher: &str, version: &str) -> CatalogEntry {
    CatalogEntry {
        key: key.into(),
        display_name: product.into(),
        aliases: vec![],
        match_info: MatchInfo {
            publisher_names: vec![publisher.into()],
            product_names: vec![product.into()],
            exe_names: vec![],
            signer_subjects: vec![],
        },
        official_site: "https://demo.com/".into(),
        download_page: "https://demo.com/download".into(),
        latest: Latest {
            version: Some(version.into()),
            release_date: None,
            confidence: 1.0,
            source_url: "https://demo.com/".into(),
            verified_at: "2026-11-18T00:00:00Z".into(),
            consecutive_hits: 2,
        },
        download: DownloadInfo {
            kind: "direct".into(),
            url: Some("https://demo.com/a.exe".into()),
            arch: Some("x64".into()),
            file_kind: Some("exe".into()),
            size: Some(10),
            sha256: None,
            signature_required: true,
            install_args: None,
        },
        allowed_hosts: vec!["demo.com".into()],
        fallback_url: "https://demo.com/".into(),
        status: "active".into(),
        updated_at: "2026-11-18T00:00:00Z".into(),
    }
}

fn local(name: &str, version: &str, publisher: &str) -> LocalApp {
    LocalApp {
        name: name.into(),
        version: Some(version.into()),
        publisher: Some(publisher.into()),
        product_name: Some(name.into()),
        exe_path: Some(PathBuf::from(r"C:\Demo\demo.exe")),
        install_path: Some(PathBuf::from(r"C:\Demo")),
        uninstall_string: None,
        local_id: r"c:\demo\demo.exe".into(),
        source: Source::Registry,
    }
}

fn catalog(entries: Vec<CatalogEntry>) -> Catalog {
    Catalog {
        index: CatalogIndex {
            schema_version: 1,
            generated_at: "2026-11-18T08:00:00Z".into(),
            sharding: Sharding {
                algo: "sha256_prefix2".into(),
                count: 256,
            },
            stats: Stats {
                apps: entries.len() as u64,
                updatable: 1,
            },
            shards: vec!["shard-00.json".into()],
            signature: Signature {
                alg: "ed25519".into(),
                key_id: "test".into(),
                value: "x".into(),
            },
        },
        entries,
    }
}

#[test]
fn groups_update_uptodate_unknown_and_skipped() {
    let entries = vec![
        entry("demo/app", "Demo App", "Demo Inc.", "2.0"),
        entry("demo/other", "Other", "Other Inc.", "1.0"),
    ];
    let apps = vec![
        local("Demo App", "1.0", "Demo Inc."),
        local("Other", "5.0", "Other Inc."),
        local("Mystery", "1.0", "Nobody"),
    ];
    let mut skip = BTreeMap::new();
    skip.insert("demo/app".to_string(), vec!["2.0".to_string()]);
    let report = build_report(&apps, &catalog(entries), &skip);
    assert!(report.updatable.is_empty());
    assert_eq!(report.skipped.len(), 1);
    assert_eq!(report.up_to_date.len(), 1);
    assert_eq!(report.unidentified.len(), 1);
}

#[test]
fn reports_update_when_latest_is_newer() {
    let report = build_report(
        &[local("Demo App", "1.0", "Demo Inc.")],
        &catalog(vec![entry("demo/app", "Demo App", "Demo Inc.", "2.0")]),
        &BTreeMap::new(),
    );
    assert_eq!(report.updatable.len(), 1);
    assert_eq!(report.updatable[0].latest_version.as_deref(), Some("2.0"));
    assert_eq!(report.updatable[0].download_type, "direct");
    assert!(report.updatable[0].signature_required);
    assert_eq!(report.scanned, 1);
    assert_eq!(report.filtered, 0);
    assert_eq!(
        report.updatable[0].download_url.as_deref(),
        Some("https://demo.com/a.exe")
    );
}

#[test]
fn scan_only_report_lists_all_apps_as_unidentified() {
    let apps = vec![local("Mystery", "1.0", "Nobody")];
    let report = build_scan_only_report(&apps, Some("network down".into()));
    assert!(report.updatable.is_empty());
    assert!(report.up_to_date.is_empty());
    assert_eq!(report.unidentified.len(), 1);
    assert_eq!(report.unidentified[0].local.name, "Mystery");
    assert_eq!(report.catalog_error.as_deref(), Some("network down"));
    assert!(report.catalog_generated_at.is_none());
    assert_eq!(report.scanned, 1);
    assert_eq!(report.filtered, 0);
    assert_eq!(report.scan_ms, 0);
}

#[test]
fn incomparable_versions_go_to_unidentified() {
    let mut e = entry("demo/app", "Demo App", "Demo Inc.", "latest");
    e.latest.version = Some("latest".into());
    let report = build_report(
        &[local("Demo App", "1.0", "Demo Inc.")],
        &catalog(vec![e]),
        &BTreeMap::new(),
    );
    assert_eq!(report.unidentified.len(), 1);
    assert!(report.unidentified[0].reason.contains("无法比较"));
}

#[test]
fn report_exposes_unsigned_catalog_entries() {
    let mut e = entry("demo/app", "Demo", "Demo Inc.", "2.0");
    e.download.signature_required = false;
    e.download.sha256 = Some("abc".into());
    let report = build_report(
        &[local("Demo", "1.0", "Demo Inc.")],
        &catalog(vec![e]),
        &BTreeMap::new(),
    );
    assert_eq!(report.updatable.len(), 1);
    assert!(!report.updatable[0].signature_required);
}

#[test]
fn report_exposes_uninstall_capability() {
    let mut registry = local("Demo", "1.0", "Demo Inc.");
    registry.uninstall_string = Some(r#""C:\Demo\uninstall.exe""#.into());

    let mut portable = local("Demo", "1.0", "Demo Inc.");
    portable.source = Source::Shortcut;
    portable.exe_path = Some(PathBuf::from(r"C:\Portable\demo.exe"));
    portable.install_path = Some(PathBuf::from(r"C:\Portable"));
    portable.local_id = r"c:\portable\demo.exe".into();

    let report = build_report(
        &[registry, portable],
        &catalog(vec![entry("demo/app", "Demo", "Demo Inc.", "2.0")]),
        &BTreeMap::new(),
    );
    assert_eq!(report.updatable.len(), 2);
    assert!(report.updatable.iter().all(|item| item.can_uninstall));
    assert_ne!(report.updatable[0].local_id, report.updatable[1].local_id);
}

#[test]
fn shared_portable_directory_hides_uninstall() {
    let e = entry("demo/app", "Demo", "Demo Inc.", "2.0");

    let mut first = local("Demo", "1.0", "Demo Inc.");
    first.source = Source::Shortcut;
    first.install_path = Some(PathBuf::from(r"C:\Shared"));
    first.exe_path = Some(PathBuf::from(r"C:\Shared\first.exe"));
    first.local_id = r"c:\shared\first.exe".into();

    let mut second = first.clone();
    second.exe_path = Some(PathBuf::from(r"C:\Shared\second.exe"));
    second.local_id = r"c:\shared\second.exe".into();

    let report = build_report(&[first, second], &catalog(vec![e]), &BTreeMap::new());
    assert_eq!(report.updatable.len(), 2);
    assert!(report.updatable.iter().all(|item| !item.can_uninstall));
}

#[test]
fn report_gives_same_directory_copies_unique_ids() {
    let e = entry("demo/app", "Demo", "Demo Inc.", "2.0");
    let mut first = local("Demo", "1.0", "Demo Inc.");
    first.source = Source::Shortcut;
    first.install_path = Some(PathBuf::from(r"C:\Portable"));
    first.exe_path = Some(PathBuf::from(r"C:\Portable\first.exe"));

    let mut second = first.clone();
    second.exe_path = Some(PathBuf::from(r"C:\Portable\second.exe"));

    let report = build_report(&[first, second], &catalog(vec![e]), &BTreeMap::new());
    assert_eq!(report.updatable.len(), 2);
    assert_ne!(
        report.updatable[0].instance_id,
        report.updatable[1].instance_id
    );
}

#[test]
fn report_marks_portable_items_with_path_and_unique_ids() {
    let mut e = entry("demo/app", "Demo", "Demo Inc.", "2.0");
    e.download.signature_required = false;
    e.download.sha256 = Some("abc".into());

    let mut portable = local("Demo", "1.0", "Demo Inc.");
    portable.source = Source::Shortcut;
    portable.exe_path = Some(PathBuf::from(r"C:\PortableA\demo.exe"));
    portable.install_path = Some(PathBuf::from(r"C:\PortableA"));

    let mut second = portable.clone();
    second.exe_path = Some(PathBuf::from(r"C:\PortableB\demo.exe"));
    second.install_path = Some(PathBuf::from(r"C:\PortableB"));

    let report = build_report(&[portable, second], &catalog(vec![e]), &BTreeMap::new());
    assert_eq!(report.updatable.len(), 2);
    assert!(report.updatable[0].portable);
    assert_eq!(
        report.updatable[0].install_path.as_deref(),
        Some(r"C:\PortableA")
    );
    assert_eq!(
        report.updatable[1].install_path.as_deref(),
        Some(r"C:\PortableB")
    );
    assert_ne!(
        report.updatable[0].instance_id,
        report.updatable[1].instance_id
    );
}
