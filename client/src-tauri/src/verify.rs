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

#[derive(Debug, Clone, PartialEq, Eq)]
struct SubjectAttribute {
    attr_type: String,
    value: String,
}

fn decode_utf8(bytes: Vec<u8>) -> Option<String> {
    let value = String::from_utf8(bytes).ok()?;
    if value.is_empty() || value.chars().any(|ch| ch.is_control()) {
        return None;
    }
    Some(value)
}

fn push_char(out: &mut Vec<u8>, ch: char) {
    let mut buf = [0u8; 4];
    out.extend_from_slice(ch.encode_utf8(&mut buf).as_bytes());
}

fn parse_escape(chars: &[char], index: &mut usize, out: &mut Vec<u8>) -> Option<()> {
    let ch = *chars.get(*index)?;
    if ch.is_ascii_hexdigit() {
        let next = *chars.get(*index + 1)?;
        if !next.is_ascii_hexdigit() {
            return None;
        }
        let hi = ch.to_digit(16)?;
        let lo = next.to_digit(16)?;
        out.push(((hi << 4) | lo) as u8);
        *index += 2;
        return Some(());
    }
    if matches!(
        ch,
        ' ' | '"' | '#' | '+' | ',' | ';' | '<' | '=' | '>' | '\\'
    ) {
        push_char(out, ch);
        *index += 1;
        return Some(());
    }
    None
}

fn parse_attribute_type(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty()
        || !trimmed
            .chars()
            .all(|ch| ch.is_ascii_alphanumeric() || ch == '.' || ch == '-')
    {
        return None;
    }
    Some(trimmed.to_string())
}

/// Parses a Distinguished Name in the comma/semicolon separated
/// `TYPE=value` form produced by Windows (`SignerCertificate.Subject`).
/// Escapes, quoted values and multi-valued `+` RDNs are supported. Any
/// malformed input is rejected instead of falling back to substring matching.
fn parse_subject(subject: &str) -> Option<Vec<SubjectAttribute>> {
    if subject.is_empty() || subject.chars().any(|ch| ch.is_control()) {
        return None;
    }

    let chars: Vec<char> = subject.chars().collect();
    let len = chars.len();
    let mut attrs = Vec::new();
    let mut index = 0;

    loop {
        while index < len && chars[index].is_whitespace() {
            index += 1;
        }
        if index >= len {
            return None;
        }

        let type_start = index;
        while index < len && chars[index] != '=' && !matches!(chars[index], ',' | ';' | '+') {
            index += 1;
        }
        if index >= len || chars[index] != '=' {
            return None;
        }
        let raw_type: String = chars[type_start..index].iter().collect();
        let attr_type = parse_attribute_type(&raw_type)?;
        index += 1;

        while index < len && chars[index].is_whitespace() {
            index += 1;
        }
        if index >= len {
            return None;
        }

        let value = if chars[index] == '"' {
            index += 1;
            let mut bytes = Vec::new();
            let mut closed = false;
            while index < len {
                let ch = chars[index];
                if ch == '"' {
                    index += 1;
                    closed = true;
                    break;
                }
                if ch == '\\' {
                    index += 1;
                    parse_escape(&chars, &mut index, &mut bytes)?;
                } else {
                    push_char(&mut bytes, ch);
                    index += 1;
                }
            }
            if !closed {
                return None;
            }
            while index < len && chars[index].is_whitespace() {
                index += 1;
            }
            if index < len && !matches!(chars[index], ',' | ';' | '+') {
                return None;
            }
            decode_utf8(bytes)?
        } else {
            let mut bytes = Vec::new();
            let mut pending_whitespace = Vec::new();
            while index < len && !matches!(chars[index], ',' | ';' | '+') {
                let ch = chars[index];
                if ch == '\\' {
                    for pending in pending_whitespace.drain(..) {
                        push_char(&mut bytes, pending);
                    }
                    index += 1;
                    parse_escape(&chars, &mut index, &mut bytes)?;
                } else if ch == '"' {
                    return None;
                } else if ch.is_whitespace() {
                    pending_whitespace.push(ch);
                    index += 1;
                } else {
                    for pending in pending_whitespace.drain(..) {
                        push_char(&mut bytes, pending);
                    }
                    push_char(&mut bytes, ch);
                    index += 1;
                }
            }
            decode_utf8(bytes)?
        };

        attrs.push(SubjectAttribute { attr_type, value });

        if index >= len {
            break;
        }
        // Current character is a RDN separator (`,`, `;`, or multi-valued `+`).
        index += 1;
        if index >= len {
            return None;
        }
    }

    if attrs.is_empty() {
        None
    } else {
        Some(attrs)
    }
}

