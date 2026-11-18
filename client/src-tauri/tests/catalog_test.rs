use std::collections::HashMap;
use std::io::Cursor;
use std::path::PathBuf;
use std::sync::Arc;

use base64::Engine;
use client_lib::catalog::{fetch_catalog, load_cached, verify_signed};
use client_lib::error::CatalogError;
use client_lib::types::KeyEntry;
use ed25519_dalek::SigningKey;
use tiny_http::{Header, Response, Server};

fn fixture_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../shared/fixtures/catalog-signed")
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
                        Header::from_bytes(&b"Content-Type"[..], &b"application/json"[..]).unwrap();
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
async fn fetches_verifies_and_caches_fixture() {
    let dir = fixture_dir();
    let mut files = HashMap::new();
    for entry in std::fs::read_dir(&dir).unwrap().flatten() {
        files.insert(
            entry.file_name().to_string_lossy().to_string(),
            std::fs::read(entry.path()).unwrap(),
        );
    }
    let base = serve(files);
    let cache = tempfile::tempdir().unwrap();
    let catalog = fetch_catalog(&base, &test_keyring(), cache.path())
        .await
        .unwrap();
    assert!(catalog.entries.len() >= 2);
    assert!(catalog.entries.iter().any(|e| e.key == "google/chrome"));
    let cached = load_cached(cache.path(), &test_keyring()).unwrap();
    assert_eq!(cached.entries.len(), catalog.entries.len());
}

#[tokio::test]
async fn rejects_tampered_index() {
    let dir = fixture_dir();
    let mut index: serde_json::Value =
        serde_json::from_slice(&std::fs::read(dir.join("index.json")).unwrap()).unwrap();
    index["stats"]["apps"] = serde_json::json!(999);
    let mut files = HashMap::new();
    files.insert(
        "index.json".to_string(),
        serde_json::to_vec(&index).unwrap(),
    );
    let base = serve(files);
    let cache = tempfile::tempdir().unwrap();
    let err = fetch_catalog(&base, &test_keyring(), cache.path())
        .await
        .unwrap_err();
    assert!(matches!(err, CatalogError::Signature));
}

#[test]
fn verify_rejects_unknown_key_id() {
    let doc: serde_json::Value =
        serde_json::from_slice(&std::fs::read(fixture_dir().join("index.json")).unwrap()).unwrap();
    assert!(verify_signed(&doc, &[]).is_err());
}
