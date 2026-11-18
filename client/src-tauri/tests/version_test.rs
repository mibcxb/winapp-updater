use std::cmp::Ordering;

use client_lib::version::{compare_str, parse};

#[test]
fn compares_numeric_segments() {
    assert_eq!(compare_str("1.2.3", "1.2.10"), Some(Ordering::Less));
    assert_eq!(compare_str("v2.1", "2.1.0"), Some(Ordering::Equal));
    assert_eq!(compare_str("2024.10", "2024.9"), Some(Ordering::Greater));
    assert_eq!(
        compare_str("11.0.1 build 123", "11.0.1"),
        Some(Ordering::Equal)
    );
}

#[test]
fn prerelease_is_lower_than_release() {
    assert_eq!(compare_str("1.0 beta", "1.0"), Some(Ordering::Less));
    assert_eq!(compare_str("2.0-rc1", "2.0"), Some(Ordering::Less));
    assert_eq!(compare_str("2.0", "2.0"), Some(Ordering::Equal));
}

#[test]
fn unparseable_returns_none() {
    assert!(parse("unknown").is_none());
    assert_eq!(compare_str("unknown", "1.0"), None);
}
