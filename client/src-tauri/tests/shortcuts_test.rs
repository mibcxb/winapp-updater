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
fn skips_shortcut_inside_registry_install_location() {
    let info = parse_shortcuts_json(
        r#"[{"name":"notepad--","target":"C:\\Program Files\\Notepad--\\Notepad--.exe","company":"Ndd","product":"notepad--","file_version":"3.8.2.0"}]"#,
    );
    let mut locations = HashSet::new();
    locations.insert(r"c:\program files\notepad--".to_string());
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &locations);
    assert!(apps.is_empty());
    assert_eq!(skipped, 1);
}

#[test]
fn ignores_empty_install_location_root() {
    let info = parse_shortcuts_json(
        r#"[{"name":"Portable","target":"C:\\Portable\\demo.exe","company":"Demo Inc.","product":"Portable","file_version":"1.2.3"}]"#,
    );
    let mut locations = HashSet::new();
    locations.insert(String::new());
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &locations);
    assert_eq!(apps.len(), 1);
    assert_eq!(skipped, 0);
}

#[test]
fn does_not_treat_sibling_path_prefix_as_install_child() {
    let info = parse_shortcuts_json(
        r#"[{"name":"Other","target":"C:\\App2\\demo.exe","company":"Demo Inc.","product":"Other","file_version":"1.2.3"}]"#,
    );
    let mut locations = HashSet::new();
    locations.insert(r"c:\app".to_string());
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &locations);
    assert_eq!(apps.len(), 1);
    assert_eq!(skipped, 0);
}

#[test]
fn keeps_same_name_in_different_directories() {
    let info = parse_shortcuts_json(
        r#"[
          {"name":"One","target":"C:\\PortableA\\demo.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"},
          {"name":"Two","target":"C:\\PortableB\\demo.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"}
        ]"#,
    );
    let (apps, skipped) = build_portable_apps(info, &HashSet::new(), &HashSet::new());
    assert_eq!(apps.len(), 2);
    assert_eq!(skipped, 0);
    assert_eq!(
        apps[0]
            .install_path
            .as_ref()
            .map(|p| p.to_string_lossy().into_owned()),
        Some(r"C:\PortableA".to_string())
    );
    assert_eq!(
        apps[1]
            .install_path
            .as_ref()
            .map(|p| p.to_string_lossy().into_owned()),
        Some(r"C:\PortableB".to_string())
    );
    assert_eq!(apps[0].local_id, r"c:\portablea\demo.exe");
    assert_eq!(apps[1].local_id, r"c:\portableb\demo.exe");
    assert!(apps[0].uninstall_string.is_none());
}

#[test]
fn dedupes_shortcuts_with_same_target_path() {
    let info = parse_shortcuts_json(
        r#"[
          {"name":"One","target":"C:\\Portable\\demo.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"},
          {"name":"Two","target":"c:\\portable\\DEMO.exe","company":"Demo Inc.","product":"Demo","file_version":"1.2.3"}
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
