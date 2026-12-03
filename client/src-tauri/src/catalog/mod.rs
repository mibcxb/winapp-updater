pub mod verify;

use std::collections::HashSet;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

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
    proxy_url: &str,
) -> Result<Catalog, CatalogError> {
    let client = crate::net::build_client(proxy_url, Duration::from_secs(15))
        .map_err(CatalogError::Network)?;
    let base = base_url.trim_end_matches('/');
    let bytes = get_bytes(&client, &format!("{base}/index.json")).await?;
    let index_value: Value = serde_json::from_slice(&bytes)?;
    parse_signed(&index_value, keyring)?;
    let index = parse_index(&index_value)?;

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
}
