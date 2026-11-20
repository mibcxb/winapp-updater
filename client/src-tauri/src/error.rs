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
    #[error("下载地址被阻止（域名未授权或跳转越界）：{0}")]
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

fn is_disk_full(err: &std::io::Error) -> bool {
    // ENOSPC on Unix, ERROR_DISK_FULL on Windows.
    matches!(err.raw_os_error(), Some(28) | Some(112))
}

impl DownloadError {
    pub fn code(&self) -> &'static str {
        match self {
            DownloadError::Network(_) => "E_DOWNLOAD_NETWORK",
            DownloadError::Host(_) | DownloadError::Redirects => "E_DOWNLOAD_HOST",
            DownloadError::Size { .. } => "E_DOWNLOAD_SIZE",
            DownloadError::Hash => "E_DOWNLOAD_HASH",
            DownloadError::Cancelled => "E_DOWNLOAD_CANCELLED",
            DownloadError::Io(err) if is_disk_full(err) => "E_DISK_FULL",
            DownloadError::Io(_) => "E_DOWNLOAD_IO",
        }
    }
}

#[derive(Debug, thiserror::Error)]
pub enum InstallError {
    #[error("launch failed: {0}")]
    Launch(String),
    #[error("user cancelled elevation")]
    UacCancelled,
    #[error("installer exited with code {0}")]
    Exit(i32),
}

impl InstallError {
    pub fn code(&self) -> &'static str {
        match self {
            InstallError::Launch(_) => "E_INSTALL_LAUNCH",
            InstallError::UacCancelled => "E_INSTALL_UAC_CANCELLED",
            InstallError::Exit(_) => "E_INSTALL_EXIT",
        }
    }
}

#[derive(Debug, thiserror::Error)]
pub enum VerifyError {
    #[error("signature check failed: {0}")]
    Command(String),
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn download_errors_map_to_specific_codes() {
        assert_eq!(
            DownloadError::Network("x".into()).code(),
            "E_DOWNLOAD_NETWORK"
        );
        assert_eq!(DownloadError::Host("x".into()).code(), "E_DOWNLOAD_HOST");
        assert_eq!(DownloadError::Redirects.code(), "E_DOWNLOAD_HOST");
        assert_eq!(
            DownloadError::Size {
                expected: 1,
                actual: 2
            }
            .code(),
            "E_DOWNLOAD_SIZE"
        );
        assert_eq!(DownloadError::Hash.code(), "E_DOWNLOAD_HASH");
        assert_eq!(DownloadError::Cancelled.code(), "E_DOWNLOAD_CANCELLED");
        assert_eq!(
            DownloadError::Io(std::io::Error::from_raw_os_error(112)).code(),
            "E_DISK_FULL"
        );
        assert_eq!(
            DownloadError::Io(std::io::Error::other("x")).code(),
            "E_DOWNLOAD_IO"
        );
    }

    #[test]
    fn install_errors_map_to_specific_codes() {
        assert_eq!(InstallError::Launch("x".into()).code(), "E_INSTALL_LAUNCH");
        assert_eq!(InstallError::UacCancelled.code(), "E_INSTALL_UAC_CANCELLED");
        assert_eq!(InstallError::Exit(5).code(), "E_INSTALL_EXIT");
    }
}
