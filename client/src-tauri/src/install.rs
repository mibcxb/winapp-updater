use std::path::Path;
use std::process::Command;

use crate::error::InstallError;

fn quote_ps(path: &Path) -> String {
    path.to_string_lossy().replace('\'', "''")
}

pub fn installer_command(path: &Path, kind: &str) -> (String, Vec<String>) {
    let escaped = quote_ps(path);
    if kind == "msi" {
        let script = format!(
            "$ErrorActionPreference = 'Stop'; Start-Process -FilePath msiexec.exe -ArgumentList '/i','\"{escaped}\"' -Verb RunAs -Wait"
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
    } else {
        let script =
            format!("$ErrorActionPreference = 'Stop'; Start-Process -FilePath '{escaped}' -Verb RunAs -Wait");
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
}

pub fn launch_installer(path: &Path, kind: &str) -> Result<(), InstallError> {
    let (program, args) = installer_command(path, kind);
    let status = Command::new(program)
        .args(args)
        .status()
        .map_err(|e| InstallError::Launch(e.to_string()))?;
    if status.success() {
        Ok(())
    } else {
        Err(InstallError::Launch(format!("exit {:?}", status.code())))
    }
}