fn expected_matches(raw: &str, attrs: &[SubjectAttribute]) -> bool {
    if raw.chars().any(|ch| ch.is_control()) {
        return false;
    }
    let expected = raw.trim();
    if expected.is_empty() {
        return false;
    }

    // Catalog `signer_subjects` entries are typically bare organization
    // names. Only the organizationName (`O`) attribute may satisfy a bare
    // expectation, so values in CN/OU/L/etc. cannot impersonate a publisher.
    if !expected.contains('=') {
        return attrs
            .iter()
            .any(|attr| attr.attr_type.eq_ignore_ascii_case("O") && attr.value == expected);
    }

    // Explicit single-field expectations such as `O=mibcxb` or `CN=...`
    // match only the named attribute. Types are case-insensitive in X.500;
    // values stay exact.
    if let Some(parsed) = parse_subject(expected) {
        if let [wanted] = parsed.as_slice() {
            return attrs.iter().any(|attr| {
                attr.attr_type.eq_ignore_ascii_case(&wanted.attr_type) && attr.value == wanted.value
            });
        }
    }

    false
}

/// Requires a valid signature whose subject contains one of the catalog's
/// expected signer fields. Bare expectations match only the `O`
/// (organizationName) attribute; explicit `TYPE=value` expectations match
/// the named attribute. Matching is exact per parsed subject field:
/// substring matches and malformed subjects/expectations are rejected.
/// An empty expectation list means "any valid signer" (the catalog did not
/// pin a subject).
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
    let Some(attrs) = parse_subject(subject) else {
        return false;
    };
    expected
        .iter()
        .any(|expected| expected_matches(expected, &attrs))
}

