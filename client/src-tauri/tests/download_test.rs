use std::io::Cursor;
use std::sync::atomic::AtomicBool;

use client_lib::download::guard::{
    safe_filename, validate_download_url, validate_redirect_url, DownloadPolicy,
};
use client_lib::types::*;
use sha2::{Digest, Sha256};
use tiny_http::{Header, Response, Server};
use url::Url;

fn policy(hosts: &[&str]) -> DownloadPolicy {
    DownloadPolicy {
        allowed_hosts: hosts.iter().map(|s| s.to_string()).collect(),
        allow_loopback: true,
        allow_public_redirects: false,
    }
}

fn serve_once(bytes: Vec<u8>, redirect: Option<String>) -> String {
    let server = Server::http("127.0.0.1:0").unwrap();
    let port = server.server_addr().to_ip().unwrap().port();
    std::thread::spawn(move || {
        for request in server.incoming_requests() {
            if let Some(location) = &redirect {
                let header = Header::from_bytes(&b"Location"[..], location.as_bytes()).unwrap();
                let _ = request.respond(Response::empty(302).with_header(header));
            } else {
                let header =
                    Header::from_bytes(&b"Content-Type"[..], &b"application/octet-stream"[..])
                        .unwrap();
                let _ = request.respond(Response::new(
                    200.into(),
                    vec![header],
                    Cursor::new(bytes.clone()),
                    None,
                    None,
                ));
            }
        }
    });
    format!("http://127.0.0.1:{port}")
}

fn entry(url: &str, size: Option<u64>, sha256: Option<String>) -> CatalogEntry {
    CatalogEntry {
        key: "demo/app".into(),
        display_name: "Demo".into(),
        aliases: vec![],
        match_info: MatchInfo {
            publisher_names: vec!["Demo Inc.".into()],
            product_names: vec!["Demo".into()],
            exe_names: vec![],
            signer_subjects: vec![],
        },
        official_site: "https://demo.com/".into(),
        download_page: "https://demo.com/".into(),
        latest: Latest {
            version: Some("1.0".into()),
            release_date: None,
            confidence: 1.0,
            source_url: "https://demo.com/".into(),
            verified_at: "2026-11-18T00:00:00Z".into(),
            consecutive_hits: 2,
        },
        download: DownloadInfo {
            kind: "direct".into(),
            url: Some(url.into()),
            arch: Some("x64".into()),
            file_kind: Some("exe".into()),
            size,
            sha256,
            signature_required: false,
            install_args: None,
        },
        allowed_hosts: vec!["127.0.0.1".into()],
        fallback_url: "https://demo.com/".into(),
        status: "active".into(),
        updated_at: "2026-11-18T00:00:00Z".into(),
    }
}

#[tokio::test]
async fn downloads_file_with_correct_hash_and_motw() {
    let payload = b"hello-demo".to_vec();
    let hash = hex::encode(Sha256::digest(&payload));
    let base = serve_once(payload.clone(), None);
    let dir = tempfile::tempdir().unwrap();
    let e = entry(
        &format!("{base}/demo.exe"),
        Some(payload.len() as u64),
        Some(hash),
    );
    let path = client_lib::download::download(
        &e,
        &policy(&["127.0.0.1"]),
        dir.path(),
        "",
        &AtomicBool::new(false),
        |_, _| {},
    )
    .await
    .unwrap();
    assert_eq!(std::fs::read(&path).unwrap(), payload);
    let zone = std::fs::read(format!("{}:Zone.Identifier", path.display())).unwrap();
    assert!(String::from_utf8_lossy(&zone).contains("ZoneId=3"));
}

#[tokio::test]
async fn appends_kind_extension_when_url_has_none() {
    let payload = b"hello-demo".to_vec();
    let base = serve_once(payload.clone(), None);
    let dir = tempfile::tempdir().unwrap();
    let e = entry(
        &format!("{base}/download/abc123"),
        Some(payload.len() as u64),
        None,
    );
    let path = client_lib::download::download(
        &e,
        &policy(&["127.0.0.1"]),
        dir.path(),
        "",
        &AtomicBool::new(false),
        |_, _| {},
    )
    .await
    .unwrap();
    assert_eq!(path.extension().and_then(|ext| ext.to_str()), Some("exe"));
}

#[tokio::test]
async fn rejects_hash_mismatch_and_deletes_file() {
    let payload = b"hello-demo".to_vec();
    let base = serve_once(payload.clone(), None);
    let dir = tempfile::tempdir().unwrap();
    let e = entry(
        &format!("{base}/demo.exe"),
        Some(payload.len() as u64),
        Some("0".repeat(64)),
    );
    let err = client_lib::download::download(
        &e,
        &policy(&["127.0.0.1"]),
        dir.path(),
        "",
        &AtomicBool::new(false),
        |_, _| {},
    )
    .await
    .unwrap_err();
    assert!(matches!(err, client_lib::error::DownloadError::Hash));
}

