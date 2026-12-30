use std::time::Duration;

use client_lib::net::{build_client, validate_api_url, validate_catalog_url, validate_proxy_url};

#[test]
fn validates_proxy_urls() {
    assert!(validate_proxy_url("http://proxy.lan:8080").is_ok());
    assert!(validate_proxy_url("https://proxy.lan:8443").is_ok());
    assert!(validate_proxy_url("http://user:pass@proxy.lan:8080").is_ok());
    assert!(validate_proxy_url("socks5://proxy.lan:1080").is_err());
    assert!(validate_proxy_url("http://proxy.lan:8080/path").is_err());
    assert!(validate_proxy_url("http://proxy.lan:8080?x=1").is_err());
    assert!(validate_proxy_url("not a url").is_err());
    assert!(validate_proxy_url("").is_err());
}

#[test]
fn validates_api_urls() {
    assert!(validate_api_url("").is_ok());
    assert!(validate_api_url("http://localhost:8000").is_ok());
    assert!(validate_api_url("http://127.0.0.1:8000").is_ok());
    assert!(validate_api_url("https://api.example.com").is_ok());
    assert!(validate_api_url("http://api.example.com").is_err());
    assert!(validate_api_url("ftp://api.example.com").is_err());
    assert!(validate_api_url("not a url").is_err());
}

#[test]
fn validates_catalog_urls() {
    assert!(validate_catalog_url("https://apps.mibcxb.org/current/index.json").is_ok());
    assert!(validate_catalog_url("https://cdn.example.com/catalog/index.json").is_ok());
    assert!(validate_catalog_url("http://localhost:8080/current/index.json").is_ok());
    assert!(validate_catalog_url("http://127.0.0.1:18081/index.json").is_ok());
    assert!(validate_catalog_url("http://[::1]:18081/index.json").is_ok());

    assert!(validate_catalog_url("").is_err());
    assert!(validate_catalog_url("   ").is_err());
    assert!(validate_catalog_url("http://apps.mibcxb.org/current/index.json").is_err());
    assert!(validate_catalog_url("http://127.0.0.1.evil.example/index.json").is_err());
    assert!(validate_catalog_url("http://localhost.evil.example/index.json").is_err());
    assert!(validate_catalog_url("ftp://apps.mibcxb.org/current/index.json").is_err());
    assert!(validate_catalog_url("not a url").is_err());
    assert!(validate_catalog_url("https://apps.mibcxb.org/current").is_err());
    assert!(validate_catalog_url("https://apps.mibcxb.org/").is_err());
    assert!(validate_catalog_url("https://user:pass@apps.mibcxb.org/current/index.json").is_err());
    assert!(validate_catalog_url("https://apps.mibcxb.org/current/index.json?x=1").is_err());
    assert!(validate_catalog_url("https://apps.mibcxb.org/current/index.json#frag").is_err());
    assert!(validate_catalog_url("https://apps.mibcxb.org/current/index.json extra").is_err());
}

#[test]
fn builds_a_client_with_or_without_proxy() {
    assert!(build_client("", Duration::from_secs(5)).is_ok());
    assert!(build_client("http://proxy.lan:8080", Duration::from_secs(5)).is_ok());
    assert!(build_client("socks5://proxy.lan:1080", Duration::from_secs(5)).is_err());
}
