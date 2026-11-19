use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

/// Tracks downloads that are currently running, keyed by catalog app key.
/// Each app can have at most one active download, and every task owns its own
/// cancellation flag.
#[derive(Clone, Default)]
pub struct DownloadRegistry {
    tasks: Arc<Mutex<HashMap<String, Arc<AtomicBool>>>>,
}

pub struct DownloadTask {
    registry: DownloadRegistry,
    key: String,
    cancel: Arc<AtomicBool>,
}

impl DownloadRegistry {
    pub fn new() -> Self {
        Self::default()
    }

    /// Register a new download. Returns `None` when this app already has one
    /// running. Dropping the returned task unregisters it.
    pub fn start(&self, key: &str) -> Option<DownloadTask> {
        let mut tasks = self.tasks.lock().unwrap();
        if tasks.contains_key(key) {
            return None;
        }
        let cancel = Arc::new(AtomicBool::new(false));
        tasks.insert(key.to_string(), Arc::clone(&cancel));
        Some(DownloadTask {
            registry: self.clone(),
            key: key.to_string(),
            cancel,
        })
    }

    pub fn cancel(&self, key: &str) -> bool {
        if let Some(flag) = self.tasks.lock().unwrap().get(key) {
            flag.store(true, Ordering::Relaxed);
            true
        } else {
            false
        }
    }

    pub fn active(&self) -> usize {
        self.tasks.lock().unwrap().len()
    }
}

impl DownloadTask {
    pub fn cancel_flag(&self) -> Arc<AtomicBool> {
        Arc::clone(&self.cancel)
    }
}

impl Drop for DownloadTask {
    fn drop(&mut self) {
        self.registry.tasks.lock().unwrap().remove(&self.key);
    }
}
