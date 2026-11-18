use std::net::IpAddr;
use url::Url;

use crate::error::DownloadError;

#[derive(Debug, Clone)]
pub struct DownloadPolicy {
    pub allowed_hosts: Vec<String>,
    pub allow_loopback: bool,
}

pub fn host_allowed(host: &str, allowed_hosts: &[String]) -> bool {
    let host = host.trim_end_matches('.').to_lowercase();
    allowed_hosts.iter().any(|allowed| {
        let allowed = allowed.trim_end_matches('.').to_lowercase();
        host == allowed || host.ends_with(&format!(".{allowed}"))
    })
}

pub fn validate_download_url(url: &Url, policy: &DownloadPolicy) -> Result<(), DownloadError> {
    if url.scheme() != "https" && !(policy.allow_loopback && url.scheme() == "http") {
        return Err(DownloadError::Host(format!("scheme {}", url.scheme())));
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Err(DownloadError::Host("userinfo".into()));
    }
    if let Some(port) = url.port() {
        if port != 443 && !(policy.allow_loopback && port != 0) {
            return Err(DownloadError::Host(format!("port {port}")));
        }
    }
    let host = url
        .host_str()
        .ok_or_else(|| DownloadError::Host("missing host".into()))?;
    if let Ok(ip) = host.parse::<IpAddr>() {
        if !(policy.allow_loopback && ip.is_loopback()) {
            return Err(DownloadError::Host("ip literal".into()));
        }
    }
    if !host_allowed(host, &policy.allowed_hosts) {
        return Err(DownloadError::Host(host.to_string()));
    }
    Ok(())
}

pub fn safe_filename(url: &Url) -> String {
    let raw = url
        .path_segments()
        .and_then(|mut segments| segments.next_back())
        .unwrap_or("download.exe");
    let decoded = percent_decode(raw);
    let mapped: String = decoded
        .chars()
        .map(|ch| if ch.is_whitespace() { '_' } else { ch })
        .collect();
    let cleaned: String = mapped
        .chars()
        .filter(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '.' | '_' | '-'))
        .collect();
    let trimmed = cleaned.trim_start_matches('.').to_string();
    if trimmed.is_empty() {
        "download.exe".into()
    } else {
        trimmed.chars().take(120).collect()
    }
}

fn percent_decode(raw: &str) -> String {
    let bytes = raw.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' && index + 2 < bytes.len() {
            if let Ok(value) = u8::from_str_radix(&raw[index + 1..index + 3], 16) {
                out.push(value);
                index += 3;
                continue;
            }
        }
        out.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}
