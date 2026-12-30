pub mod verify;

use std::collections::{BTreeMap, HashSet};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::error::CatalogError;
use crate::types::{Catalog, CatalogEntry, CatalogIndex, CatalogShard, KeyEntry};
pub use verify::verify_signed;

#[cfg(debug_assertions)]
const BUILTIN_KEYRING: &str = include_str!("../../keys.dev.json");
#[cfg(not(debug_assertions))]
const BUILTIN_KEYRING: &str = include_str!("../../keys.prod.json");
const CURRENT_POINTER: &str = "current";
const GENERATIONS_DIR: &str = "generations";
const KEEP_GENERATIONS: usize = 2;
const ANCHOR_SCHEMA_VERSION: u32 = 1;
const ANCHOR_FILE_NAME: &str = "catalog_anchor.json";
static ANCHOR_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

#[derive(Debug, Serialize, Deserialize)]
struct AnchorStore {
    schema_version: u32,
    catalogs: BTreeMap<String, String>,
}

/// Persistent rollback anchor path, kept outside the disposable catalog cache
/// directory so clearing the cache or switching catalog URLs cannot erase it.
pub fn anchor_file(data_dir: &Path) -> PathBuf {
    data_dir.join(ANCHOR_FILE_NAME)
}

fn valid_anchor_timestamp(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 64
        && value
            .chars()
            .all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '-' | ':' | '.' | '+'))
}

fn load_anchor_store(path: &Path) -> Result<Option<AnchorStore>, CatalogError> {
    match std::fs::read_to_string(path) {
        Ok(text) => {
            let store: AnchorStore = serde_json::from_str(&text)
                .map_err(|err| CatalogError::Anchor(format!("invalid anchor store: {err}")))?;
            if store.schema_version != ANCHOR_SCHEMA_VERSION {
                return Err(CatalogError::Anchor(format!(
                    "unsupported anchor store schema: {}",
                    store.schema_version
                )));
            }
            for (identity, stamp) in &store.catalogs {
                if identity.is_empty() || !valid_anchor_timestamp(stamp) {
                    return Err(CatalogError::Anchor(
                        "invalid anchor store entry".to_string(),
                    ));
                }
            }
            Ok(Some(store))
        }
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(err) => Err(CatalogError::Anchor(format!(
            "cannot read anchor store: {err}"
        ))),
    }
}

fn record_anchor(path: &Path, identity: &str, generated_at: &str) -> Result<(), CatalogError> {
    if !valid_anchor_timestamp(generated_at) {
        return Err(CatalogError::Anchor(
            "invalid generated_at timestamp".to_string(),
        ));
    }
    let _guard = ANCHOR_LOCK
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    let mut store = match load_anchor_store(path)? {
        Some(store) => store,
        None => AnchorStore {
            schema_version: ANCHOR_SCHEMA_VERSION,
            catalogs: BTreeMap::new(),
        },
    };
    if let Some(existing) = store.catalogs.get(identity).cloned() {
        if generated_at < existing.as_str() {
            return Err(CatalogError::Rollback(existing, generated_at.to_string()));
        }
        if generated_at == existing {
            return Ok(());
        }
    }
    store
        .catalogs
        .insert(identity.to_string(), generated_at.to_string());
    let parent = path
        .parent()
        .ok_or_else(|| CatalogError::Anchor("anchor path has no parent".into()))?;
    let name = path
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| CatalogError::Anchor("anchor path has invalid file name".into()))?;
    crate::state::save_json(parent, name, &store)?;
    Ok(())
}

fn catalog_identity(catalog_url: &str) -> Result<String, CatalogError> {
    let mut url = url::Url::parse(catalog_url).map_err(|err| CatalogError::Url(err.to_string()))?;
    url.set_query(None);
    url.set_fragment(None);
    let base_path = url
        .path()
        .strip_suffix("/index.json")
        .unwrap_or(url.path())
        .to_string();
    url.set_path(if base_path.is_empty() {
        "/"
    } else {
        &base_path
    });
    Ok(url.as_str().trim_end_matches('/').to_string())
}

