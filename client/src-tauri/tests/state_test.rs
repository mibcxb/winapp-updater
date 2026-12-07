use std::path::PathBuf;

use client_lib::state::{load_settings, save_settings, Settings};

#[test]
fn default_settings_match_spec() {
    let s = Settings::default();
    assert_eq!(s.schema_version, 1);
    assert!(s.auto_check_on_start);
    assert!(s.require_signature);
    assert_eq!(s.download_concurrency, 2);
    assert!(!s.opt_in_report);
    assert!(!s.submit_search_keywords);
    assert!(s.skip_versions.is_empty());
}

#[test]
fn old_settings_json_gets_proxy_defaults() {
    let dir = tempfile::tempdir().unwrap();
    std::fs::write(
        dir.path().join("settings.json"),
        r#"{"schema_version":1,"catalog_url":"https://example.com/index.json","auto_check_on_start":true,"require_signature":true,"download_concurrency":2,"skip_versions":{},"opt_in_report":false,"last_check_at":null}"#,
    )
    .unwrap();
    let loaded = load_settings(dir.path());
    assert_eq!(loaded.proxy_url, "");
    assert_eq!(loaded.api_url, "http://localhost:8000");
    assert!(loaded.allow_hash_redirects);
    assert!(!loaded.submit_search_keywords);
}

#[test]
fn settings_roundtrip_is_atomic() {
    let dir = tempfile::tempdir().unwrap();
    let mut s = load_settings(dir.path());
    s.catalog_url = "https://example.com/current/index.json".into();
    s.skip_versions
        .insert("google/chrome".into(), vec!["131.0".into()]);
    save_settings(dir.path(), &s).unwrap();
    let loaded = load_settings(dir.path());
    assert_eq!(loaded.catalog_url, s.catalog_url);
    assert_eq!(loaded.skip_versions["google/chrome"], vec!["131.0"]);
    assert!(!PathBuf::from(dir.path()).join("settings.json.tmp").exists());
    assert!(dir.path().join("settings.json").exists());
}
