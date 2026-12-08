use std::ffi::OsStr;
use std::process::Command;

/// Create a command that runs without flashing a console window.
///
/// The client is built as a Windows GUI subsystem binary, but child console
/// processes (PowerShell/cmd) still allocate a console unless the flag is set.
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub fn hidden_command<S: AsRef<OsStr>>(program: S) -> Command {
    let mut command = Command::new(program);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;

    #[test]
    fn runs_a_hidden_console_process() {
        let output = hidden_command("cmd")
            .args(["/C", "echo ok"])
            .output()
            .expect("spawn hidden cmd");
        assert!(output.status.success());
        assert!(String::from_utf8_lossy(&output.stdout).contains("ok"));
    }
}
