use std::path::Path;
use std::process::Command;

use crate::error::InstallError;

fn quote_ps(path: &Path) -> String {
    path.to_string_lossy().replace('\'', "''")
}

fn install_script(launch: &str) -> String {
    format!(
        "$ErrorActionPreference = 'Stop'; try {{ \
         $p = Start-Process {launch} -PassThru; \
         $p.WaitForExit(); \
         if ($null -eq $p.ExitCode) {{ exit 1 }}; \
         exit $p.ExitCode \
         }} catch {{ if ($_.Exception.Message -match 'cancel|取消') {{ exit 1223 }}; throw }}"
    )
}

pub fn installer_command(path: &Path, kind: &str) -> (String, Vec<String>) {
    let escaped = quote_ps(path);
    let launch = if kind == "msi" {
        format!("-FilePath msiexec.exe -ArgumentList '/i','\"{escaped}\"' -Verb RunAs")
    } else {
        format!("-FilePath '{escaped}' -Verb RunAs")
    };
    (
        "powershell".into(),
        vec![
            "-NoProfile".into(),
            "-NonInteractive".into(),
            "-Command".into(),
            install_script(&launch),
        ],
    )
}

pub fn install_error_for_code(code: Option<i32>) -> InstallError {
    match code {
        Some(1223) => InstallError::UacCancelled,
        Some(code) => InstallError::Exit(code),
        None => InstallError::Launch("installer terminated without an exit code".into()),
    }
}

pub fn launch_installer(path: &Path, kind: &str) -> Result<(), InstallError> {
    let (program, args) = installer_command(path, kind);
    let output = Command::new(program)
        .args(args)
        .output()
        .map_err(|e| InstallError::Launch(e.to_string()))?;
    if output.status.success() {
        Ok(())
    } else {
        Err(install_error_for_code(output.status.code()))
    }
}