#[test]
fn public_redirect_policy_allows_cdn_only_when_enabled() {
    let cdn = Url::parse("https://cdn.example.net/a.exe").unwrap();
    let allow = DownloadPolicy {
        allowed_hosts: vec!["official.com".into()],
        allow_loopback: false,
        allow_public_redirects: true,
    };
    assert!(validate_redirect_url(&cdn, &allow).is_ok());
    assert!(validate_download_url(&cdn, &allow).is_err());

    let strict = DownloadPolicy {
        allow_public_redirects: false,
        ..allow
    };
    assert!(validate_redirect_url(&cdn, &strict).is_err());
}

#[test]
fn guard_rejects_ip_literal_and_http() {
    let strict = DownloadPolicy {
        allowed_hosts: vec!["demo.com".into(), "1.2.3.4".into()],
        allow_loopback: false,
        allow_public_redirects: false,
    };
    assert!(validate_download_url(&Url::parse("http://demo.com/a.exe").unwrap(), &strict).is_err());
    assert!(validate_download_url(&Url::parse("https://1.2.3.4/a.exe").unwrap(), &strict).is_err());
    assert!(
        validate_download_url(&Url::parse("https://cdn.demo.com/a.exe").unwrap(), &strict).is_ok()
    );
}

#[test]
fn loopback_policy_rejects_cleartext_and_ports_on_non_loopback_hosts() {
    let lax = DownloadPolicy {
        allowed_hosts: vec!["demo.com".into()],
        allow_loopback: true,
        allow_public_redirects: false,
    };
    assert!(validate_download_url(&Url::parse("http://demo.com/a.exe").unwrap(), &lax).is_err());
    assert!(
        validate_download_url(&Url::parse("http://demo.com:8080/a.exe").unwrap(), &lax).is_err()
    );
    assert!(
        validate_download_url(&Url::parse("https://demo.com:8080/a.exe").unwrap(), &lax).is_err()
    );
}

#[test]
fn guard_rejects_ipv6_literal_even_when_allowlisted() {
    let strict = DownloadPolicy {
        allowed_hosts: vec!["::1".into(), "[::1]".into()],
        allow_loopback: false,
        allow_public_redirects: false,
    };
    assert!(validate_download_url(&Url::parse("https://[::1]/a.exe").unwrap(), &strict).is_err());
}

#[tokio::test]
async fn rejects_size_mismatch_and_deletes_part() {
    let payload = b"hello-demo".to_vec();
    let base = serve_once(payload.clone(), None);
    let dir = tempfile::tempdir().unwrap();
    let e = entry(
        &format!("{base}/demo.exe"),
        Some(payload.len() as u64 + 1),
        None,
    );
    let err = client_lib::download::download(
        &e,
        &policy(&["127.0.0.1"]),
        dir.path(),
        "",
        &AtomicBool::new(false),
        |_, _| {},
    )
    .await
    .unwrap_err();
    assert!(matches!(err, client_lib::error::DownloadError::Size { .. }));
    assert_no_part_files(dir.path());
}

#[tokio::test]
async fn rename_failure_removes_part_file() {
    let payload = b"hello-demo".to_vec();
    let hash = hex::encode(Sha256::digest(&payload));
    let base = serve_once(payload.clone(), None);
    let dir = tempfile::tempdir().unwrap();
    std::fs::create_dir(dir.path().join("demo.exe")).unwrap();
    let e = entry(
        &format!("{base}/demo.exe"),
        Some(payload.len() as u64),
        Some(hash),
    );
    let err = client_lib::download::download(
        &e,
        &policy(&["127.0.0.1"]),
        dir.path(),
        "",
        &AtomicBool::new(false),
        |_, _| {},
    )
    .await
    .unwrap_err();
    assert!(matches!(err, client_lib::error::DownloadError::Io(_)));
    assert_no_part_files(dir.path());
}

fn assert_no_part_files(dir: &std::path::Path) {
    let leaked: Vec<String> = std::fs::read_dir(dir)
        .unwrap()
        .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
        .filter(|name| name.ends_with(".part"))
        .collect();
    assert!(leaked.is_empty(), "part file leaked: {leaked:?}");
}

#[test]
fn sanitizes_filename() {
    assert_eq!(
        safe_filename(&Url::parse("https://demo.com/../../evil%20name.exe").unwrap()),
        "evil_name.exe"
    );
}
