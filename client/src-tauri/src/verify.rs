use std::path::Path;

use crate::error::VerifyError;
use crate::types::DownloadInfo;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SignatureStatus {
    Valid,
    NotSigned,
    Invalid,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SignatureInfo {
    pub status: SignatureStatus,
    pub signer_subject: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SignaturePolicy {
    /// 必须通过 Authenticode 校验并匹配 signer_subjects。
    Required,
    /// 目录声明官方未签名；跳过验签，但调用方必须已有 SHA-256。
    Exempt,
    /// 用户关闭了全局签名校验。
    Skipped,
    /// 目录声明未签名且没有 SHA-256，禁止下载。
    MissingHash,
}

pub fn signature_policy(
    require_signature: bool,
    download: &DownloadInfo,
    signer_subjects: &[String],
) -> SignaturePolicy {
    if !require_signature {
        return SignaturePolicy::Skipped;
    }
    if download.signature_required || !signer_subjects.is_empty() {
        return SignaturePolicy::Required;
    }
    let has_hash = download
        .sha256
        .as_deref()
        .map(|value| !value.trim().is_empty())
        .unwrap_or(false);
    if has_hash {
        SignaturePolicy::Exempt
    } else {
        SignaturePolicy::MissingHash
    }
}

pub fn parse_signature_status(raw: &str) -> SignatureStatus {
    match raw.trim() {
        "Valid" => SignatureStatus::Valid,
        "NotSigned" | "NotSupported" => SignatureStatus::NotSigned,
        _ => SignatureStatus::Invalid,
    }
}

pub fn parse_signature_output(raw: &str) -> SignatureInfo {
    let line = raw
        .lines()
        .rev()
        .find(|line| line.contains('|'))
        .or_else(|| raw.lines().rev().find(|line| !line.trim().is_empty()))
        .unwrap_or("")
        .trim();
    let (status_raw, subject_raw) = match line.split_once('|') {
        Some((status, subject)) => (status.trim(), Some(subject.trim())),
        None => (line, None),
    };
    SignatureInfo {
        status: parse_signature_status(status_raw),
        signer_subject: subject_raw
            .filter(|subject| !subject.is_empty())
            .map(str::to_string),
    }
}

/// Requires a valid signature whose subject contains one of the catalog's
/// expected signer organizations. An empty expectation list means "any valid
/// signer" (the catalog did not pin a subject).
pub fn signed_by_expected(info: &SignatureInfo, expected: &[String]) -> bool {
    if info.status != SignatureStatus::Valid {
        return false;
    }
    if expected.is_empty() {
        return true;
    }
    let Some(subject) = info.signer_subject.as_deref() else {
        return false;
    };
    let subject = subject.to_lowercase();
    expected.iter().any(|expected| {
        let expected = expected.trim().to_lowercase();
        !expected.is_empty() && subject.contains(&expected)
    })
}

#[cfg(windows)]
pub fn verify_signature(path: &Path) -> Result<SignatureInfo, VerifyError> {
    use std::process::Command;

    let escaped = path.to_string_lossy().replace('\'', "''");
    let script = format!(
        "$ErrorActionPreference='SilentlyContinue'; \
         $sig = Get-AuthenticodeSignature -LiteralPath '{}'; \
         \"$($sig.Status)|$($sig.SignerCertificate.Subject)\"",
        escaped
    );
    let output = Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-Command", &script])
        .output()
        .map_err(|e| VerifyError::Command(e.to_string()))?;
    if !output.status.success() {
        return Err(VerifyError::Command("powershell exited non-zero".into()));
    }
    Ok(parse_signature_output(&String::from_utf8_lossy(
        &output.stdout,
    )))
}

#[cfg(not(windows))]
pub fn verify_signature(_path: &Path) -> Result<SignatureInfo, VerifyError> {
    Err(VerifyError::Command("windows only".into()))
}
