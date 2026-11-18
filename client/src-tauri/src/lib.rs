pub mod app_info;
pub mod catalog;
pub mod download;
pub mod error;
pub mod install;
pub mod matcher;
pub mod orchestrate;
pub mod scan;
pub mod state;
pub mod types;
pub mod verify;
pub mod version;

// Learn more about Tauri commands at https://tauri.app/develop/calling-rust/
#[tauri::command]
fn greet(name: &str) -> String {
    format!("Hello, {}! You've been greeted from Rust!", name)
}

#[tauri::command]
fn app_info() -> app_info::AppInfo {
    app_info::app_info()
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![greet, app_info])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
