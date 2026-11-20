use url::{Host, Url};

use crate::error::DownloadError;

#[derive(Debug, Clone)]
pub struct DownloadPolicy {
    pub allowed_hosts: Vec<String>,
    pub allow_loopback: bool,
    /// When the catalog supplies a SHA-256, redirects to public HTTPS CDNs are
    /// allowed and the hash is the trust anchor. Without a hash this stays
    /// false and every hop must match `allowed_hosts`.
    pub allow_public_redirects: bool,
}

fn normalize_host(host: &str) -> String {
    let host = host.trim_end_matches('.');
    let host = host
        .strip_prefix('[')
        .and_then(|inner| inner.strip_suffix(']'))
        .unwrap_or(host);
    host.to_lowercase()
}

fn is_loopback_ip(host: &Host<&str>) -> bool {
    match host {
        Host::Ipv4(ip) => ip.is_loopback(),
        Host::Ipv6(ip) => ip.is_loopback(),
        Host::Domain(_) => false,
    }
}

fn normalized_host(host: &Host<&str>) -> String {
    match host {
        Host::Domain(domain) => normalize_host(domain),
        Host::Ipv4(ip) => ip.to_string(),
        Host::Ipv6(ip) => ip.to_string(),
    }
}

pub fn host_allowed(host: &str, allowed_hosts: &[String]) -> bool {
    let host = normalize_host(host);
    allowed_hosts.iter().any(|allowed| {
        let allowed = normalize_host(allowed);
        host == allowed || host.ends_with(&format!(".{allowed}"))
    })
}

fn validate_shape(url: &Url, policy: &DownloadPolicy) -> Result<(), DownloadError> {
    let host = url
        .host()
        .ok_or_else(|| DownloadError::Host("missing host".into()))?;
    let host_is_loopback_ip = policy.allow_loopback && is_loopback_ip(&host);

    if url.scheme() != "https" && !(url.scheme() == "http" && host_is_loopback_ip) {
        return Err(DownloadError::Host(format!("scheme {}", url.scheme())));
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Err(DownloadError::Host("userinfo".into()));
    }
    if let Some(port) = url.port() {
        if port != 443 && !(host_is_loopback_ip && port != 0) {
            return Err(DownloadError::Host(format!("port {port}")));
        }
    }
    if matches!(&host, Host::Ipv4(_) | Host::Ipv6(_)) && !host_is_loopback_ip {
        return Err(DownloadError::Host("ip literal".into()));
    }
    Ok(())
}

pub fn validate_download_url(url: &Url, policy: &DownloadPolicy) -> Result<(), DownloadError> {
    validate_shape(url, policy)?;
    let host = url
        .host()
        .ok_or_else(|| DownloadError::Host("missing host".into()))?;
    let host = normalized_host(&host);
    if !host_allowed(&host, &policy.allowed_hosts) {
        return Err(DownloadError::Host(host));
    }
    Ok(())
}

pub fn validate_public_url(url: &Url, policy: &DownloadPolicy) -> Result<(), DownloadError> {
    validate_shape(url, policy)
}

pub fn validate_redirect_url(url: &Url, policy: &DownloadPolicy) -> Result<(), DownloadError> {
    if policy.allow_public_redirects {
        validate_public_url(url, policy)
    } else {
        validate_download_url(url, policy)
    }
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
