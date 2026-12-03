use std::path::PathBuf;

use client_lib::matcher::{match_app, normalize, Confidence};
use client_lib::types::*;

fn entry(
    key: &str,
    publishers: &[&str],
    products: &[&str],
    exes: &[&str],
    aliases: &[&str],
) -> CatalogEntry {
    CatalogEntry {
        key: key.into(),
        display_name: products[0].into(),
        aliases: aliases.iter().map(|s| s.to_string()).collect(),
        match_info: MatchInfo {
            publisher_names: publishers.iter().map(|s| s.to_string()).collect(),
            product_names: products.iter().map(|s| s.to_string()).collect(),
            exe_names: exes.iter().map(|s| s.to_string()).collect(),
            signer_subjects: vec![],
        },
        official_site: "https://example.com/".into(),
        download_page: "https://example.com/".into(),
        latest: Latest {
            version: Some("1.0".into()),
            release_date: None,
            confidence: 1.0,
            source_url: "https://example.com/".into(),
            verified_at: "2026-11-18T00:00:00Z".into(),
            consecutive_hits: 2,
        },
        download: DownloadInfo {
            kind: "landing".into(),
            url: None,
            arch: None,
            file_kind: None,
            size: None,
            sha256: None,
            signature_required: true,
            install_args: None,
        },
        allowed_hosts: vec!["example.com".into()],
        fallback_url: "https://example.com/".into(),
        status: "landing".into(),
        updated_at: "2026-11-18T00:00:00Z".into(),
    }
}

fn app(name: &str, publisher: &str, product: &str, exe: &str) -> LocalApp {
    LocalApp {
        name: name.into(),
        version: Some("1.0".into()),
        publisher: Some(publisher.into()),
        product_name: Some(product.into()),
        exe_path: Some(PathBuf::from(format!(r"C:\Program Files\App\{exe}"))),
        install_path: Some(PathBuf::from(r"C:\Program Files\App")),
        uninstall_string: None,
        local_id: r"c:\program files\app\demo.exe".into(),
        source: Source::Registry,
    }
}

#[test]
fn normalization_strips_noise() {
    assert_eq!(
        normalize("Google Chrome (x64)"),
        normalize("google  chrome")
    );
    assert_eq!(normalize("WPS Office 正式版"), normalize("wps office"));
    assert_eq!(normalize("腾讯QQ 客户端"), normalize("腾讯qq"));
}

#[test]
fn normalization_keeps_digits_that_are_part_of_the_name() {
    assert_eq!(normalize("360安全卫士"), "360安全卫士");
    assert_eq!(normalize("2345看图王"), "2345看图王");
    assert_eq!(normalize("7-Zip"), "7zip");
    assert_eq!(normalize("360"), "360");
}

#[test]
fn normalization_drops_version_and_arch_tokens_from_mixed_names() {
    assert_eq!(normalize("Google Chrome 120.0.1"), "googlechrome");
    assert_eq!(normalize("App v1.2.3 (x64)"), "app");
    assert_eq!(normalize("App x64"), "app");
    assert_eq!(normalize("7-Zip 24.09"), "7zip");
}

#[test]
fn matches_by_publisher_and_product_case_insensitive() {
    let entries = vec![entry(
        "google/chrome",
        &["Google LLC"],
        &["Google Chrome"],
        &["chrome.exe"],
        &["Chrome", "谷歌浏览器"],
    )];
    let local = app(
        "Google Chrome",
        "Google Inc.",
        "Google Chrome",
        "chrome.exe",
    );
    let result = match_app(&local, &entries).unwrap();
    assert_eq!(result.confidence, Confidence::High);
}

#[test]
fn matches_chinese_alias_with_same_publisher() {
    let entries = vec![entry(
        "tencent/wechat",
        &["Tencent"],
        &["WeChat"],
        &["WeChat.exe"],
        &["微信"],
    )];
    let local = app("微信", "Tencent", "WeChat", "WeChat.exe");
    assert!(match_app(&local, &entries).is_some());
}

#[test]
fn rejects_when_publisher_differs() {
    let entries = vec![entry(
        "google/chrome",
        &["Google LLC"],
        &["Google Chrome"],
        &["chrome.exe"],
        &[],
    )];
    let local = app("Google Chrome", "Evil Corp", "Google Chrome", "chrome.exe");
    assert!(match_app(&local, &entries).is_none());
}

