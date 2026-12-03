pub mod guard;
pub mod registry;

use std::io::Write;
use std::net::{IpAddr, SocketAddr, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use futures_util::StreamExt;
use sha2::{Digest, Sha256};
use url::Url;

use crate::error::DownloadError;
use crate::types::CatalogEntry;
use guard::{safe_filename, validate_download_url, validate_redirect_url, DownloadPolicy};

pub use guard::{host_allowed, DownloadPolicy as Policy};

struct PartFile<'a> {
    path: &'a Path,
    armed: bool,
}

impl<'a> PartFile<'a> {
    fn new(path: &'a Path) -> Self {
        Self { path, armed: true }
    }

    fn disarm(&mut self) {
        self.armed = false;
    }
}

impl Drop for PartFile<'_> {
    fn drop(&mut self) {
        if self.armed {
            let _ = std::fs::remove_file(self.path);
        }
    }
}

fn filename_with_kind(mut name: String, kind: Option<&str>) -> String {
    let Some(kind) = kind.filter(|kind| matches!(*kind, "exe" | "msi")) else {
        return name;
    };
    let lower = name.to_ascii_lowercase();
    if lower.ends_with(&format!(".{kind}")) || lower.ends_with(".exe") || lower.ends_with(".msi") {
        return name;
    }
    let suffix = format!(".{kind}");
    let keep = 120usize.saturating_sub(suffix.len());
    name = name.chars().take(keep).collect();
    name.push_str(&suffix);
    name
}

pub fn mark_of_the_web(path: &Path) -> std::io::Result<()> {
    let ads = format!("{}:Zone.Identifier", path.display());
    std::fs::write(ads, "[ZoneTransfer]\r\nZoneId=3\r\n")
}

/// Remove previously downloaded versions for the same app, keeping only the
/// version whose directory contains the installer we just verified.
pub fn prune_other_versions(key_dir: &Path, keep: &Path) -> std::io::Result<()> {
    for entry in std::fs::read_dir(key_dir)? {
        let entry = entry?;
        let path = entry.path();
        if path != keep && entry.file_type()?.is_dir() {
            std::fs::remove_dir_all(path)?;
        }
    }
    Ok(())
}

fn is_public_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(value) => {
            !(value.is_private()
                || value.is_loopback()
                || value.is_link_local()
                || value.is_unspecified()
                || value.is_multicast()
                || value.is_broadcast()
                || value.is_documentation())
        }
        IpAddr::V6(value) => {
            let segments = value.segments();
            !(value.is_loopback()
                || value.is_unspecified()
                || value.is_multicast()
                || (segments[0] & 0xfe00) == 0xfc00
                || (segments[0] & 0xffc0) == 0xfe80
                || segments[0] == 0x2002
                || (segments[0] == 0x0064 && segments[1] == 0xff9b))
        }
    }
}

async fn ensure_public_redirect(
    url: &Url,
    policy: &DownloadPolicy,
) -> Result<Vec<SocketAddr>, DownloadError> {
    if policy.allow_loopback && matches!(url.host_str(), Some("127.0.0.1" | "localhost" | "::1")) {
        return Ok(Vec::new());
    }
    let host = url
        .host_str()
        .ok_or_else(|| DownloadError::Host("missing host".into()))?
        .to_string();
    let port = url.port_or_known_default().unwrap_or(443);
    let resolved = tokio::task::spawn_blocking(move || {
        (host.as_str(), port)
            .to_socket_addrs()
            .map(|iter| iter.collect::<Vec<_>>())
    })
    .await;
    let addresses = match resolved {
        Ok(Ok(addresses)) => addresses,
        Ok(Err(err)) => {
            return Err(DownloadError::Host(format!("重定向域名解析失败：{err}")));
        }
        Err(err) => {
            return Err(DownloadError::Host(format!(
                "重定向域名解析任务失败：{err}"
            )));
        }
    };
    if addresses.is_empty() {
        return Err(DownloadError::Host("重定向域名没有可用地址".into()));
    }
    for address in &addresses {
        if !is_public_ip(address.ip()) {
            return Err(DownloadError::Host(format!(
                "private address: {}",
                address.ip()
            )));
        }
    }
    Ok(addresses)
}

