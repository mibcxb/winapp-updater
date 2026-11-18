use std::collections::HashSet;

use client_lib::scan::shortcuts::{build_portable_apps, parse_shortcuts_json};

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
    let (apps, skipped) = build_portable_apps(info, &seen);
    assert!(apps.is_empty());
    assert_eq!(skipped, 1);
}

#[test]
fn skips_microsoft_and_missing_version() {
    let info = parse_shortcuts_json(
        r#"[
          {"name":"Edge","target":"C:\\Program Files\\Edge\\msedge.exe","company":"Microsoft Corporation","product":"Edge","file_version":"120.0"},
          {"name":"NoVer","target":"C:\\Tools\\nov.exe","company":"Tools Inc.","product":"NoVer","file_version":null}
        ]"#,
    );
    let (apps, skipped) = build_portable_apps(info, &HashSet::new());
    assert!(apps.is_empty());
    assert_eq!(skipped, 2);
}