#[test]
fn low_confidence_fuzzy_match_requires_same_publisher() {
    let entries = vec![entry(
        "foo/editor",
        &["Foo Inc."],
        &["Foo Editor Pro"],
        &[],
        &[],
    )];
    let local = app("Foo Editor Pro X", "Foo LLC", "Foo Editor Pro X", "foo.exe");
    let result = match_app(&local, &entries).unwrap();
    assert_eq!(result.confidence, Confidence::Low);
}

#[test]
fn empty_normalized_name_does_not_match_by_alias_containment() {
    let entries = vec![entry(
        "tencent/wechat",
        &["Tencent"],
        &["WeChat"],
        &["WeChat.exe"],
        &["微信"],
    )];
    let local = app("QQ2024", "Tencent", "QQ2024", "QQ.exe");
    assert!(match_app(&local, &entries).is_none());
}

#[test]
fn empty_normalized_entry_product_does_not_equal_empty_local_product() {
    let entries = vec![entry("foo/versioned", &["Foo Inc."], &["2024"], &[], &[])];
    let local = app("QQ2024", "Foo LLC", "QQ2024", "foo.exe");
    assert!(match_app(&local, &entries).is_none());
}

#[test]
fn fuzzy_similar_name_with_different_publisher_is_rejected() {
    let entries = vec![entry(
        "foo/editor",
        &["Foo Inc."],
        &["Foo Editor Pro"],
        &[],
        &[],
    )];
    let local = app(
        "Foo Editor Pro X",
        "Bar Corp",
        "Foo Editor Pro X",
        "foo.exe",
    );
    assert!(match_app(&local, &entries).is_none());
}

#[test]
fn missing_publisher_matches_exact_product_and_exe_at_medium() {
    let entries = vec![entry(
        "foo/editor",
        &["Foo Inc."],
        &["Foo Editor Pro"],
        &["foo.exe"],
        &[],
    )];
    let mut local = app("Foo Editor Pro", "", "Foo Editor Pro", "foo.exe");
    local.publisher = None;
    let result = match_app(&local, &entries).unwrap();
    assert_eq!(result.confidence, Confidence::Medium);
}

#[test]
fn missing_publisher_without_exe_is_not_enough() {
    let entries = vec![entry(
        "foo/editor",
        &["Foo Inc."],
        &["Foo Editor Pro"],
        &["foo.exe"],
        &[],
    )];
    let mut local = app("Foo Editor Pro", "", "Foo Editor Pro", "bar.exe");
    local.publisher = None;
    assert!(match_app(&local, &entries).is_none());
}

#[test]
fn accepts_near_identical_publishers() {
    let entries = vec![entry(
        "acme/editor",
        &["Acme Softwares LLC"],
        &["Acme Editor"],
        &[],
        &[],
    )];
    let local = app(
        "Acme Editor",
        "Acme Software Inc.",
        "Acme Editor",
        "acme.exe",
    );
    let result = match_app(&local, &entries).unwrap();
    assert_eq!(result.confidence, Confidence::High);
}

#[test]
fn ambiguous_high_confidence_matches_are_rejected() {
    let entries = vec![
        entry("foo/one", &["Foo Inc."], &["Foo Editor"], &["foo.exe"], &[]),
        entry("foo/two", &["Foo Inc."], &["Foo Editor"], &["foo.exe"], &[]),
    ];
    let local = app("Foo Editor", "Foo LLC", "Foo Editor", "foo.exe");
    assert!(match_app(&local, &entries).is_none());
}

#[test]
fn tie_prefers_exact_publisher_over_near_match() {
    let entries = vec![
        entry(
            "acme/near",
            &["Acme Softwares LLC"],
            &["Acme Editor"],
            &[],
            &[],
        ),
        entry(
            "acme/exact",
            &["Acme Software Corp."],
            &["Acme Editor"],
            &[],
            &[],
        ),
    ];
    let local = app(
        "Acme Editor",
        "Acme Software Inc.",
        "Acme Editor",
        "acme.exe",
    );
    let result = match_app(&local, &entries).unwrap();
    assert_eq!(result.entry.key, "acme/exact");
}