fn build_download_client(
    proxy_url: &str,
    resolve: Option<(&str, &[SocketAddr])>,
) -> Result<reqwest::Client, DownloadError> {
    let mut builder = crate::net::client_builder(proxy_url)
        .map_err(DownloadError::Network)?
        .connect_timeout(Duration::from_secs(15))
        .read_timeout(Duration::from_secs(30))
        .redirect(reqwest::redirect::Policy::none());
    if let Some((host, addresses)) = resolve {
        if !addresses.is_empty() {
            builder = builder.resolve_to_addrs(host, addresses);
        }
    }
    builder
        .build()
        .map_err(|err| DownloadError::Network(err.to_string()))
}

async fn send_download_request(
    proxy_url: &str,
    url: &Url,
    resolve: Option<(&str, &[SocketAddr])>,
) -> Result<reqwest::Response, DownloadError> {
    build_download_client(proxy_url, resolve)?
        .get(url.clone())
        .send()
        .await
        .map_err(|err| DownloadError::Network(err.to_string()))
}

pub async fn download(
    entry: &CatalogEntry,
    policy: &DownloadPolicy,
    dir: &Path,
    proxy_url: &str,
    cancel: &AtomicBool,
    progress: impl Fn(u64, Option<u64>),
) -> Result<PathBuf, DownloadError> {
    let raw_url = entry
        .download
        .url
        .as_deref()
        .ok_or_else(|| DownloadError::Host("no url".into()))?;
    let mut url = Url::parse(raw_url).map_err(|_| DownloadError::Host("bad url".into()))?;
    validate_download_url(&url, policy)?;

    let mut pinned: Option<(String, Vec<SocketAddr>)> = None;
    let mut response = send_download_request(proxy_url, &url, None).await?;
    for _ in 0..5 {
        if !response.status().is_redirection() {
            break;
        }
        let location = response
            .headers()
            .get("location")
            .and_then(|v| v.to_str().ok())
            .ok_or(DownloadError::Redirects)?;
        url = url.join(location).map_err(|_| DownloadError::Redirects)?;
        validate_redirect_url(&url, policy)?;
        if policy.allow_public_redirects
            && !host_allowed(url.host_str().unwrap_or(""), &policy.allowed_hosts)
        {
            let addresses = ensure_public_redirect(&url, policy).await?;
            let host = url.host_str().unwrap_or("").to_string();
            pinned = (!addresses.is_empty()).then_some((host, addresses));
        }
        let resolve = pinned
            .as_ref()
            .map(|(host, addresses)| (host.as_str(), addresses.as_slice()));
        response = send_download_request(proxy_url, &url, resolve).await?;
    }
    if !response.status().is_success() {
        return Err(DownloadError::Network(format!(
            "status {}",
            response.status()
        )));
    }

    let total = response.content_length().or(entry.download.size);
    std::fs::create_dir_all(dir)?;
    let filename = filename_with_kind(safe_filename(&url), entry.download.file_kind.as_deref());
    let final_path = dir.join(&filename);
    let part_path = dir.join(format!("{filename}.part"));
    let mut part_file = PartFile::new(&part_path);
    let mut file = std::fs::File::create(&part_path)?;
    let mut hasher = Sha256::new();
    let mut received: u64 = 0;
    let mut last_progress = Instant::now();
    progress(0, total);
    let mut stream = response.bytes_stream();
    while let Some(chunk) = stream.next().await {
        if cancel.load(Ordering::Relaxed) {
            return Err(DownloadError::Cancelled);
        }
        let chunk = chunk.map_err(|e| DownloadError::Network(e.to_string()))?;
        hasher.update(&chunk);
        file.write_all(&chunk)?;
        received += chunk.len() as u64;
        if last_progress.elapsed() >= Duration::from_millis(100) || Some(received) == total {
            progress(received, total);
            last_progress = Instant::now();
        }
    }
    progress(received, total);
    file.sync_all()?;
    drop(file);

    if let Some(expected) = entry.download.size {
        if expected != received {
            return Err(DownloadError::Size {
                expected,
                actual: received,
            });
        }
    }
    if let Some(expected) = &entry.download.sha256 {
        let digest = hex::encode(hasher.finalize());
        if !digest.eq_ignore_ascii_case(expected) {
            return Err(DownloadError::Hash);
        }
    }
    let _ = std::fs::remove_file(&final_path);
    std::fs::rename(&part_path, &final_path)?;
    part_file.disarm();
    if let Err(err) = mark_of_the_web(&final_path) {
        tracing::warn!(?err, "failed to set mark-of-the-web");
    }
    Ok(final_path)
}