fn valid_shard_name(name: &str) -> bool {
    if name.is_empty() || name.len() > 128 {
        return false;
    }
    if name == "." || name == ".." || name.contains("..") {
        return false;
    }
    name.chars()
        .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'))
}

fn check_shard_generation(index: &CatalogIndex, shard: &CatalogShard) -> Result<(), CatalogError> {
    if shard.generated_at != index.generated_at {
        return Err(CatalogError::Schema("shard generation mismatch".into()));
    }
    Ok(())
}

fn write_atomic(dir: &Path, name: &str, bytes: &[u8]) -> Result<(), CatalogError> {
    let mut tmp = tempfile::NamedTempFile::new_in(dir)?;
    tmp.write_all(bytes)?;
    tmp.as_file_mut().sync_all()?;
    tmp.persist(dir.join(name)).map_err(|e| e.error)?;
    Ok(())
}

fn valid_generation_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 128
        && name != "."
        && name != ".."
        && !name.contains("..")
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'))
}

fn generation_name(index_bytes: &[u8]) -> String {
    let digest = Sha256::digest(index_bytes);
    format!("gen-{}", &hex::encode(digest)[..16])
}

fn read_pointer(dir: &Path) -> Option<String> {
    let raw = std::fs::read_to_string(dir.join(CURRENT_POINTER)).ok()?;
    let name = raw.trim();
    valid_generation_name(name).then(|| name.to_string())
}

pub fn cache_timestamp(dir: &Path) -> Option<SystemTime> {
    let pointer = dir.join(CURRENT_POINTER);
    let path = if pointer.exists() {
        pointer
    } else {
        dir.join("index.json")
    };
    std::fs::metadata(path)
        .and_then(|meta| meta.modified())
        .ok()
}

fn prune_generations(dir: &Path, current: &str) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    let mut generations: Vec<(SystemTime, PathBuf)> = entries
        .flatten()
        .filter_map(|entry| {
            let path = entry.path();
            let name = entry.file_name().to_string_lossy().to_string();
            if !entry.file_type().ok()?.is_dir() || !valid_generation_name(&name) {
                return None;
            }
            let modified = entry.metadata().ok()?.modified().ok()?;
            Some((modified, path))
        })
        .collect();
    generations.sort_by_key(|generation| std::cmp::Reverse(generation.0));

    let mut kept_others = 0;
    for (_, path) in generations {
        let is_current = path
            .file_name()
            .map(|name| name.to_string_lossy() == current)
            .unwrap_or(false);
        if is_current {
            continue;
        }
        if kept_others + 1 < KEEP_GENERATIONS {
            kept_others += 1;
        } else {
            let _ = std::fs::remove_dir_all(&path);
        }
    }
}

pub fn keyring() -> Vec<KeyEntry> {
    load_keyring(BUILTIN_KEYRING).unwrap_or_default()
}

pub fn load_keyring(raw: &str) -> Result<Vec<KeyEntry>, CatalogError> {
    serde_json::from_str(raw).map_err(CatalogError::Json)
}

fn parse_signed(doc: &Value, keyring: &[KeyEntry]) -> Result<(), CatalogError> {
    verify_signed(doc, keyring)?;
    Ok(())
}

pub fn parse_index(doc: &Value) -> Result<CatalogIndex, CatalogError> {
    let index: CatalogIndex = serde_json::from_value(doc.clone())?;
    if index.schema_version != 1 {
        return Err(CatalogError::Schema(index.schema_version.to_string()));
    }
    if index.sharding.algo != "sha256_prefix2" || index.sharding.count != 256 {
        return Err(CatalogError::Schema("sharding mismatch".into()));
    }
    let mut seen: HashSet<&str> = HashSet::new();
    for name in &index.shards {
        if !valid_shard_name(name) {
            return Err(CatalogError::Schema("unsafe shard name".into()));
        }
        if !seen.insert(name.as_str()) {
            return Err(CatalogError::Schema("duplicate shard name".into()));
        }
    }
    Ok(index)
}

