use std::sync::atomic::Ordering;

use client_lib::download::prune_other_versions;
use client_lib::download::registry::DownloadRegistry;

#[test]
fn rejects_duplicate_downloads_until_finished() {
    let registry = DownloadRegistry::new();
    let task = registry.start("demo/app").expect("first start");
    assert!(registry.start("demo/app").is_none());
    let _other = registry.start("other/app").expect("second app");
    assert_eq!(registry.active(), 2);

    drop(task);
    assert_eq!(registry.active(), 1);
    assert!(registry.start("demo/app").is_some());
}

#[test]
fn cancel_marks_the_running_task() {
    let registry = DownloadRegistry::new();
    let task = registry.start("demo/app").unwrap();
    let flag = task.cancel_flag();
    assert!(!flag.load(Ordering::Relaxed));
    assert!(registry.cancel("demo/app"));
    assert!(flag.load(Ordering::Relaxed));
    assert!(!registry.cancel("missing/app"));
}

#[test]
fn prune_keeps_only_the_current_version_directory() {
    let dir = tempfile::tempdir().unwrap();
    let old = dir.path().join("1.0");
    let current = dir.path().join("2.0");
    std::fs::create_dir_all(&old).unwrap();
    std::fs::create_dir_all(&current).unwrap();
    std::fs::write(old.join("setup.exe"), b"old").unwrap();

    prune_other_versions(dir.path(), &current).unwrap();

    assert!(!old.exists());
    assert!(current.exists());
}
