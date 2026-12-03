use std::path::Path;

pub mod filter;
pub mod registry;
pub mod shortcuts;

/// Case-insensitive path identity used for install-location and exe dedup.
pub fn path_key(path: &Path) -> String {
    path.to_string_lossy()
        .trim_end_matches(|c| c == '\\' || c == '/')
        .to_lowercase()
}