pub fn parse_shard(doc: &Value) -> Result<CatalogShard, CatalogError> {
    let shard: CatalogShard = serde_json::from_value(doc.clone())?;
    if shard.schema_version != 1 {
        return Err(CatalogError::Schema(shard.schema_version.to_string()));
    }
    Ok(shard)
}

fn read_index(dir: &Path) -> Result<Value, CatalogError> {
    let path = dir.join("index.json");
    if !path.exists() {
        return Err(CatalogError::CacheMiss);
    }
    let bytes = std::fs::read(path)?;
    Ok(serde_json::from_slice(&bytes)?)
}

fn load_from_dir(dir: &Path, keyring: &[KeyEntry]) -> Result<Catalog, CatalogError> {
    let index_value = read_index(dir)?;
    parse_signed(&index_value, keyring)?;
    let index = parse_index(&index_value)?;
    let mut entries: Vec<CatalogEntry> = Vec::new();
    for name in &index.shards {
        let bytes = std::fs::read(dir.join(name))?;
        let value: Value = serde_json::from_slice(&bytes)?;
        parse_signed(&value, keyring)?;
        let shard = parse_shard(&value)?;
        check_shard_generation(&index, &shard)?;
        entries.extend(shard.apps);
    }
    Ok(Catalog { index, entries })
}

pub fn load_cached(dir: &Path, keyring: &[KeyEntry]) -> Result<Catalog, CatalogError> {
    if let Some(generation) = read_pointer(dir) {
        let generation_dir = dir.join(GENERATIONS_DIR).join(generation);
        match load_from_dir(&generation_dir, keyring) {
            Ok(catalog) => return Ok(catalog),
            Err(err) => {
                // A flat cache from an older client version is still usable if
                // the pointer target is damaged.
                if dir.join("index.json").exists() {
                    if let Ok(catalog) = load_from_dir(dir, keyring) {
                        return Ok(catalog);
                    }
                }
                return Err(err);
            }
        }
    }
    load_from_dir(dir, keyring)
}

async fn get_bytes(client: &reqwest::Client, url: &str) -> Result<Vec<u8>, CatalogError> {
    let mut last = String::new();
    for attempt in 0u32..3 {
        match client.get(url).send().await {
            Ok(response) => {
                let status = response.status();
                if status.is_success() {
                    match response.bytes().await {
                        Ok(bytes) => return Ok(bytes.to_vec()),
                        Err(err) => last = err.to_string(),
                    }
                } else if status.is_server_error() || status.as_u16() == 429 {
                    last = format!("status {status}");
                } else {
                    return Err(CatalogError::Network(format!("status {status}")));
                }
            }
            Err(err) => last = err.to_string(),
        }
        if attempt < 2 {
            tokio::time::sleep(Duration::from_millis(300 * 2u64.pow(attempt))).await;
        }
    }
    Err(CatalogError::Network(last))
}