#[cfg(windows)]
pub fn verify_signature(path: &Path) -> Result<SignatureInfo, VerifyError> {
    let escaped = path.to_string_lossy().replace('\'', "''");
    let script = format!(
        "$ErrorActionPreference='SilentlyContinue'; \
         $sig = Get-AuthenticodeSignature -LiteralPath '{}'; \
         \"$($sig.Status)|$($sig.SignerCertificate.Subject)\"",
        escaped
    );
    let output = crate::process::hidden_command("powershell")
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

#[cfg(test)]
mod tests {
    use super::*;

    fn valid_signer(subject: &str) -> SignatureInfo {
        SignatureInfo {
            status: SignatureStatus::Valid,
            signer_subject: Some(subject.into()),
        }
    }

    fn expected(values: &[&str]) -> Vec<String> {
        values.iter().map(|value| (*value).to_string()).collect()
    }

    #[test]
    fn matches_exact_signer_field_values() {
        let info = valid_signer("CN=Demo Inc., O=Demo Inc.");
        assert!(signed_by_expected(&info, &expected(&["Demo Inc."])));
        assert!(!signed_by_expected(&info, &expected(&["Other LLC"])));
        assert!(signed_by_expected(
            &info,
            &expected(&["Other LLC", "Demo Inc."])
        ));
        assert!(signed_by_expected(&info, &[]));
    }

    #[test]
    fn matches_explicit_attribute_type_and_value() {
        let info = valid_signer("CN=mibcxb.org, O=mibcxb, OU=Code Signing");
        assert!(signed_by_expected(&info, &expected(&["mibcxb"])));
        assert!(signed_by_expected(&info, &expected(&["CN=mibcxb.org"])));
        assert!(signed_by_expected(&info, &expected(&["O=mibcxb"])));
        assert!(signed_by_expected(&info, &expected(&["o=mibcxb"])));
        assert!(!signed_by_expected(&info, &expected(&["mibcxb.org"])));
        assert!(!signed_by_expected(&info, &expected(&["O=mibcxb.org"])));
        assert!(!signed_by_expected(&info, &expected(&["CN=mibcxb"])));
    }

    #[test]
    fn bare_expectation_only_matches_organization_name() {
        let ou_only = valid_signer("CN=Evil, O=Evil, OU=mibcxb");
        assert!(!signed_by_expected(&ou_only, &expected(&["mibcxb"])));
        assert!(signed_by_expected(&ou_only, &expected(&["OU=mibcxb"])));
        assert!(!signed_by_expected(&ou_only, &expected(&["CN=mibcxb"])));

        let cn_only = valid_signer("CN=mibcxb, O=Evil, OU=Evil");
        assert!(!signed_by_expected(&cn_only, &expected(&["mibcxb"])));

        let organization = valid_signer("CN=Evil, O=mibcxb, OU=Evil");
        assert!(signed_by_expected(&organization, &expected(&["mibcxb"])));
        assert!(signed_by_expected(&organization, &expected(&["O=mibcxb"])));
        assert!(signed_by_expected(&organization, &expected(&["o=mibcxb"])));
        assert!(signed_by_expected(&organization, &expected(&["CN=Evil"])));
        assert!(!signed_by_expected(
            &organization,
            &expected(&["CN=mibcxb"])
        ));

        let lowercase_type = valid_signer("CN=Evil, o=mibcxb, OU=Evil");
        assert!(signed_by_expected(&lowercase_type, &expected(&["mibcxb"])));
        assert!(signed_by_expected(
            &lowercase_type,
            &expected(&["O=mibcxb"])
        ));
    }

    #[test]
    fn rejects_substring_forgeries() {
        let info = valid_signer("CN=mibcxb-fake, O=Evil Corp, OU=Sales");
        assert!(!signed_by_expected(&info, &expected(&["mibcxb"])));
        assert!(!signed_by_expected(&info, &expected(&["Evil"])));
        assert!(!signed_by_expected(&info, &expected(&["mibcxb"])));

        let suffix = valid_signer("CN=Not mibcxb.org, O=Evil");
        assert!(!signed_by_expected(&suffix, &expected(&["mibcxb.org"])));

        let multi = valid_signer("CN=Evil Corp, O=mibcxb fake, OU=Sales");
        assert!(!signed_by_expected(&multi, &expected(&["mibcxb"])));
    }

    #[test]
    fn rejects_multi_field_impersonation() {
        let info = valid_signer("CN=mibcxb, O=Evil Corp");
        assert!(!signed_by_expected(&info, &expected(&["O=mibcxb"])));
        assert!(!signed_by_expected(&info, &expected(&["CN=mibcxb.org"])));

        let other = valid_signer("CN=Evil, O=Evil, OU=Not Trusted");
        assert!(!signed_by_expected(
            &other,
            &expected(&["mibcxb", "Evil Corp"])
        ));
    }

    #[test]
    fn rejects_case_different_values() {
        let info = valid_signer("CN=Demo Inc., O=Demo Inc.");
        assert!(!signed_by_expected(&info, &expected(&["demo inc."])));
        assert!(!signed_by_expected(&info, &expected(&["DEMO INC."])));
        assert!(signed_by_expected(&info, &expected(&["Demo Inc."])));
    }

    #[test]
    fn handles_escaped_quoted_and_multivalued_fields() {
        let escaped = valid_signer(r#"CN=Evil, O=Foo\, Inc., OU=Sales"#);
        assert!(signed_by_expected(&escaped, &expected(&["Foo, Inc."])));
        assert!(!signed_by_expected(&escaped, &expected(&["Foo"])));

        let quoted = valid_signer(r#"CN=Bar, O="Foo, Inc.""#);
        assert!(signed_by_expected(&quoted, &expected(&["Foo, Inc."])));
        assert!(signed_by_expected(&quoted, &expected(&["CN=Bar"])));

        let quoted_cn = valid_signer(r#"CN="Foo, Inc.", O=Bar"#);
        assert!(signed_by_expected(
            &quoted_cn,
            &expected(&[r#"CN="Foo, Inc.""#])
        ));
        assert!(signed_by_expected(
            &quoted_cn,
            &expected(&[r#"CN=Foo\, Inc."#])
        ));
        assert!(!signed_by_expected(&quoted_cn, &expected(&["Foo, Inc."])));

        let hex = valid_signer(r#"O=Demo\20Inc."#);
        assert!(signed_by_expected(&hex, &expected(&["Demo Inc."])));

        let multi_valued = valid_signer("CN=Demo Inc.+O=Demo Inc.");
        assert!(signed_by_expected(&multi_valued, &expected(&["Demo Inc."])));

        let semicolon = valid_signer("CN=Evil; O=Demo Inc.");
        assert!(signed_by_expected(&semicolon, &expected(&["Demo Inc."])));
    }

    #[test]
    fn rejects_malformed_subjects_and_expectations() {
        for subject in [
            "mibcxb",
            "CN=, O=Evil",
            "CN=\"unterminated, O=Demo Inc.",
            "CN=Evil,",
            "CN=Evil,,O=Demo Inc.",
            "CN=Evil\\",
            "CN=Evil\\ZZ, O=Demo Inc.",
            "CN=Evil\"quoted, O=Demo Inc.",
            "CN=Evil, =Demo",
            "CN=Evil\nO=Demo Inc.",
            "CN=Evil, O=\"Demo Inc.\" trailing",
        ] {
            let info = valid_signer(subject);
            assert!(
                !signed_by_expected(&info, &expected(&["Demo Inc.", "Evil"])),
                "malformed subject should be rejected: {subject:?}"
            );
        }

        let valid = valid_signer("CN=Demo Inc., O=Demo Inc.");
        for bad in ["", "   ", "Demo Inc.\n", "\tDemo Inc."] {
            assert!(
                !signed_by_expected(&valid, &expected(&[bad])),
                "malformed expectation should be rejected: {bad:?}"
            );
        }
    }

    #[test]
    fn requires_valid_signature_and_subject_when_pinned() {
        let unknown = SignatureInfo {
            status: SignatureStatus::Valid,
            signer_subject: None,
        };
        assert!(!signed_by_expected(&unknown, &expected(&["Demo Inc."])));

        let not_signed = SignatureInfo {
            status: SignatureStatus::NotSigned,
            signer_subject: Some("CN=Demo Inc., O=Demo Inc.".into()),
        };
        assert!(!signed_by_expected(&not_signed, &expected(&["Demo Inc."])));
    }
}
