use crate::types::{CatalogEntry, LocalApp};

const REMOVED_TOKENS: &[&str] = &[
    "inc",
    "llc",
    "ltd",
    "corp",
    "corporation",
    "co",
    "gmbh",
    "limited",
    "setup",
    "client",
    "official",
    "正式版",
    "客户端",
    "有限公司",
    "股份有限公司",
];

pub fn normalize(raw: &str) -> String {
    let mut stripped = String::new();
    let mut depth = 0i32;
    for ch in raw.chars() {
        match ch {
            '(' | '（' | '[' | '【' => depth += 1,
            ')' | '）' | ']' | '】' => depth = (depth - 1).max(0),
            _ if depth == 0 => stripped.push(ch),
            _ => {}
        }
    }
    let cleaned: String = stripped
        .to_lowercase()
        .chars()
        .map(|ch| if ch.is_alphanumeric() { ch } else { ' ' })
        .collect();
    let mut kept: Vec<String> = Vec::new();
    for token in cleaned.split_whitespace() {
        if REMOVED_TOKENS.contains(&token) {
            continue;
        }
        if token.chars().any(|c| c.is_ascii_digit()) {
            continue;
        }
        kept.push(token.to_string());
    }
    kept.join("")
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Confidence {
    High,
    Medium,
    Low,
}

#[derive(Debug, Clone)]
pub struct MatchResult<'a> {
    pub entry: &'a CatalogEntry,
    pub confidence: Confidence,
}

fn levenshtein(a: &str, b: &str) -> usize {
    let a: Vec<char> = a.chars().collect();
    let b: Vec<char> = b.chars().collect();
    let mut prev: Vec<usize> = (0..=b.len()).collect();
    let mut cur = vec![0usize; b.len() + 1];
    for i in 1..=a.len() {
        cur[0] = i;
        for j in 1..=b.len() {
            let cost = if a[i - 1] == b[j - 1] { 0 } else { 1 };
            cur[j] = (prev[j] + 1).min(cur[j - 1] + 1).min(prev[j - 1] + cost);
        }
        std::mem::swap(&mut prev, &mut cur);
    }
    prev[b.len()]
}

fn similarity(a: &str, b: &str) -> f64 {
    if a.is_empty() && b.is_empty() {
        return 1.0;
    }
    let distance = levenshtein(a, b) as f64;
    1.0 - distance / a.chars().count().max(b.chars().count()) as f64
}

pub fn match_app<'a>(app: &LocalApp, entries: &'a [CatalogEntry]) -> Option<MatchResult<'a>> {
    let publisher = app.publisher.as_deref().map(normalize).unwrap_or_default();
    let name = normalize(&app.name);
    let product = app
        .product_name
        .as_deref()
        .map(normalize)
        .unwrap_or_default();
    let exe = app
        .exe_path
        .as_ref()
        .and_then(|p| p.file_name())
        .and_then(|n| n.to_str())
        .map(|s| s.to_lowercase());

    let mut best: Option<MatchResult<'a>> = None;
    for entry in entries {
        for entry_pub in &entry.match_info.publisher_names {
            let publisher_match = !publisher.is_empty() && normalize(entry_pub) == publisher;

            let mut confidence: Option<Confidence> = None;
            for entry_product in &entry.match_info.product_names {
                let normalized_product = normalize(entry_product);
                if publisher_match
                    && !normalized_product.is_empty()
                    && ((!name.is_empty() && normalized_product == name)
                        || (!product.is_empty() && normalized_product == product))
                {
                    confidence = Some(Confidence::High);
                }
            }
            if confidence.is_none() && publisher_match {
                for alias in &entry.aliases {
                    let normalized_alias = normalize(alias);
                    if !normalized_alias.is_empty()
                        && !name.is_empty()
                        && (normalized_alias.contains(&name) || name.contains(&normalized_alias))
                    {
                        confidence = Some(Confidence::High);
                    }
                }
            }
            if confidence.is_none() && publisher_match {
                if let Some(exe_name) = &exe {
                    if entry
                        .match_info
                        .exe_names
                        .iter()
                        .any(|e| e.to_lowercase() == *exe_name)
                    {
                        confidence = Some(Confidence::Medium);
                    }
                }
            }
            if confidence.is_none() && publisher_match {
                let candidates = std::iter::once(name.clone())
                    .chain(std::iter::once(product.clone()))
                    .filter(|s| !s.is_empty());
                for candidate in candidates {
                    let hit = entry
                        .match_info
                        .product_names
                        .iter()
                        .map(|p| normalize(p))
                        .chain(entry.aliases.iter().map(|a| normalize(a)))
                        .any(|catalog_name| similarity(&candidate, &catalog_name) >= 0.85);
                    if hit {
                        confidence = Some(Confidence::Low);
                    }
                }
            }
            if let Some(level) = confidence {
                let better = match &best {
                    None => true,
                    Some(current) => match (level, current.confidence) {
                        (Confidence::High, Confidence::High) => false,
                        (Confidence::High, _) => true,
                        (Confidence::Medium, Confidence::Low) => true,
                        _ => false,
                    },
                };
                if better {
                    best = Some(MatchResult {
                        entry,
                        confidence: level,
                    });
                }
            }
        }
    }
    best
}
