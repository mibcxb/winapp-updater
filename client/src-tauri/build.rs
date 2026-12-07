use std::path::Path;

const TEST_PUBLIC_KEY: &str = "6kpsY+KcUgq+9VB7Ey7F+ZVHdq6+vnuSQh7qaRRG0iw=";

fn main() {
    println!("cargo:rerun-if-env-changed=WINAPP_CATALOG_URL");
    for icon in [
        "icons/icon.ico",
        "icons/icon.png",
        "icons/32x32.png",
        "icons/128x128.png",
        "icons/128x128@2x.png",
    ] {
        println!("cargo:rerun-if-changed={icon}");
    }
    if std::env::var("PROFILE").as_deref() == Ok("release") {
        let path = Path::new("keys.prod.json");
        println!("cargo:rerun-if-changed={}", path.display());
        let raw = std::fs::read_to_string(path).unwrap_or_else(|err| {
            panic!(
                "release build requires {} with a production catalog keyring: {err}",
                path.display()
            )
        });
        let keys: serde_json::Value = serde_json::from_str(&raw)
            .unwrap_or_else(|err| panic!("invalid {}: {err}", path.display()));
        let entries = keys
            .as_array()
            .unwrap_or_else(|| panic!("{} must contain a JSON array", path.display()));
        if entries.is_empty() {
            panic!(
                "{} must contain at least one production key",
                path.display()
            );
        }
        for entry in entries {
            let key_id = entry
                .get("key_id")
                .and_then(|value| value.as_str())
                .unwrap_or("");
            let public_key = entry
                .get("public_key_b64")
                .and_then(|value| value.as_str())
                .unwrap_or("");
            if key_id.is_empty() || public_key.is_empty() {
                panic!("{} contains an incomplete key entry", path.display());
            }
            if key_id.starts_with("test-") || public_key == TEST_PUBLIC_KEY {
                panic!("release build must not use the development catalog key");
            }
        }

        let catalog_url = std::env::var("WINAPP_CATALOG_URL").unwrap_or_default();
        if !catalog_url.starts_with("https://") {
            panic!("release build requires WINAPP_CATALOG_URL to be an https catalog address");
        }
    }

    tauri_build::build()
}
