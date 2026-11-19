use std::collections::HashSet;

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
    "build",
    "version",
    "正式版",
    "客户端",
    "有限公司",
    "股份有限公司",
];

const ARCH_TOKENS: &[&str] = &[
    "x64", "x86", "arm64", "amd64", "64bit", "32bit", "64位", "32位",
];

const PUBLISHER_SIMILARITY: f64 = 0.9;
const NAME_SIMILARITY: f64 = 0.85;

fn strip_brackets(raw: &str) -> String {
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
    stripped
}

/// True for tokens that are versions or architecture markers, e.g. `1.2.3`,
/// `2024.10`, `v2`, `x64`. Digit-only tokens are still versions here; when a
/// name consists only of such tokens the caller keeps them as a fallback.
fn is_version_token(token: &str) -> bool {
    if token.is_empty() {
        return false;
    }
    let core = token.strip_prefix('v').unwrap_or(token);
    if core.is_empty() {
        return false;
    }
    let mut has_digit = false;
    for ch in core.chars() {
        if ch.is_ascii_digit() {
            has_digit = true;
        } else if !matches!(ch, '.' | '_' | '-') {
            return false;
        }
    }
    has_digit
}

pub fn normalize(raw: &str) -> String {
    let stripped = strip_brackets(raw);
    let cleaned: String = stripped
        .to_lowercase()
        .chars()
        .map(|ch| {
            if ch.is_alphanumeric() || matches!(ch, '.' | '_' | '-') {
                ch
            } else {
                ' '
            }
        })
        .collect();
    let tokens: Vec<&str> = cleaned.split_whitespace().collect();
    let mut kept: Vec<String> = Vec::new();
    for raw_token in &tokens {
        let token = raw_token.trim_matches(|c| matches!(c, '.' | '_' | '-'));
        if token.is_empty() {
            continue;
        }
        if REMOVED_TOKENS.contains(&token)
            || ARCH_TOKENS.contains(&token)
            || is_version_token(token)
        {
            continue;
        }
        let cleaned_token: String = token.chars().filter(|c| c.is_alphanumeric()).collect();
        if !cleaned_token.is_empty() {
            kept.push(cleaned_token);
        }
    }
    // Brands such as "360" or "2345" are pure digits. Keep the raw tokens when
    // filtering would otherwise erase the whole name.
    if kept.is_empty() {
        for token in tokens {
            let cleaned_token: String = token.chars().filter(|c| c.is_alphanumeric()).collect();
            if !cleaned_token.is_empty() {
                kept.push(cleaned_token);
            }
        }
    }
    kept.join("")
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Confidence {
    Low,
    Medium,
    High,
}

#[derive(Debug, Clone)]
pub struct MatchResult<'a> {
    pub entry: &'a CatalogEntry,
    pub confidence: Confidence,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
struct MatchScore {
    confidence: Confidence,
    publisher_exact: bool,
    exe_hit: bool,
    name_exact: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum PublisherMatch {
    Missing,
    Exact,
    Similar,
    Different,
}

struct NormEntry<'a> {
    entry: &'a CatalogEntry,
    publishers: Vec<String>,
    products: Vec<String>,
    aliases: Vec<String>,
    exes: Vec<String>,
}

impl<'a> NormEntry<'a> {
    fn new(entry: &'a CatalogEntry) -> Self {
        Self {
            entry,
            publishers: entry
                .match_info
                .publisher_names
                .iter()
                .map(|name| normalize(name))
                .filter(|name| !name.is_empty())
                .collect(),
            products: entry
                .match_info
                .product_names
                .iter()
                .map(|name| normalize(name))
                .filter(|name| !name.is_empty())
                .collect(),
            aliases: entry
                .aliases
                .iter()
                .map(|name| normalize(name))
                .filter(|name| !name.is_empty())
                .collect(),
            exes: entry
                .match_info
                .exe_names
                .iter()
                .map(|name| name.to_lowercase())
                .collect(),
        }
    }
}

struct LocalQuery {
    publisher: String,
    names: Vec<String>,
    exe: Option<String>,
}

impl LocalQuery {
    fn new(app: &LocalApp) -> Self {
        let mut names = Vec::new();
        let mut seen = HashSet::new();
        for candidate in [Some(app.name.as_str()), app.product_name.as_deref()] {
            let Some(candidate) = candidate else {
                continue;
            };
            let normalized = normalize(candidate);
            if !normalized.is_empty() && seen.insert(normalized.clone()) {
                names.push(normalized);
            }
        }
        Self {
            publisher: app.publisher.as_deref().map(normalize).unwrap_or_default(),
            names,
            exe: app
                .exe_path
                .as_ref()
                .and_then(|path| path.file_name())
                .and_then(|name| name.to_str())
                .map(|name| name.to_lowercase()),
        }
    }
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

fn publisher_match(local: &str, entry_publishers: &[String]) -> PublisherMatch {
    if local.is_empty() {
        return PublisherMatch::Missing;
    }
    if entry_publishers.iter().any(|name| name == local) {
        return PublisherMatch::Exact;
    }
    if entry_publishers
        .iter()
        .any(|name| similarity(name, local) >= PUBLISHER_SIMILARITY)
    {
        return PublisherMatch::Similar;
    }
    PublisherMatch::Different
}

fn evaluate(norm: &NormEntry<'_>, query: &LocalQuery) -> Option<MatchScore> {
    let publisher = publisher_match(&query.publisher, &norm.publishers);
    if publisher == PublisherMatch::Different {
        return None;
    }

    let mut name_exact = false;
    let mut alias_contains = false;
    let mut fuzzy = false;
    for name in &query.names {
        for product in &norm.products {
            if product == name {
                name_exact = true;
            }
            if similarity(name, product) >= NAME_SIMILARITY {
                fuzzy = true;
            }
        }
        for alias in &norm.aliases {
            if alias == name {
                name_exact = true;
            } else if alias.contains(name.as_str()) || name.contains(alias.as_str()) {
                alias_contains = true;
            }
            if similarity(name, alias) >= NAME_SIMILARITY {
                fuzzy = true;
            }
        }
    }

    let exe_hit = query
        .exe
        .as_ref()
        .is_some_and(|exe| norm.exes.iter().any(|name| name == exe));

    let confidence = if publisher == PublisherMatch::Missing {
        if exe_hit && (name_exact || alias_contains) {
            Some(Confidence::Medium)
        } else if exe_hit && fuzzy {
            Some(Confidence::Low)
        } else {
            None
        }
    } else if name_exact || alias_contains {
        Some(Confidence::High)
    } else if exe_hit {
        Some(Confidence::Medium)
    } else if fuzzy {
        Some(Confidence::Low)
    } else {
        None
    };

    confidence.map(|confidence| MatchScore {
        confidence,
        publisher_exact: publisher == PublisherMatch::Exact,
        exe_hit,
        name_exact,
    })
}

pub struct Matcher<'a> {
    entries: Vec<NormEntry<'a>>,
}

impl<'a> Matcher<'a> {
    pub fn new(entries: &'a [CatalogEntry]) -> Self {
        Self {
            entries: entries.iter().map(NormEntry::new).collect(),
        }
    }

    pub fn match_app(&self, app: &LocalApp) -> Option<MatchResult<'a>> {
        let query = LocalQuery::new(app);
        let mut best: Option<(&NormEntry<'a>, MatchScore)> = None;
        let mut ambiguous = false;

        for norm in &self.entries {
            let Some(score) = evaluate(norm, &query) else {
                continue;
            };
            match best {
                None => {
                    best = Some((norm, score));
                    ambiguous = false;
                }
                Some((_, current)) if score > current => {
                    best = Some((norm, score));
                    ambiguous = false;
                }
                Some((_, current)) if score == current => {
                    ambiguous = true;
                }
                _ => {}
            }
        }

        if ambiguous {
            None
        } else {
            best.map(|(norm, score)| MatchResult {
                entry: norm.entry,
                confidence: score.confidence,
            })
        }
    }
}

pub fn match_app<'a>(app: &LocalApp, entries: &'a [CatalogEntry]) -> Option<MatchResult<'a>> {
    Matcher::new(entries).match_app(app)
}
