use serde::Serialize;

#[derive(Debug, Serialize)]
pub struct AppError {
    pub code: String,
    pub message: String,
}

impl AppError {
    pub fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code: code.to_string(),
            message: message.into(),
        }
    }
}

#[derive(Debug, thiserror::Error)]
pub enum ScanError {
    #[error("registry read failed: {0}")]
    Registry(String),
    #[error("shortcut scan failed: {0}")]
    Shortcut(String),
}

#[derive(Debug, thiserror::Error)]
pub enum CatalogError {
    #[error("network error: {0}")]
    Network(String),
    #[error("signature verification failed")]
    Signature,
    #[error("unsupported catalog schema: {0}")]
    Schema(String),
    #[error("catalog rolled back: {0} < {1}")]
    Rollback(String, String),
    #[error("cache missing")]
    CacheMiss,
    #[error("json error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
}

#[derive(Debug, thiserror::Error)]
pub enum DownloadError {
    #[error("network error: {0}")]
    Network(String),
    #[error("host not allowed: {0}")]
    Host(String),
    #[error("too many redirects")]
    Redirects,
    #[error("size mismatch: expected {expected}, got {actual}")]
    Size { expected: u64, actual: u64 },
    #[error("sha256 mismatch")]
    Hash,
    #[error("cancelled")]
    Cancelled,
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
}

#[derive(Debug, thiserror::Error)]
pub enum InstallError {
    #[error("launch failed: {0}")]
    Launch(String),
}

#[derive(Debug, thiserror::Error)]
pub enum VerifyError {
    #[error("signature check failed: {0}")]
    Command(String),
}
