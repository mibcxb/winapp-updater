use std::collections::HashSet;
use std::path::{Path, PathBuf};

use serde::Deserialize;

use crate::error::ScanError;
use crate::types::{LocalApp, Source};

#[derive(Debug, Clone, Deserialize)]
pub struct ShortcutInfo {
    pub name: String,
    pub target: String,
    #[serde(default)]
    pub company: Option<String>,
    #[serde(default)]
    pub product: Option<String>,
    #[serde(default)]
    pub file_version: Option<String>,
    #[serde(default)]
    pub product_version: Option<String>,
}

pub fn parse_shortcuts_json(raw: &str) -> Vec<ShortcutInfo> {
    let trimmed = raw.trim().trim_start_matches('\u{feff}');
    if trimmed.is_empty() {
        return Vec::new();
    }
    if let Ok(items) = serde_json::from_str::<Vec<ShortcutInfo>>(trimmed) {
        return items;
    }
    serde_json::from_str::<ShortcutInfo>(trimmed)
        .map(|one| vec![one])
        .unwrap_or_default()
}

pub fn build_portable_apps(
    infos: Vec<ShortcutInfo>,
    seen_exes: &HashSet<String>,
    seen_locations: &HashSet<String>,
) -> (Vec<LocalApp>, usize) {
    let mut apps = Vec::new();
    let mut skipped = 0;
    let mut seen_portable: HashSet<String> = HashSet::new();
    for info in infos {
        let company = info.company.clone().unwrap_or_default();
        let version = info
            .file_version
            .clone()
            .filter(|v| !v.trim().is_empty())
            .or_else(|| {
                info.product_version
                    .clone()
                    .filter(|v| !v.trim().is_empty())
            });
        if company.is_empty() || company.to_lowercase().contains("microsoft") || version.is_none() {
            skipped += 1;
            continue;
        }
        let target_key = crate::scan::path_key(Path::new(&info.target));
        let target_path = Path::new(&target_key);
        let inside_install = seen_locations
            .iter()
            .any(|root| !root.is_empty() && target_path.starts_with(Path::new(root)));
        if seen_exes.contains(&target_key)
            || inside_install
            || !seen_portable.insert(target_key.clone())
        {
            skipped += 1;
            continue;
        }
        let resolved_name = info
            .product
            .clone()
            .filter(|p| !p.trim().is_empty())
            .unwrap_or_else(|| info.name.clone());
        let install_path = Path::new(&info.target).parent().map(Path::to_path_buf);
        apps.push(LocalApp {
            name: resolved_name,
            version,
            publisher: Some(company),
            product_name: info.product,
            exe_path: Some(PathBuf::from(&info.target)),
            install_path,
            uninstall_string: None,
            local_id: target_key.clone(),
            source: Source::Shortcut,
        });
    }
    (apps, skipped)
}

const SCRIPT: &str = r#"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
$ErrorActionPreference = 'SilentlyContinue'
$shell = New-Object -ComObject WScript.Shell
$dirs = @("$env:USERPROFILE\Desktop", "$env:PUBLIC\Desktop")
$items = foreach ($dir in $dirs) {
  if (Test-Path -LiteralPath $dir) {
    Get-ChildItem -LiteralPath $dir -Filter *.lnk | ForEach-Object {
      $target = $shell.CreateShortcut($_.FullName).TargetPath
      if ($target -and (Test-Path -LiteralPath $target)) {
        $vi = (Get-Item -LiteralPath $target).VersionInfo
        [pscustomobject]@{
          name = $_.BaseName
          target = $target
          company = $vi.CompanyName
          product = $vi.ProductName
          file_version = $vi.FileVersion
          product_version = $vi.ProductVersion
        }
      }
    }
  }
}
$items | ConvertTo-Json -Compress
"#;

#[cfg(windows)]
pub fn scan_desktop_shortcuts() -> Result<Vec<ShortcutInfo>, ScanError> {
    use std::process::Command;

    let output = Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-Command", SCRIPT])
        .output()
        .map_err(|e| ScanError::Shortcut(e.to_string()))?;
    let text = String::from_utf8_lossy(&output.stdout);
    Ok(parse_shortcuts_json(&text))
}

#[cfg(not(windows))]
pub fn scan_desktop_shortcuts() -> Result<Vec<ShortcutInfo>, ScanError> {
    Err(ScanError::Shortcut("windows only".into()))
}
