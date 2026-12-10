pub mod app_info;
pub mod catalog;
pub mod commands;
pub mod download;
pub mod error;
pub mod icons;
pub mod install;
pub mod matcher;
pub mod net;
pub mod orchestrate;
pub mod process;
pub mod scan;
pub mod state;
pub mod types;
pub mod uninstall;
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
        .manage(commands::AppState::new())
        .invoke_handler(tauri::generate_handler![
            greet,
            app_info,
            commands::get_settings,
            commands::load_language_packs,
            commands::load_app_filter,
            commands::save_settings,
            commands::scan_apps,
            commands::check_updates,
            commands::download_update,
            commands::install_update,
            commands::uninstall_app,
            commands::cancel_download,
            commands::submit_site_request,
            commands::skip_version,
            commands::unskip_version,
            commands::open_url,
            commands::open_log_dir,
            commands::open_download_dir,
            commands::get_catalog_status,
            commands::get_app_icon,
            commands::load_catalog,
            commands::record_search_keyword,
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
