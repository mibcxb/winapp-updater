use std::collections::BTreeMap;

use client_lib::scan::registry::{build_apps, RawKey};

fn key(name: &str, pairs: &[(&str, &str)]) -> RawKey {
    RawKey {
        path: format!(r"HKLM\...\{name}"),
        values: pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect::<BTreeMap<_, _>>(),
    }
}

#[test]
fn builds_app_from_display_values() {
    let raw = vec![key(
        "Chrome",
        &[
            ("DisplayName", "Google Chrome"),
            ("DisplayVersion", "131.0.6778.86"),
            ("Publisher", "Google LLC"),
            (
                "DisplayIcon",
                r#""C:\Program Files\Google\Chrome\Application\chrome.exe",0"#,
            ),
        ],
    )];
    let (apps, filtered) = build_apps(raw);
    assert_eq!(filtered, 0);
    assert_eq!(apps.len(), 1);
    assert_eq!(apps[0].name, "Google Chrome");
    assert_eq!(apps[0].version.as_deref(), Some("131.0.6778.86"));
    assert_eq!(
        apps[0].exe_path.as_deref().unwrap().file_name().unwrap(),
        "chrome.exe"
    );
}

#[test]
fn filters_updates_and_system_components() {
    let raw = vec![
        key(
            "KB1",
            &[
                ("DisplayName", "Security Update for Windows (KB5031234)"),
                ("ReleaseType", "Security Update"),
            ],
        ),
        key(
            "VC",
            &[
                (
                    "DisplayName",
                    "Microsoft Visual C++ 2015-2022 Redistributable",
                ),
                ("Publisher", "Microsoft Corporation"),
                (
                    "InstallLocation",
                    r"C:\Program Files\Microsoft Visual Studio",
                ),
            ],
        ),
        key(
            "Sys",
            &[
                ("DisplayName", "Microsoft Edge Update"),
                ("SystemComponent", "1"),
            ],
        ),
        key("NoName", &[("DisplayVersion", "1.0")]),
        key(
            "Real",
            &[
                ("DisplayName", "Real App"),
                ("DisplayVersion", "2.0"),
                ("Publisher", "Real Inc."),
            ],
        ),
    ];
    let (apps, filtered) = build_apps(raw);
    assert_eq!(apps.len(), 1);
    assert_eq!(apps[0].name, "Real App");
    assert_eq!(filtered, 4);
}

#[test]
fn dedupes_by_executable_case_insensitively() {
    let raw = vec![
        key(
            "A",
            &[
                ("DisplayName", "App"),
                ("DisplayVersion", "1.0"),
                ("DisplayIcon", r"C:\App\App.exe"),
            ],
        ),
        key(
            "B",
            &[
                ("DisplayName", "App"),
                ("DisplayVersion", "1.0"),
                ("DisplayIcon", r"c:\app\app.exe,0"),
            ],
        ),
    ];
    let (apps, _) = build_apps(raw);
    assert_eq!(apps.len(), 1);
}

#[test]
fn dedupes_by_normalized_name_when_paths_differ() {
    let raw = vec![
        key(
            "A",
            &[
                ("DisplayName", "Some App"),
                ("DisplayVersion", "1.0"),
                ("DisplayIcon", r"C:\A\app.exe"),
            ],
        ),
        key(
            "B",
            &[
                ("DisplayName", "Some App"),
                ("DisplayVersion", "1.0"),
                ("DisplayIcon", r"D:\B\other.exe"),
            ],
        ),
    ];
    let (apps, _) = build_apps(raw);
    assert_eq!(apps.len(), 1);
}

#[test]
fn dedupes_by_normalized_name_when_no_executable() {
    let raw = vec![
        key(
            "A",
            &[("DisplayName", "Some App"), ("DisplayVersion", "1.0")],
        ),
        key(
            "B",
            &[("DisplayName", "Some App"), ("DisplayVersion", "1.0")],
        ),
    ];
    let (apps, _) = build_apps(raw);
    assert_eq!(apps.len(), 1);
}

#[test]
fn keeps_distinct_products_without_executable() {
    let raw = vec![
        key(
            "A",
            &[("DisplayName", "First App"), ("DisplayVersion", "1.0")],
        ),
        key(
            "B",
            &[("DisplayName", "Second App"), ("DisplayVersion", "1.0")],
        ),
    ];
    let (apps, _) = build_apps(raw);
    assert_eq!(apps.len(), 2);
}

#[test]
fn captures_uninstall_string_and_local_id() {
    let raw = vec![key(
        "Demo",
        &[
            ("DisplayName", "Demo App"),
            ("DisplayVersion", "1.0"),
            ("InstallLocation", r"C:\Program Files\Demo"),
            (
                "UninstallString",
                r#""C:\Program Files\Demo\uninstall.exe" /S"#,
            ),
        ],
    )];
    let (apps, _) = build_apps(raw);
    assert_eq!(apps.len(), 1);
    assert_eq!(
        apps[0].uninstall_string.as_deref(),
        Some(r#""C:\Program Files\Demo\uninstall.exe" /S"#)
    );
    assert_eq!(apps[0].local_id, r"c:\program files\demo");
}

#[test]
fn derives_install_path_from_install_location() {
    let raw = vec![key(
        "Notepad",
        &[
            ("DisplayName", "Notepad-- 版本 3.8.2"),
            ("DisplayVersion", "3.8.2"),
            ("InstallLocation", r"C:\Program Files\Notepad--\"),
        ],
    )];
    let (apps, _) = build_apps(raw);
    assert_eq!(apps.len(), 1);
    assert_eq!(
        apps[0]
            .install_path
            .as_ref()
            .map(|p| p.to_string_lossy().into_owned()),
        Some(r"C:\Program Files\Notepad--".to_string())
    );
}
