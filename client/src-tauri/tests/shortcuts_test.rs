use std::collections::HashSet;

use client_lib::scan::shortcuts::{build_portable_apps, parse_shortcuts_json};
use client_lib::types::Source;

#[test]
fn parses_single_object_and_array() {
    let array = r#"[{"name":"Demo","target":"C:\\Demo\\demo.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"}]"#;
    let one = r#"{"name":"Demo","target":"C:\\Demo\\demo.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"}"#;
    assert_eq!(parse_shortcuts_json(array).len(), 1);
    assert_eq!(parse_shortcuts_json(one).len(), 1);
    assert!(parse_shortcuts_json("").is_empty());
}

#[test]
fn builds_portable_app_and_dedupes() {
    let info = parse_shortcuts_json(
        r#"[{"name":"Demo","target":"C:\\Demo\\demo.exe","company":"Demo Inc.","product":"Demo Pro","file_version":"1.2.3"}]"#,
    );
    let mut seen = HashSet::new();
    seen.insert(r"c:\demo\demo.exe".to_string());
    let (apps, skipped) = build_portable_apps(info, &seen, &HashSet::new());
    assert!(apps.is_empty());
    assert_eq!(skipped, 1);
}

#[test]
fn skips_microsoft_and_missing_version() {
    let info = parse_shortcuts_json(
        r#"[
          {"name":"Edge","target":"C:\\Program Files\\Edge\\msedge.exe","company":"Microsoft Corporation","product":"Edge","file_version":"120.0"},
          {"name":"NoVer","target":"C:\\Tools\\nov.exe","company":"Tools Inc.","product":"NoVer","file_version":null,"product_version":null}
        ]"#,
    );
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &HashSet::new());
    assert!(apps.is_empty());
    assert_eq!(skipped, 2);
}

#[test]
fn falls_back_to_product_version() {
    let info = parse_shortcuts_json(
        r#"[{"name":"Demo","target":"C:\\Demo\\demo.exe","company":"Demo Inc.","product":"Demo Pro","file_version":null,"product_version":"1.2.3"}]"#,
    );
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &HashSet::new());
    assert_eq!(skipped, 0);
    assert_eq!(apps.len(), 1);
    let app = &apps[0];
    assert_eq!(app.name, "Demo Pro");
    assert_eq!(app.version.as_deref(), Some("1.2.3"));
    assert_eq!(app.publisher.as_deref(), Some("Demo Inc."));
    assert_eq!(
        app.exe_path
            .as_ref()
            .map(|p| p.to_string_lossy().into_owned()),
        Some(r"C:\Demo\demo.exe".to_string())
    );
    assert_eq!(app.source, Source::Shortcut);
}

#[test]
fn skips_when_normalized_name_already_seen() {
    let info = parse_shortcuts_json(
        r#"[{"name":"New","target":"C:\\Other\\demo.exe","company":"Demo Inc.","product":"Demo Pro","file_version":"1.2.3"}]"#,
    );
    let mut seen_names = HashSet::new();
    seen_names.insert("demopro".to_string());
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &seen_names);
    assert!(apps.is_empty());
    assert_eq!(skipped, 1);
}

#[test]
fn dedupes_two_shortcuts_for_same_normalized_product() {
    let info = parse_shortcuts_json(
        r#"[
          {"name":"One","target":"C:\\A\\demo.exe","company":"Demo Inc.","product":"Demo Pro","file_version":"1.2.3"},
          {"name":"Two","target":"C:\\B\\demo.exe","company":"Demo Inc.","product":"Demo Pro","file_version":"1.2.3"}
        ]"#,
    );
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &HashSet::new());
    assert_eq!(apps.len(), 1);
    assert_eq!(skipped, 1);
}

#[test]
fn preserves_non_ascii_names_and_publisher() {
    let info = parse_shortcuts_json(
        r#"[{"name":"微信","target":"C:\\Program Files\\Tencent\\WeChat\\WeChat.exe","company":"腾讯","product":"微信","file_version":"3.9.0.1"}]"#,
    );
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &HashSet::new());
    assert_eq!(skipped, 0);
    assert_eq!(apps.len(), 1);
    let app = &apps[0];
    assert_eq!(app.name, "微信");
    assert_eq!(app.product_name.as_deref(), Some("微信"));
    assert_eq!(app.publisher.as_deref(), Some("腾讯"));
    assert_eq!(app.version.as_deref(), Some("3.9.0.1"));
}
