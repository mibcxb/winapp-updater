use std::path::Path;

use client_lib::install::installer_command;
use client_lib::verify::{parse_signature_status, SignatureStatus};

#[test]
fn parses_authenticode_status() {
    assert_eq!(parse_signature_status("Valid"), SignatureStatus::Valid);
    assert_eq!(
        parse_signature_status("NotSigned"),
        SignatureStatus::NotSigned
    );
    assert_eq!(
        parse_signature_status("HashMismatch"),
        SignatureStatus::Invalid
    );
    assert_eq!(parse_signature_status("garbage"), SignatureStatus::Invalid);
}

#[test]
fn builds_interactive_installer_commands() {
    let (program, args) = installer_command(Path::new(r"C:\Temp\setup.exe"), "exe");
    assert_eq!(program, "powershell");
    let joined = args.join(" ");
    assert!(joined.contains("RunAs"));
    assert!(joined.contains("-Wait"));
    assert!(joined.contains("$ErrorActionPreference = 'Stop'"));
    assert!(joined.contains("C:\\Temp\\setup.exe"));
    assert!(!joined.contains("/qn"));
    assert!(!joined.contains("/quiet"));
    assert!(!joined.contains("/silent"));

    let (_, args) = installer_command(Path::new(r"C:\Temp\setup.msi"), "msi");
    let joined = args.join(" ");
    assert!(joined.contains("msiexec"));
    assert!(joined.contains("/i"));
    assert!(joined.contains("-Wait"));
    assert!(joined.contains("$ErrorActionPreference = 'Stop'"));
    assert!(!joined.contains("/qn"));
    assert!(!joined.contains("/quiet"));
    assert!(!joined.contains("/silent"));
}

#[test]
fn quotes_msi_path_with_spaces() {
    let (_, args) = installer_command(Path::new(r"C:\Program Files\Demo App\setup.msi"), "msi");
    let joined = args.join(" ");
    assert!(joined.contains("msiexec"));
    assert!(joined.contains("/i"));
    assert!(joined.contains("\"C:\\Program Files\\Demo App\\setup.msi\""));
    assert!(!joined.contains("/qn"));
    assert!(!joined.contains("/quiet"));
    assert!(!joined.contains("/silent"));
}
