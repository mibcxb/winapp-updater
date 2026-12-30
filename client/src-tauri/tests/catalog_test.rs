use std::collections::HashMap;
use std::io::Cursor;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use base64::Engine;
use client_lib::catalog::verify::canonical_bytes;
use client_lib::catalog::{cache_timestamp, fetch_catalog, load_cached, verify_signed};
use client_lib::error::CatalogError;
use client_lib::types::KeyEntry;
use ed25519_dalek::{Signer, SigningKey};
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
    assert!(catalog.entries.len() >= 2);
    assert!(catalog.entries.iter().any(|e| e.key == "google/chrome"));
    let cached = load_cached(cache.path(), &test_keyring()).unwrap();
    assert_eq!(cached.entries.len(), catalog.entries.len());
}

#[tokio::test]
async fn retries_transient_server_errors() {
    let files = fixture_files();
    let index = files.get("index.json").unwrap().clone();
    let shards: Vec<(String, Vec<u8>)> = files
        .iter()
        .filter(|(name, _)| name.starts_with("shard-"))
        .map(|(name, data)| (name.clone(), data.clone()))
        .collect();
    let hits = Arc::new(AtomicUsize::new(0));
    let server = Arc::new(Server::http("127.0.0.1:0").unwrap());
    let port = server.server_addr().to_ip().unwrap().port();
    let handle = Arc::clone(&server);
    let hits_clone = Arc::clone(&hits);
    std::thread::spawn(move || {
        for request in handle.incoming_requests() {
            let path = request.url().trim_start_matches('/').to_string();
            if path == "index.json" {
                if hits_clone.fetch_add(1, Ordering::SeqCst) == 0 {
                    let _ = request.respond(Response::empty(500));
                    continue;
                }
                let header =
                    Header::from_bytes(&b"Content-Type"[..], &b"application/json"[..]).unwrap();
                let _ = request.respond(Response::new(
                    200.into(),
                    vec![header],
                    Cursor::new(index.clone()),
                    Some(index.len()),
                    None,
                ));
                continue;
            }
            match shards.iter().find(|(name, _)| name == &path) {
                Some((_, data)) => {
                    let header =
                        Header::from_bytes(&b"Content-Type"[..], &b"application/json"[..]).unwrap();
                    let _ = request.respond(Response::new(
                        200.into(),
                        vec![header],
                        Cursor::new(data.clone()),
                        Some(data.len()),
                        None,
                    ));
                }
                None => {
                    let _ = request.respond(Response::empty(404));
                }
            }
        }
    });

    let cache = tempfile::tempdir().unwrap();
    let anchors = tempfile::tempdir().unwrap();
    let catalog = fetch_catalog(
        &format!("http://127.0.0.1:{port}"),
        &test_keyring(),
        cache.path(),
        &anchors.path().join("anchor.json"),
        "",
    )
    .await
    .unwrap();
    assert!(catalog.entries.len() >= 2);
    assert_eq!(hits.load(Ordering::SeqCst), 2);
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
    let anchors = tempfile::tempdir().unwrap();
    let err = fetch_catalog(
        &base,
        &test_keyring(),
        cache.path(),
        &anchors.path().join("anchor.json"),
        "",
    )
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

fn fixture_files() -> HashMap<String, Vec<u8>> {
    let dir = fixture_dir();
    std::fs::read_dir(dir)
        .unwrap()
        .flatten()
        .map(|entry| {
            (
                entry.file_name().to_string_lossy().to_string(),
                std::fs::read(entry.path()).unwrap(),
            )
        })
        .collect()
}

#[tokio::test]
async fn writes_generation_then_pointer_atomically() {
    let base = serve(fixture_files());
    let cache = tempfile::tempdir().unwrap();
    let anchors = tempfile::tempdir().unwrap();
    assert!(cache_timestamp(cache.path()).is_none());
    let catalog = fetch_catalog(
        &base,
        &test_keyring(),
        cache.path(),
        &anchors.path().join("anchor.json"),
        "",
    )
    .await
    .unwrap();

    let pointer = std::fs::read_to_string(cache.path().join("current")).unwrap();
    let pointer = pointer.trim();
    assert!(!pointer.is_empty());
    assert!(cache
        .path()
        .join("generations")
        .join(pointer)
        .join("index.json")
        .exists());
    assert!(cache_timestamp(cache.path()).is_some());
    let cached = load_cached(cache.path(), &test_keyring()).unwrap();
    assert_eq!(cached.entries.len(), catalog.entries.len());
}

#[tokio::test]
async fn load_cached_ignores_an_incomplete_generation() {
    let base = serve(fixture_files());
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

    let orphan = cache.path().join("generations").join("gen-orphan");
    std::fs::create_dir_all(&orphan).unwrap();
    std::fs::write(orphan.join("index.json"), b"{}").unwrap();
    std::fs::write(cache.path().join("index.json"), b"{}").unwrap();

    let cached = load_cached(cache.path(), &test_keyring()).unwrap();
    assert_eq!(cached.entries.len(), catalog.entries.len());
}

#[test]
fn legacy_flat_cache_still_loads() {
    let dir = fixture_dir();
    let cache = tempfile::tempdir().unwrap();
    for entry in std::fs::read_dir(dir).unwrap().flatten() {
        std::fs::copy(entry.path(), cache.path().join(entry.file_name())).unwrap();
    }
    let catalog = load_cached(cache.path(), &test_keyring()).unwrap();
    assert!(catalog.entries.iter().any(|e| e.key == "google/chrome"));
    assert!(cache_timestamp(cache.path()).is_some());
}

fn serve_shared(files: Arc<Mutex<HashMap<String, Vec<u8>>>>) -> String {
    let server = Arc::new(Server::http("127.0.0.1:0").unwrap());
    let port = server.server_addr().to_ip().unwrap().port();
    std::thread::spawn(move || {
        for request in server.incoming_requests() {
            let path = request.url().trim_start_matches('/').to_string();
            let data = files.lock().unwrap().get(&path).cloned();
            match data {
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

fn sign_document(mut doc: serde_json::Value, key: &SigningKey) -> serde_json::Value {
    let mut payload = doc.clone();
    payload.as_object_mut().unwrap().remove("signature");
    let signature = key.sign(&canonical_bytes(&payload));
    doc["signature"]["value"] =
        serde_json::json!(base64::engine::general_purpose::STANDARD.encode(signature.to_bytes()));
    doc
}

fn signed_catalog_files(timestamp: &str) -> HashMap<String, Vec<u8>> {
    let key = SigningKey::from_bytes(&[7u8; 32]);
    let shard_payload = serde_json::json!({
        "schema_version": 1,
        "generated_at": timestamp,
        "apps": [],
        "signature": { "alg": "ed25519", "key_id": "test-2026-11", "value": "" }
    });
    let shard = sign_document(shard_payload, &key);
    let index_payload = serde_json::json!({
        "schema_version": 1,
        "generated_at": timestamp,
        "sharding": { "algo": "sha256_prefix2", "count": 256 },
        "stats": { "apps": 0, "updatable": 0 },
        "shards": ["shard-00.json"],
        "signature": { "alg": "ed25519", "key_id": "test-2026-11", "value": "" }
    });
    let index = sign_document(index_payload, &key);
    let mut files = HashMap::new();
    files.insert("index.json".into(), serde_json::to_vec(&index).unwrap());
    files.insert("shard-00.json".into(), serde_json::to_vec(&shard).unwrap());
    files
}

#[tokio::test]
async fn rollback_anchor_blocks_old_catalog_after_cache_clear() {
    let files = Arc::new(Mutex::new(signed_catalog_files("2026-12-01T00:00:00Z")));
    let base = serve_shared(Arc::clone(&files));
    let cache = tempfile::tempdir().unwrap();
    let anchors = tempfile::tempdir().unwrap();
    let anchor_path = anchors.path().join("catalog_anchor.json");
    let keyring = test_keyring();

    let first = fetch_catalog(&base, &keyring, cache.path(), &anchor_path, "")
        .await
        .unwrap();
    assert_eq!(first.index.generated_at, "2026-12-01T00:00:00Z");
    let anchor_text = std::fs::read_to_string(&anchor_path).unwrap();
    assert!(anchor_text.contains("2026-12-01T00:00:00Z"));

    // Same timestamp is accepted.
    fetch_catalog(&base, &keyring, cache.path(), &anchor_path, "")
        .await
        .unwrap();

    // Clear the disk cache; the persistent anchor must still reject an older signed catalog.
    std::fs::remove_dir_all(cache.path()).unwrap();
    std::fs::create_dir_all(cache.path()).unwrap();
    *files.lock().unwrap() = signed_catalog_files("2026-11-01T00:00:00Z");
    let err = fetch_catalog(&base, &keyring, cache.path(), &anchor_path, "")
        .await
        .unwrap_err();
    assert!(matches!(err, CatalogError::Rollback(_, _)));
    assert!(std::fs::read_to_string(&anchor_path)
        .unwrap()
        .contains("2026-12-01T00:00:00Z"));

    // A newer catalog is accepted and advances the anchor.
    *files.lock().unwrap() = signed_catalog_files("2026-12-02T00:00:00Z");
    let newer = fetch_catalog(&base, &keyring, cache.path(), &anchor_path, "")
        .await
        .unwrap();
    assert_eq!(newer.index.generated_at, "2026-12-02T00:00:00Z");
    assert!(std::fs::read_to_string(&anchor_path)
        .unwrap()
        .contains("2026-12-02T00:00:00Z"));
}

#[tokio::test]
async fn rollback_anchor_is_isolated_per_catalog_url() {
    let files_a = Arc::new(Mutex::new(signed_catalog_files("2026-12-10T00:00:00Z")));
    let files_b = Arc::new(Mutex::new(signed_catalog_files("2026-11-01T00:00:00Z")));
    let base_a = serve_shared(Arc::clone(&files_a));
    let base_b = serve_shared(Arc::clone(&files_b));
    let cache_a = tempfile::tempdir().unwrap();
    let cache_b = tempfile::tempdir().unwrap();
    let anchors = tempfile::tempdir().unwrap();
    let anchor_path = anchors.path().join("catalog_anchor.json");
    let keyring = test_keyring();

    fetch_catalog(&base_a, &keyring, cache_a.path(), &anchor_path, "")
        .await
        .unwrap();
    // A different catalog URL has its own first-run anchor.
    let other = fetch_catalog(&base_b, &keyring, cache_b.path(), &anchor_path, "")
        .await
        .unwrap();
    assert_eq!(other.index.generated_at, "2026-11-01T00:00:00Z");

    // Switching back to the first URL still enforces its previously accepted anchor.
    *files_a.lock().unwrap() = signed_catalog_files("2026-11-15T00:00:00Z");
    let err = fetch_catalog(&base_a, &keyring, cache_a.path(), &anchor_path, "")
        .await
        .unwrap_err();
    assert!(matches!(err, CatalogError::Rollback(_, _)));
    let anchor_text = std::fs::read_to_string(&anchor_path).unwrap();
    assert!(anchor_text.contains("2026-12-10T00:00:00Z"));
    assert!(anchor_text.contains("2026-11-01T00:00:00Z"));
}

#[tokio::test]
async fn invalid_anchor_store_fails_closed() {
    let files = Arc::new(Mutex::new(signed_catalog_files("2026-12-01T00:00:00Z")));
    let base = serve_shared(files);
    let cache = tempfile::tempdir().unwrap();
    let anchors = tempfile::tempdir().unwrap();
    let anchor_path = anchors.path().join("catalog_anchor.json");
    for bad in [
        "not json",
        r#"{"schema_version":2,"catalogs":{}}"#,
        r#"{"schema_version":1,"catalogs":{"https://example.com":""}}"#,
    ] {
        std::fs::write(&anchor_path, bad).unwrap();
        let err = fetch_catalog(&base, &test_keyring(), cache.path(), &anchor_path, "")
            .await
            .unwrap_err();
        assert!(matches!(err, CatalogError::Anchor(_)));
    }
}

#[tokio::test]
async fn fetch_rejects_non_https_non_loopback_catalog() {
    let cache = tempfile::tempdir().unwrap();
    let anchors = tempfile::tempdir().unwrap();
    let err = fetch_catalog(
        "http://example.com/current",
        &test_keyring(),
        cache.path(),
        &anchors.path().join("catalog_anchor.json"),
        "",
    )
    .await
    .unwrap_err();
    assert!(matches!(err, CatalogError::Url(_)));
}
