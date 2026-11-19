pub mod verify;

use std::collections::HashSet;
use std::io::Write;
use std::path::Path;

use serde_json::Value;

use crate::error::CatalogError;
use crate::types::{Catalog, CatalogEntry, CatalogIndex, CatalogShard, KeyEntry};
pub use verify::verify_signed;

const BUILTIN_KEYRING: &str = include_str!("../../keys.dev.json");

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

pub fn load_cached(dir: &Path, keyring: &[KeyEntry]) -> Result<Catalog, CatalogError> {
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

pub async fn fetch_catalog(
    base_url: &str,
    keyring: &[KeyEntry],
    cache_dir: &Path,
) -> Result<Catalog, CatalogError> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(15))
        .build()
        .map_err(|e| CatalogError::Network(e.to_string()))?;
    let base = base_url.trim_end_matches('/');
    let bytes = client
        .get(format!("{base}/index.json"))
        .send()
        .await
        .map_err(|e| CatalogError::Network(e.to_string()))?
        .error_for_status()
        .map_err(|e| CatalogError::Network(e.to_string()))?
        .bytes()
        .await
        .map_err(|e| CatalogError::Network(e.to_string()))?;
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
        let bytes = client
            .get(format!("{base}/{name}"))
            .send()
            .await
            .map_err(|e| CatalogError::Network(e.to_string()))?
            .error_for_status()
            .map_err(|e| CatalogError::Network(e.to_string()))?
            .bytes()
            .await
            .map_err(|e| CatalogError::Network(e.to_string()))?;
        let value: Value = serde_json::from_slice(&bytes)?;
        parse_signed(&value, keyring)?;
        let shard = parse_shard(&value)?;
        check_shard_generation(&index, &shard)?;
        entries.extend(shard.apps);
        shard_values.push((name.clone(), bytes.to_vec()));
    }

    std::fs::create_dir_all(cache_dir)?;
    for (name, data) in &shard_values {
        write_atomic(cache_dir, name, data)?;
    }
    write_atomic(cache_dir, "index.json", &bytes)?;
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
