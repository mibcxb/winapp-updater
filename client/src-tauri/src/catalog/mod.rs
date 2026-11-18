pub mod verify;

use std::path::Path;

use serde_json::Value;

use crate::error::CatalogError;
use crate::types::{Catalog, CatalogEntry, CatalogIndex, CatalogShard, KeyEntry};
pub use verify::verify_signed;

const BUILTIN_KEYRING: &str = include_str!("../../keys.dev.json");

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
        entries.extend(parse_shard(&value)?.apps);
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
        entries.extend(parse_shard(&value)?.apps);
        shard_values.push((name.clone(), bytes.to_vec()));
    }

    std::fs::create_dir_all(cache_dir)?;
    for (name, data) in &shard_values {
        std::fs::write(cache_dir.join(name), data)?;
    }
    std::fs::write(cache_dir.join("index.json"), &bytes)?;
    Ok(Catalog { index, entries })
}
