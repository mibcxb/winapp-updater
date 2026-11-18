use std::path::Path;

use crate::error::VerifyError;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SignatureStatus {
    Valid,
    NotSigned,
    Invalid,
}

pub fn parse_signature_status(raw: &str) -> SignatureStatus {
    match raw.trim() {
        "Valid" => SignatureStatus::Valid,
        "NotSigned" | "NotSupported" => SignatureStatus::NotSigned,
        _ => SignatureStatus::Invalid,
    }
}

#[cfg(windows)]
pub fn verify_signature(path: &Path) -> Result<SignatureStatus, VerifyError> {
    use std::process::Command;

    let escaped = path.to_string_lossy().replace('\'', "''");
    let script = format!(
        "$ErrorActionPreference='SilentlyContinue'; (Get-AuthenticodeSignature -LiteralPath '{}').Status.ToString()",
        escaped
    );
    let output = Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-Command", &script])
        .output()
        .map_err(|e| VerifyError::Command(e.to_string()))?;
    if !output.status.success() {
        return Err(VerifyError::Command("powershell exited non-zero".into()));
    }
    Ok(parse_signature_status(&String::from_utf8_lossy(
        &output.stdout,
    )))
}

#[cfg(not(windows))]
pub fn verify_signature(_path: &Path) -> Result<SignatureStatus, VerifyError> {
    Err(VerifyError::Command("windows only".into()))
}
