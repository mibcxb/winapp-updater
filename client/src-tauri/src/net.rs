use std::time::Duration;

use reqwest::{Client, ClientBuilder};
use url::Url;

pub fn validate_proxy_url(value: &str) -> Result<(), String> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return Err("代理地址不能为空".into());
    }
    let url = Url::parse(trimmed).map_err(|_| "代理地址不是合法 URL".to_string())?;
    if !matches!(url.scheme(), "http" | "https") {
        return Err("代理只支持 http/https".into());
    }
    if url.host_str().is_none() {
        return Err("代理地址缺少主机".into());
    }
    if !matches!(url.path(), "" | "/") {
        return Err("代理地址不能包含路径".into());
    }
    if url.query().is_some() || url.fragment().is_some() {
        return Err("代理地址不能包含查询或片段".into());
    }
    Ok(())
}

pub fn validate_api_url(value: &str) -> Result<(), String> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return Ok(());
    }
    let url = Url::parse(trimmed).map_err(|_| "API 地址不是合法 URL".to_string())?;
    if !matches!(url.scheme(), "http" | "https") {
        return Err("API 地址只支持 http/https".into());
    }
    let Some(host) = url.host_str() else {
        return Err("API 地址缺少主机".into());
    };
    if url.query().is_some() || url.fragment().is_some() {
        return Err("API 地址不能包含查询或片段".into());
    }
    if url.scheme() == "http" {
        let loopback = matches!(host, "localhost" | "127.0.0.1" | "::1");
        if !loopback {
            return Err("非本机 API 地址必须使用 HTTPS".into());
        }
    }
    Ok(())
}

pub fn client_builder(proxy_url: &str) -> Result<ClientBuilder, String> {
    let mut builder = Client::builder();
    let trimmed = proxy_url.trim();
    if !trimmed.is_empty() {
        validate_proxy_url(trimmed)?;
        let proxy = reqwest::Proxy::all(trimmed).map_err(|e| e.to_string())?;
        builder = builder.proxy(proxy);
    }
    Ok(builder)
}

pub fn build_client(proxy_url: &str, timeout: Duration) -> Result<Client, String> {
    client_builder(proxy_url)?
        .timeout(timeout)
        .build()
        .map_err(|e| e.to_string())
}
