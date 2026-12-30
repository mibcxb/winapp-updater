use std::path::Path;

use client_lib::install::{install_error_for_code, installer_command};
use client_lib::types::DownloadInfo;
use client_lib::verify::{
    parse_signature_output, parse_signature_status, signature_policy, signed_by_expected,
    SignatureInfo, SignaturePolicy, SignatureStatus,
};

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
fn parses_signature_output_with_subject() {
    let info = parse_signature_output("Valid|CN=Demo Inc., O=Demo Inc.");
    assert_eq!(info.status, SignatureStatus::Valid);
    assert_eq!(
        info.signer_subject.as_deref(),
        Some("CN=Demo Inc., O=Demo Inc.")
    );

    let info = parse_signature_output("NotSigned|");
    assert_eq!(info.status, SignatureStatus::NotSigned);
    assert!(info.signer_subject.is_none());
}

#[test]
fn matches_expected_signer_subject() {
    let info = parse_signature_output("Valid|CN=Demo Inc., O=Demo Inc.");
    assert!(signed_by_expected(&info, &[]));
    assert!(signed_by_expected(&info, &["Demo Inc.".to_string()]));
    assert!(!signed_by_expected(&info, &["Other LLC".to_string()]));

    let unknown = SignatureInfo {
        status: SignatureStatus::Valid,
        signer_subject: None,
    };
    assert!(!signed_by_expected(&unknown, &["Demo Inc.".to_string()]));
}

#[test]
fn rejects_signer_subject_substring_and_malformed_matches() {
    let forged = parse_signature_output("Valid|CN=mibcxb-fake, O=Evil Corp");
    assert!(!signed_by_expected(&forged, &["mibcxb".to_string()]));
    assert!(!signed_by_expected(&forged, &["O=mibcxb".to_string()]));

    let official = parse_signature_output("Valid|CN=mibcxb.org, O=mibcxb, OU=Code Signing");
    assert!(signed_by_expected(&official, &["mibcxb".to_string()]));
    assert!(signed_by_expected(&official, &["O=mibcxb".to_string()]));
    assert!(!signed_by_expected(&official, &["MIBCXB".to_string()]));

    let malformed = parse_signature_output("Valid|mibcxb");
    assert!(!signed_by_expected(&malformed, &["mibcxb".to_string()]));
}

#[test]
fn bare_signer_expectation_only_matches_organization_field() {
    let ou_impersonation = parse_signature_output("Valid|CN=Evil, O=Evil, OU=mibcxb");
    assert!(!signed_by_expected(
        &ou_impersonation,
        &["mibcxb".to_string()]
    ));

    let organization = parse_signature_output("Valid|CN=Evil, O=mibcxb, OU=Evil");
    assert!(signed_by_expected(&organization, &["mibcxb".to_string()]));
    assert!(signed_by_expected(&organization, &["O=mibcxb".to_string()]));
    assert!(!signed_by_expected(
        &organization,
        &["CN=mibcxb".to_string()]
    ));
    assert!(signed_by_expected(&organization, &["CN=Evil".to_string()]));
}

#[test]
fn builds_interactive_installer_commands() {
    let (program, args) = installer_command(Path::new(r"C:\Temp\setup.exe"), "exe");
    assert_eq!(program, "powershell");
    let joined = args.join(" ");
    assert!(joined.contains("RunAs"));
    assert!(joined.contains("-PassThru"));
    assert!(joined.contains("WaitForExit"));
    assert!(joined.contains("ExitCode"));
    assert!(joined.contains("$ErrorActionPreference = 'Stop'"));
    assert!(joined.contains("C:\\Temp\\setup.exe"));
    assert!(!joined.contains("/qn"));
    assert!(!joined.contains("/quiet"));
    assert!(!joined.contains("/silent"));

    let (_, args) = installer_command(Path::new(r"C:\Temp\setup.msi"), "msi");
    let joined = args.join(" ");
    assert!(joined.contains("msiexec"));
    assert!(joined.contains("/i"));
    assert!(joined.contains("-PassThru"));
    assert!(joined.contains("WaitForExit"));
    assert!(joined.contains("ExitCode"));
    assert!(joined.contains("$ErrorActionPreference = 'Stop'"));
    assert!(!joined.contains("/qn"));
    assert!(!joined.contains("/quiet"));
    assert!(!joined.contains("/silent"));
}

#[test]
fn classifies_installer_exit_codes() {
    assert_eq!(
        install_error_for_code(Some(1223)).code(),
        "E_INSTALL_UAC_CANCELLED"
    );
    assert_eq!(install_error_for_code(Some(5)).code(), "E_INSTALL_EXIT");
    assert_eq!(install_error_for_code(None).code(), "E_INSTALL_LAUNCH");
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

fn download(signature_required: bool, sha256: Option<&str>) -> DownloadInfo {
    DownloadInfo {
        kind: "direct".into(),
        url: Some("https://demo.com/a.exe".into()),
        arch: Some("x64".into()),
        file_kind: Some("exe".into()),
        size: None,
        sha256: sha256.map(str::to_string),
        signature_required,
        install_args: None,
    }
}

#[test]
fn signature_policy_follows_global_switch_and_entry_opt_out() {
    let subjects: Vec<String> = vec![];
    assert_eq!(
        signature_policy(true, &download(true, None), &subjects),
        SignaturePolicy::Required
    );
    assert_eq!(
        signature_policy(true, &download(false, Some("abc")), &subjects),
        SignaturePolicy::Exempt
    );
    assert_eq!(
        signature_policy(false, &download(true, None), &subjects),
        SignaturePolicy::Skipped
    );
    assert_eq!(
        signature_policy(false, &download(false, Some("abc")), &subjects),
        SignaturePolicy::Skipped
    );
}

#[test]
fn signature_policy_refuses_unsigned_entry_without_hash() {
    let subjects: Vec<String> = vec![];
    assert_eq!(
        signature_policy(true, &download(false, None), &subjects),
        SignaturePolicy::MissingHash
    );
    assert_eq!(
        signature_policy(true, &download(false, Some("   ")), &subjects),
        SignaturePolicy::MissingHash
    );
}

#[test]
fn pinned_signer_subjects_override_unsigned_exemption() {
    let subjects = vec!["Demo Inc.".to_string()];
    assert_eq!(
        signature_policy(true, &download(false, Some("abc")), &subjects),
        SignaturePolicy::Required
    );
}
