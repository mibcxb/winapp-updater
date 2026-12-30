use std::collections::{BTreeMap, HashMap};
use std::io::Cursor;
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicBool;
use std::sync::Arc;

use base64::Engine;
use client_lib::catalog::{fetch_catalog, load_cached};
use client_lib::download::guard::DownloadPolicy;
use client_lib::orchestrate::build_report;
use client_lib::types::*;
use ed25519_dalek::SigningKey;
use tiny_http::{Header, Response, Server};

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn test_keyring() -> Vec<KeyEntry> {
    let key = SigningKey::from_bytes(&[7u8; 32]);
    vec![KeyEntry {
        key_id: "test-2026-11".into(),
        public_key_b64: base64::engine::general_purpose::STANDARD
            .encode(key.verifying_key().to_bytes()),
    }]
}

fn serve(files: HashMap<String, Vec<u8>>) -> String {
    let server = Arc::new(Server::http("127.0.0.1:0").unwrap());
    let port = server.server_addr().to_ip().unwrap().port();
    let files = Arc::new(files);
    let handle = Arc::clone(&server);
    std::thread::spawn(move || {
        for request in handle.incoming_requests() {
            let path = request.url().trim_start_matches('/').to_string();
            match files.get(&path) {
                Some(bytes) => {
                    let header =
                        Header::from_bytes(&b"Content-Type"[..], &b"application/octet-stream"[..])
                            .unwrap();
                    let _ = request.respond(Response::new(
                        200.into(),
                        vec![header],
                        Cursor::new(bytes.clone()),
                        Some(bytes.len()),
                        None,
                    ));
                }
                None => {
                    let _ = request.respond(Response::empty(404));
                }
            }
        }
    });
    format!("http://127.0.0.1:{port}")
}

#[tokio::test]
#[ignore = "run scripts/make_e2e_fixture.py first"]
async fn end_to_end_fixture_to_verified_download() {
    let fixture = repo_root().join("build/e2e");
    if !fixture.join("catalog/index.json").exists() {
        panic!("run scripts/make_e2e_fixture.py first");
    }

    let mut files: HashMap<String, Vec<u8>> = HashMap::new();
    for entry in std::fs::read_dir(fixture.join("catalog"))
        .unwrap()
        .flatten()
    {
        files.insert(
            entry.file_name().to_string_lossy().to_string(),
            std::fs::read(entry.path()).unwrap(),
        );
    }
    for entry in std::fs::read_dir(fixture.join("files")).unwrap().flatten() {
        files.insert(
            format!("files/{}", entry.file_name().to_string_lossy()),
            std::fs::read(entry.path()).unwrap(),
        );
    }
    let base = serve(files);

    let cache = tempfile::tempdir().unwrap();
    let anchors = tempfile::tempdir().unwrap();
    let catalog = fetch_catalog(
        &base,
        &test_keyring(),
        cache.path(),
        &anchors.path().join("anchor.json"),
        "",
    )
    .await
    .unwrap();
    let cached = load_cached(cache.path(), &test_keyring()).unwrap();
    assert_eq!(cached.entries.len(), catalog.entries.len());

    let app = LocalApp {
        name: "Demo App".into(),
        version: Some("1.0.0".into()),
        publisher: Some("Demo Inc.".into()),
        product_name: Some("Demo App".into()),
        exe_path: Some(PathBuf::from(r"C:\Demo\demo.exe")),
        install_path: Some(PathBuf::from(r"C:\Demo")),
        uninstall_string: None,
        local_id: r"c:\demo\demo.exe".into(),
        source: Source::Registry,
    };
    let report = build_report(&[app], &catalog, &BTreeMap::new());
    assert_eq!(report.updatable.len(), 1);
    assert_eq!(report.updatable[0].latest_version.as_deref(), Some("9.9.9"));

    let mut entry = catalog
        .entries
        .iter()
        .find(|entry| entry.key == "demo/app")
        .unwrap()
        .clone();
    entry.download.url = Some(format!("{base}/files/demo-setup.exe"));
    let policy = DownloadPolicy {
        allowed_hosts: vec!["127.0.0.1".into()],
        allow_loopback: true,
        allow_public_redirects: false,
    };
    let dir = tempfile::tempdir().unwrap();
    let path = client_lib::download::download(
        &entry,
        &policy,
        dir.path(),
        "",
        &AtomicBool::new(false),
        |_, _| {},
    )
    .await
    .unwrap();

    let expected = std::fs::read(fixture.join("files/demo-setup.exe")).unwrap();
    assert_eq!(std::fs::read(&path).unwrap(), expected);
    assert_eq!(
        std::fs::metadata(&path).unwrap().len(),
        entry.download.size.unwrap()
    );
    assert!(Path::new(&path).exists());

    #[cfg(windows)]
    assert!(std::fs::read(format!("{}:Zone.Identifier", path.display()))
        .unwrap()
        .windows(b"ZoneId=3".len())
        .any(|window| window == b"ZoneId=3"));
}