pub async fn fetch_catalog(
    base_url: &str,
    keyring: &[KeyEntry],
    cache_dir: &Path,
    anchor_path: &Path,
    proxy_url: &str,
) -> Result<Catalog, CatalogError> {
    let base = base_url.trim_end_matches('/');
    let catalog_url = format!("{base}/index.json");
    crate::net::validate_catalog_url(&catalog_url).map_err(CatalogError::Url)?;
    let identity = catalog_identity(&catalog_url)?;
    let anchor_store = load_anchor_store(anchor_path)?;
    let anchor_timestamp = anchor_store
        .as_ref()
        .and_then(|store| store.catalogs.get(&identity))
        .cloned();

    let client = crate::net::build_client(proxy_url, Duration::from_secs(15))
        .map_err(CatalogError::Network)?;
    let bytes = get_bytes(&client, &format!("{base}/index.json")).await?;
    let index_value: Value = serde_json::from_slice(&bytes)?;
    parse_signed(&index_value, keyring)?;
    let index = parse_index(&index_value)?;

    if let Some(anchor) = anchor_timestamp.as_deref() {
        if index.generated_at.as_str() < anchor {
            return Err(CatalogError::Rollback(
                anchor.to_string(),
                index.generated_at.clone(),
            ));
        }
    }
    if let Ok(cached) = load_cached(cache_dir, keyring) {
        if cached.index.generated_at > index.generated_at {
            return Err(CatalogError::Rollback(
                cached.index.generated_at,
                index.generated_at.clone(),
            ));
        }
    }

    let mut shard_values: Vec<(String, Vec<u8>)> = Vec::new();
    let mut entries = Vec::new();
    for name in &index.shards {
        let bytes = get_bytes(&client, &format!("{base}/{name}")).await?;
        let value: Value = serde_json::from_slice(&bytes)?;
        parse_signed(&value, keyring)?;
        let shard = parse_shard(&value)?;
        check_shard_generation(&index, &shard)?;
        entries.extend(shard.apps);
        shard_values.push((name.clone(), bytes.to_vec()));
    }

    // Advance the persistent rollback anchor only after the signed index and
    // every signed shard have been accepted.
    record_anchor(anchor_path, &identity, &index.generated_at)?;

    let generations_dir = cache_dir.join(GENERATIONS_DIR);
    std::fs::create_dir_all(&generations_dir)?;
    let generation = generation_name(&bytes);
    let generation_dir = generations_dir.join(&generation);
    std::fs::create_dir_all(&generation_dir)?;
    for (name, data) in &shard_values {
        write_atomic(&generation_dir, name, data)?;
    }
    write_atomic(&generation_dir, "index.json", &bytes)?;
    // The pointer is the last write. A crash before this point leaves the
    // previous generation active, never a mix of old index and new shards.
    write_atomic(cache_dir, CURRENT_POINTER, generation.as_bytes())?;
    prune_generations(&generations_dir, &generation);
    Ok(Catalog { index, entries })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::types::{Sharding, Signature, Stats};

    fn signature() -> Signature {
        Signature {
            alg: "ed25519".into(),
            key_id: "test".into(),
            value: "deadbeef".into(),
        }
    }

    fn index(generated_at: &str) -> CatalogIndex {
        CatalogIndex {
            schema_version: 1,
            generated_at: generated_at.into(),
            sharding: Sharding {
                algo: "sha256_prefix2".into(),
                count: 256,
            },
            stats: Stats {
                apps: 0,
                updatable: 0,
            },
            shards: vec!["shard-aa.json".into()],
            signature: signature(),
        }
    }

    fn shard(generated_at: &str) -> CatalogShard {
        CatalogShard {
            schema_version: 1,
            generated_at: generated_at.into(),
            apps: vec![],
            signature: signature(),
        }
    }

    #[test]
    fn validates_shard_names() {
        assert!(valid_shard_name("shard-0b.json"));
        assert!(valid_shard_name("shard_01.json"));
        assert!(valid_shard_name("Shard.A"));
        assert!(!valid_shard_name(""));
        assert!(!valid_shard_name("."));
        assert!(!valid_shard_name(".."));
        assert!(!valid_shard_name("a..b"));
        assert!(!valid_shard_name("../evil"));
        assert!(!valid_shard_name("/absolute"));
        assert!(!valid_shard_name(r"dir\file"));
        assert!(!valid_shard_name("space name.json"));
        assert!(!valid_shard_name(&"x".repeat(129)));
    }

    #[test]
    fn validates_generation_names() {
        assert!(valid_generation_name("gen-0123456789abcdef"));
        assert!(!valid_generation_name(""));
        assert!(!valid_generation_name("."));
        assert!(!valid_generation_name(".."));
        assert!(!valid_generation_name("../evil"));
        assert!(!valid_generation_name("a/b"));
        assert!(!valid_generation_name(r"a\b"));
    }

    #[test]
    fn prune_keeps_current_and_one_previous_generation() {
        let dir = tempfile::tempdir().unwrap();
        for name in ["gen-a", "gen-b", "gen-c"] {
            std::fs::create_dir(dir.path().join(name)).unwrap();
        }
        prune_generations(dir.path(), "gen-c");
        assert!(dir.path().join("gen-c").exists());
        assert_eq!(std::fs::read_dir(dir.path()).unwrap().flatten().count(), 2);
    }

    #[test]
    fn rejects_shard_generation_mismatch() {
        let index = index("2026-11-18T00:00:00Z");
        let mismatch = shard("2026-11-19T00:00:00Z");
        assert!(matches!(
            check_shard_generation(&index, &mismatch),
            Err(CatalogError::Schema(message)) if message == "shard generation mismatch"
        ));
        let matching = shard("2026-11-18T00:00:00Z");
        assert!(check_shard_generation(&index, &matching).is_ok());
    }

    #[test]
    fn parse_index_rejects_unsafe_and_duplicate_shards() {
        let build = |shards: Value| {
            serde_json::json!({
                "schema_version": 1,
                "generated_at": "2026-11-18T00:00:00Z",
                "sharding": { "algo": "sha256_prefix2", "count": 256 },
                "stats": { "apps": 0, "updatable": 0 },
                "shards": shards,
                "signature": { "alg": "ed25519", "key_id": "test", "value": "deadbeef" }
            })
        };
        assert!(matches!(
            parse_index(&build(serde_json::json!(["../evil.json"]))),
            Err(CatalogError::Schema(message)) if message == "unsafe shard name"
        ));
        assert!(matches!(
            parse_index(&build(serde_json::json!([
                "shard-aa.json",
                "shard-aa.json"
            ]))),
            Err(CatalogError::Schema(_))
        ));
        assert!(parse_index(&build(serde_json::json!(["shard-aa.json"]))).is_ok());
    }

    #[test]
    fn catalog_identity_strips_only_one_index_suffix() {
        assert_eq!(
            catalog_identity("https://example.com/current/index.json").unwrap(),
            "https://example.com/current"
        );
        assert_eq!(
            catalog_identity("https://example.com/index.json").unwrap(),
            "https://example.com"
        );
        assert_eq!(
            catalog_identity("https://example.com/index.json/index.json").unwrap(),
            "https://example.com/index.json"
        );
        assert_ne!(
            catalog_identity("https://example.com/index.json").unwrap(),
            catalog_identity("https://example.com/index.json/index.json").unwrap()
        );
    }

    #[test]
    fn record_anchor_serializes_updates_and_rejects_downgrade() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("catalog_anchor.json");
        let handles: Vec<_> = (0..8)
            .map(|index| {
                let path = path.clone();
                std::thread::spawn(move || {
                    let identity = format!("https://example.com/catalog-{index}");
                    record_anchor(&path, &identity, "2026-12-01T00:00:00Z").unwrap();
                })
            })
            .collect();
        for handle in handles {
            handle.join().unwrap();
        }
        let store = load_anchor_store(&path).unwrap().unwrap();
        assert_eq!(store.catalogs.len(), 8);

        let identity = "https://example.com/catalog-0";
        assert!(matches!(
            record_anchor(&path, identity, "2026-11-01T00:00:00Z"),
            Err(CatalogError::Rollback(_, _))
        ));
        let stored = load_anchor_store(&path).unwrap().unwrap();
        assert_eq!(
            stored.catalogs.get(identity).map(String::as_str),
            Some("2026-12-01T00:00:00Z")
        );
    }
}
