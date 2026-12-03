use std::path::{Path, PathBuf};
use std::process::Command;

use crate::error::UninstallError;
use crate::scan::path_key;

pub struct UninstallCommand {
    pub program: String,
    pub args: Option<String>,
}

pub fn parse_uninstall_command(raw: &str) -> Option<UninstallCommand> {
    let raw = raw.trim();
    if raw.is_empty() {
        return None;
    }
    if let Some(rest) = raw.strip_prefix('"') {
        let end = rest.find('"')?;
        let program = rest[..end].trim();
        if program.is_empty() {
            return None;
        }
        let args = rest[end + 1..].trim();
        return Some(UninstallCommand {
            program: program.to_string(),
            args: (!args.is_empty()).then(|| args.to_string()),
        });
    }
    let lower = raw.to_ascii_lowercase();
    let mut search = 0;
    while let Some(pos) = lower[search..].find(".exe") {
        let end = search + pos + 4;
        if end == raw.len() || raw.as_bytes()[end].is_ascii_whitespace() {
            let program = raw[..end].trim().trim_matches('"');
            if program.is_empty() {
                return None;
            }
            let args = raw[end..].trim();
            return Some(UninstallCommand {
                program: program.to_string(),
                args: (!args.is_empty()).then(|| args.to_string()),
            });
        }
        search = end;
    }
    let mut parts = raw.splitn(2, char::is_whitespace);
    let program = parts.next()?.trim();
    let args = parts.next().unwrap_or("").trim();
    if program.is_empty() {
        return None;
    }
    Some(UninstallCommand {
        program: program.to_string(),
        args: (!args.is_empty()).then(|| args.to_string()),
    })
}

fn ps_literal(value: &str) -> String {
    value.replace('\'', "''")
}

pub fn uninstaller_command(program: &str, args: Option<&str>) -> (String, Vec<String>) {
    let program = ps_literal(program);
    let launch = match args.filter(|value| !value.trim().is_empty()) {
        Some(args) => format!(
            "-FilePath ([Environment]::ExpandEnvironmentVariables('{program}')) \
             -ArgumentList ([Environment]::ExpandEnvironmentVariables('{}')) -Verb RunAs -Wait",
            ps_literal(args)
        ),
        None => format!(
            "-FilePath ([Environment]::ExpandEnvironmentVariables('{program}')) -Verb RunAs -Wait"
        ),
    };
    let script = format!(
        "$ErrorActionPreference = 'Stop'; try {{ Start-Process {launch} }} \
         catch {{ if ($_.Exception.Message -match 'cancel|取消') {{ exit 1223 }}; throw }}"
    );
    (
        "powershell".into(),
        vec![
            "-NoProfile".into(),
            "-NonInteractive".into(),
            "-Command".into(),
            script,
        ],
    )
}

pub fn launch_uninstaller(program: &str, args: Option<&str>) -> Result<(), UninstallError> {
    let (program, args) = uninstaller_command(program, args);
    let output = Command::new(program)
        .args(args)
        .output()
        .map_err(|err| UninstallError::Launch(err.to_string()))?;
    if output.status.success() {
        return Ok(());
    }
    match output.status.code() {
        Some(1223) => Err(UninstallError::UacCancelled),
        Some(code) => Err(UninstallError::Exit(code)),
        None => Err(UninstallError::Launch("卸载程序未返回退出码".into())),
    }
}

const PORTABLE_SCRIPT: &str = r#"$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName Microsoft.VisualBasic
$dir = '__DIR__'
$prefix = $dir.TrimEnd('\') + '\'
$shell = New-Object -ComObject WScript.Shell
foreach ($desktop in @("$env:USERPROFILE\Desktop", "$env:PUBLIC\Desktop")) {
  if (Test-Path -LiteralPath $desktop) {
    Get-ChildItem -LiteralPath $desktop -Filter *.lnk -ErrorAction SilentlyContinue | ForEach-Object {
      $target = $shell.CreateShortcut($_.FullName).TargetPath
      if ($target -and $target.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($_.FullName, [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs, [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin)
      }
    }
  }
}
[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($dir, [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs, [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin)
"#;

pub fn portable_uninstall_script(dir: &Path) -> String {
    PORTABLE_SCRIPT.replace("__DIR__", &ps_literal(&dir.to_string_lossy()))
}

pub fn run_portable_uninstall(dir: &Path) -> Result<(), UninstallError> {
    let script = portable_uninstall_script(dir);
    let output = Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-Command", script.as_str()])
        .output()
        .map_err(|err| UninstallError::Launch(err.to_string()))?;
    if output.status.success() {
        return Ok(());
    }
    let stderr = String::from_utf8_lossy(&output.stderr);
    let message = if stderr.trim().is_empty() {
        format!("PowerShell 退出码 {}", output.status.code().unwrap_or(-1))
    } else {
        stderr.trim().to_string()
    };
    Err(UninstallError::Io(message))
}

fn under(path: &Path, root: &Path) -> bool {
    let path = PathBuf::from(path_key(path));
    let root = PathBuf::from(path_key(root));
    !root.as_os_str().is_empty() && path.starts_with(&root)
}

fn same(path: &Path, root: &Path) -> bool {
    path_key(path) == path_key(root)
}

pub fn is_safe_portable_path(
    dir: &Path,
    registry_installs: &[PathBuf],
    data_dir: &Path,
) -> Result<(), String> {
    if !dir.is_absolute() {
        return Err("安装目录不是绝对路径".into());
    }
    if dir.components().count() < 4 {
        return Err("安装目录层级过浅，已阻止".into());
    }
    for key in [
        "SystemRoot",
        "ProgramFiles",
        "ProgramFiles(x86)",
        "ProgramData",
    ] {
        if let Ok(value) = std::env::var(key) {
            if !value.trim().is_empty() && under(dir, Path::new(&value)) {
                return Err(format!("安装目录位于系统目录：{key}"));
            }
        }
    }
    for key in ["USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "PUBLIC"] {
        if let Ok(value) = std::env::var(key) {
            if !value.trim().is_empty() && same(dir, Path::new(&value)) {
                return Err(format!("安装目录是系统用户目录：{key}"));
            }
        }
    }
    for key in ["USERPROFILE", "PUBLIC"] {
        if let Ok(value) = std::env::var(key) {
            let desktop = Path::new(&value).join("Desktop");
            if same(dir, &desktop) {
                return Err("安装目录是桌面目录".into());
            }
        }
    }
    if under(dir, data_dir) {
        return Err("安装目录属于本应用数据目录".into());
    }
    for install in registry_installs {
        if under(dir, install) || under(install, dir) {
            return Err("安装目录与已安装应用重叠".into());
        }
    }
    Ok(())
}
