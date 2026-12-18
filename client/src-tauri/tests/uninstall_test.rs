use std::path::{Path, PathBuf};

use client_lib::error::UninstallError;
use client_lib::types::{LocalApp, Source};
use client_lib::uninstall::{
    canonicalize_portable_dir, is_safe_portable_path, parse_uninstall_command,
    portable_dir_is_shared, portable_uninstall_script, uninstaller_command,
};

#[test]
fn uninstall_errors_map_to_specific_codes() {
    assert_eq!(UninstallError::Missing.code(), "E_UNINSTALL_MISSING");
    assert_eq!(
        UninstallError::Unsafe("x".into()).code(),
        "E_UNINSTALL_UNSAFE"
    );
    assert_eq!(
        UninstallError::Launch("x".into()).code(),
        "E_UNINSTALL_LAUNCH"
    );
    assert_eq!(
        UninstallError::UacCancelled.code(),
        "E_UNINSTALL_UAC_CANCELLED"
    );
    assert_eq!(UninstallError::Exit(5).code(), "E_UNINSTALL_EXIT");
    assert_eq!(UninstallError::Io("x".into()).code(), "E_UNINSTALL_IO");
}

#[test]
fn parses_quoted_and_unquoted_uninstall_commands() {
    let quoted = parse_uninstall_command(r#""C:\Program Files\Demo\uninstall.exe" /S"#).unwrap();
    assert_eq!(quoted.program, r"C:\Program Files\Demo\uninstall.exe");
    assert_eq!(quoted.args.as_deref(), Some("/S"));

    let unquoted = parse_uninstall_command(r"C:\Program Files\Demo\uninstall.exe /S").unwrap();
    assert_eq!(unquoted.program, r"C:\Program Files\Demo\uninstall.exe");
    assert_eq!(unquoted.args.as_deref(), Some("/S"));

    let msi = parse_uninstall_command("MsiExec.exe /I{1234}").unwrap();
    assert_eq!(msi.program, "MsiExec.exe");
    assert_eq!(msi.args.as_deref(), Some("/I{1234}"));

    assert!(parse_uninstall_command("   ").is_none());
}

#[test]
fn builds_interactive_uninstall_command() {
    let (program, args) = uninstaller_command(r"C:\Demo\uninstall.exe", Some("/S"));
    assert_eq!(program, "powershell");
    let script = args.join(" ");
    assert!(script.contains("Start-Process"));
    assert!(script.contains("-Verb RunAs"));
    assert!(script.contains("-PassThru"));
    assert!(script.contains("WaitForExit"));
    assert!(script.contains("ExitCode"));
    assert!(!script.contains("/quiet"));
    assert!(!script.contains("/qn"));
}

#[test]
fn keeps_quoted_msi_arguments_together() {
    let (_, args) = uninstaller_command("msiexec.exe", Some(r#"/i "C:\Path with space\app.msi""#));
    let script = args.join(" ");
    assert!(script.contains("-ArgumentList @("));
    assert!(script.contains(r#""C:\Path with space\app.msi""#));
}

#[test]
fn canonicalizes_and_rejects_path_traversal() {
    let temp = std::fs::canonicalize(std::env::temp_dir()).unwrap();
    let temp_text = temp.to_string_lossy();
    let temp_text = temp_text.strip_prefix(r"\\?\").unwrap_or(&temp_text);
    let base = PathBuf::from(temp_text).join("winapp-canonical-test");
    let app = base.join("App");
    let _ = std::fs::remove_dir_all(&base);
    std::fs::create_dir_all(&app).unwrap();
    std::fs::write(app.join("demo.exe"), b"demo").unwrap();

    assert!(canonicalize_portable_dir(&app).is_ok());
    let traversal = app.join("..").join("App");
    assert!(canonicalize_portable_dir(&traversal).is_err());

    let _ = std::fs::remove_dir_all(&base);
}

fn portable(local_id: &str, dir: &str) -> LocalApp {
    LocalApp {
        name: "Demo".into(),
        version: Some("1.0".into()),
        publisher: Some("Demo Inc.".into()),
        product_name: Some("Demo".into()),
        exe_path: Some(PathBuf::from(format!(r"{dir}\demo.exe"))),
        install_path: Some(PathBuf::from(dir)),
        uninstall_string: None,
        local_id: local_id.into(),
        source: Source::Shortcut,
    }
}

#[test]
fn detects_shared_portable_directories() {
    let a = portable("a", r"C:\Shared");
    let b = portable("b", r"C:\Shared");
    let c = portable("c", r"C:\Other");

    assert!(portable_dir_is_shared(
        "a",
        Path::new(r"C:\Shared"),
        &[a.clone(), b.clone()]
    ));
    assert!(!portable_dir_is_shared(
        "a",
        Path::new(r"C:\Shared"),
        &[a, c]
    ));
}

#[test]
fn portable_script_uses_recycle_bin_and_removes_shortcuts() {
    let script = portable_uninstall_script(Path::new(r"C:\Portable\Demo"));
    assert!(script.contains("SendToRecycleBin"));
    assert!(script.contains(r"C:\Portable\Demo"));
    assert!(script.contains("StartsWith"));
}

#[test]
fn portable_path_safety_rejects_dangerous_locations() {
    let data_dir = PathBuf::from(r"C:\Users\chenxb\AppData\Local\winapp-updater");
    let installs = vec![PathBuf::from(r"C:\Portable\Installed")];

    assert!(is_safe_portable_path(Path::new(r"C:\Portable\App"), &installs, &data_dir).is_ok());
    assert!(is_safe_portable_path(Path::new(r"C:\"), &installs, &data_dir).is_err());
    assert!(is_safe_portable_path(Path::new(r"C:\Portable"), &installs, &data_dir).is_err());
    assert!(
        is_safe_portable_path(Path::new(r"C:\Windows\Temp\App"), &installs, &data_dir).is_err()
    );
    assert!(is_safe_portable_path(
        Path::new(r"C:\Portable\Installed\bin"),
        &installs,
        &data_dir
    )
    .is_err());
    assert!(is_safe_portable_path(
        Path::new(r"C:\Portable"),
        &[PathBuf::from(r"C:\Portable\App")],
        &data_dir
    )
    .is_err());
    assert!(is_safe_portable_path(Path::new(r"C:\Portable\App2"), &installs, &data_dir).is_ok());
    assert!(is_safe_portable_path(
        Path::new(r"C:\Portable\App"),
        &[PathBuf::from(r"C:\")],
        &data_dir
    )
    .is_ok());
}
