use std::collections::HashMap;
use std::io::{Cursor, Write};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex as StdMutex, OnceLock};
use std::time::{Duration, UNIX_EPOCH};

use futures_util::StreamExt;
use image::{DynamicImage, ImageFormat, RgbaImage};
use sha2::{Digest, Sha256};

#[cfg(windows)]
use windows_sys::Win32::Graphics::Gdi::{BITMAPINFOHEADER, RGBQUAD};

#[cfg(windows)]
#[repr(C)]
struct BmiBuffer {
    header: BITMAPINFOHEADER,
    colors: [RGBQUAD; 256],
}

#[cfg(windows)]
impl BmiBuffer {
    fn zeroed() -> Self {
        // POD structure; all-zero is the documented initial state.
        unsafe { std::mem::zeroed() }
    }
}

const ICON_SIZE: u32 = 48;
const REMOTE_ICON_SIZE: u32 = 64;
const MAX_ICON_BYTES: u64 = 2 * 1024 * 1024;
const MAX_ICON_DIMENSION: u32 = 4096;
const SITE_CACHE_TTL: Duration = Duration::from_secs(30 * 24 * 3600);

fn site_lock(host: &str) -> Arc<tokio::sync::Mutex<()>> {
    static LOCKS: OnceLock<StdMutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>>> =
        OnceLock::new();
    let locks = LOCKS.get_or_init(|| StdMutex::new(HashMap::new()));
    let mut map = locks.lock().unwrap();
    map.entry(host.to_string())
        .or_insert_with(|| Arc::new(tokio::sync::Mutex::new(())))
        .clone()
}

fn normalize_name(value: &str) -> String {
    value
        .chars()
        .filter(|ch| ch.is_alphanumeric())
        .flat_map(|ch| ch.to_lowercase())
        .collect()
}

pub fn is_auxiliary_exe(file_name: &str) -> bool {
    let stem = Path::new(file_name)
        .file_stem()
        .and_then(|value| value.to_str())
        .unwrap_or(file_name)
        .to_ascii_lowercase();
    const PREFIXES: &[&str] = &[
        "unins",
        "uninstall",
        "setup",
        "install",
        "update",
        "crash",
        "helper",
        "vc_redist",
        "dotnet",
    ];
    PREFIXES.iter().any(|prefix| stem.starts_with(prefix))
}

pub fn choose_exe(path: &Path, name: Option<&str>) -> Option<PathBuf> {
    if path.is_file() {
        return path
            .extension()
            .and_then(|value| value.to_str())
            .is_some_and(|ext| ext.eq_ignore_ascii_case("exe"))
            .then(|| path.to_path_buf());
    }
    if !path.is_dir() {
        return None;
    }

    let target = name.map(normalize_name).unwrap_or_default();
    let mut best: Option<(u32, u64, PathBuf)> = None;
    for entry in std::fs::read_dir(path).ok()?.flatten() {
        let candidate = entry.path();
        if !candidate.is_file() {
            continue;
        }
        let Some(file_name) = candidate.file_name().and_then(|value| value.to_str()) else {
            continue;
        };
        if !file_name.to_ascii_lowercase().ends_with(".exe") || is_auxiliary_exe(file_name) {
            continue;
        }

        let stem = normalize_name(
            candidate
                .file_stem()
                .and_then(|value| value.to_str())
                .unwrap_or(file_name),
        );
        let mut score = 0;
        if !target.is_empty() && !stem.is_empty() {
            if stem == target {
                score = 100;
            } else if stem.starts_with(&target) || target.starts_with(&stem) {
                score = 80;
            } else if stem.contains(&target) || target.contains(&stem) {
                score = 60;
            }
        }
        let size = entry.metadata().map(|meta| meta.len()).unwrap_or(0);
        let better = match &best {
            None => true,
            Some((best_score, best_size, _)) => {
                score > *best_score || (score == *best_score && size > *best_size)
            }
        };
        if better {
            best = Some((score, size, candidate));
        }
    }
    best.map(|(_, _, path)| path)
}

fn encode_png(image: &RgbaImage) -> Option<Vec<u8>> {
    let mut output = Cursor::new(Vec::new());
    DynamicImage::ImageRgba8(image.clone())
        .write_to(&mut output, ImageFormat::Png)
        .ok()?;
    Some(output.into_inner())
}

fn write_atomic(path: &Path, bytes: &[u8]) -> Option<()> {
    let dir = path.parent()?;
    let mut tmp = tempfile::NamedTempFile::new_in(dir).ok()?;
    tmp.write_all(bytes).ok()?;
    tmp.as_file_mut().sync_all().ok()?;
    tmp.persist(path).ok()?;
    Some(())
}

pub fn local_icon(data_dir: &Path, name: Option<&str>, path: &str) -> Option<Vec<u8>> {
    let exe = choose_exe(Path::new(path), name)?;
    let meta = std::fs::metadata(&exe).ok()?;
    let mut hasher = Sha256::new();
    hasher.update(exe.to_string_lossy().to_lowercase().as_bytes());
    hasher.update(meta.len().to_le_bytes());
    if let Ok(modified) = meta.modified() {
        if let Ok(age) = modified.duration_since(UNIX_EPOCH) {
            hasher.update(age.as_nanos().to_le_bytes());
        }
    }
    let key = hex::encode(hasher.finalize());

    let cache_dir = data_dir.join("icons");
    let _ = std::fs::create_dir_all(&cache_dir);
    let cache_path = cache_dir.join(format!("local-{key}.png"));
    if let Ok(bytes) = std::fs::read(&cache_path) {
        if !bytes.is_empty() {
            return Some(bytes);
        }
    }

    let png = extract_exe_png(&exe)?;
    let _ = write_atomic(&cache_path, &png);
    Some(png)
}

pub fn site_icon_urls(site_url: &str) -> Option<[String; 2]> {
    let mut url = url::Url::parse(site_url).ok()?;
    if url.scheme() != "https" || url.host_str().is_none() {
        return None;
    }
    url.set_query(None);
    url.set_fragment(None);

    let mut favicon = url.clone();
    favicon.set_path("/favicon.ico");
    let mut touch = url;
    touch.set_path("/apple-touch-icon.png");
    Some([favicon.to_string(), touch.to_string()])
}

fn normalize_image(image: &DynamicImage, size: u32) -> Option<Vec<u8>> {
    let rgba = image.to_rgba8();
    let (width, height) = rgba.dimensions();
    if width == 0 || height == 0 {
        return None;
    }
    let longest = width.max(height) as f64;
    let scale = size as f64 / longest;
    let resized_width = ((width as f64 * scale).round() as u32).max(1);
    let resized_height = ((height as f64 * scale).round() as u32).max(1);
    let resized = image::imageops::resize(
        &rgba,
        resized_width,
        resized_height,
        image::imageops::FilterType::Lanczos3,
    );
    let mut canvas = RgbaImage::from_pixel(size, size, image::Rgba([0, 0, 0, 0]));
    let offset_x = ((size - resized_width) / 2) as i64;
    let offset_y = ((size - resized_height) / 2) as i64;
    image::imageops::overlay(&mut canvas, &resized, offset_x, offset_y);
    encode_png(&canvas)
}

pub fn normalize_png(bytes: &[u8], size: u32) -> Option<Vec<u8>> {
    let mut reader = image::ImageReader::new(Cursor::new(bytes))
        .with_guessed_format()
        .ok()?;
    let mut limits = image::Limits::default();
    limits.max_image_width = Some(MAX_ICON_DIMENSION);
    limits.max_image_height = Some(MAX_ICON_DIMENSION);
    limits.max_alloc = Some(32 * 1024 * 1024);
    reader.limits(limits);
    let image = reader.decode().ok()?;
    normalize_image(&image, size)
}

pub async fn fetch_site_png(site_url: &str, proxy_url: &str) -> Option<Vec<u8>> {
    let urls = site_icon_urls(site_url)?;
    let client = crate::net::build_client(proxy_url, Duration::from_secs(8)).ok()?;
    'urls: for url in urls {
        let Ok(response) = client.get(url).send().await else {
            continue;
        };
        if !response.status().is_success() {
            continue;
        }
        if response
            .content_length()
            .is_some_and(|length| length > MAX_ICON_BYTES)
        {
            continue;
        }
        let mut stream = response.bytes_stream();
        let mut bytes = Vec::new();
        while let Some(chunk) = stream.next().await {
            let Ok(chunk) = chunk else {
                continue 'urls;
            };
            if bytes.len() + chunk.len() > MAX_ICON_BYTES as usize {
                continue 'urls;
            }
            bytes.extend_from_slice(&chunk);
        }
        if let Some(png) = normalize_png(&bytes, REMOTE_ICON_SIZE) {
            return Some(png);
        }
    }
    None
}

pub async fn load_icon(
    data_dir: &Path,
    name: Option<&str>,
    path: Option<&str>,
    site: Option<&str>,
    proxy_url: &str,
) -> Option<Vec<u8>> {
    if let Some(path) = path {
        if let Some(icon) = local_icon(data_dir, name, path) {
            return Some(icon);
        }
    }

    let site = site?;
    let host = url::Url::parse(site).ok()?.host_str()?.to_ascii_lowercase();
    let mut hasher = Sha256::new();
    hasher.update(host.as_bytes());
    let key = hex::encode(hasher.finalize());

    let cache_dir = data_dir.join("icons");
    let _ = std::fs::create_dir_all(&cache_dir);
    let cache_path = cache_dir.join(format!("site-{key}.png"));

    // Same-host requests share one in-flight fetch. The lock is released
    // before the next waiter checks the now-populated cache.
    let lock = site_lock(&host);
    let _guard = lock.lock().await;
    if let Ok(meta) = std::fs::metadata(&cache_path) {
        if meta
            .modified()
            .ok()
            .and_then(|modified| modified.elapsed().ok())
            .is_some_and(|age| age < SITE_CACHE_TTL)
        {
            if let Ok(bytes) = std::fs::read(&cache_path) {
                if !bytes.is_empty() {
                    return Some(bytes);
                }
            }
        }
    }

    let png = fetch_site_png(site, proxy_url).await?;
    let _ = write_atomic(&cache_path, &png);
    Some(png)
}

#[cfg(windows)]
pub fn extract_exe_png(exe: &Path) -> Option<Vec<u8>> {
    use std::ffi::c_void;
    use std::mem::size_of;
    use std::os::windows::ffi::OsStrExt;
    use std::ptr::null_mut;

    use windows_sys::Win32::Graphics::Gdi::{
        DeleteObject, GetDC, GetDIBits, GetObjectW, ReleaseDC, BITMAP, BITMAPINFO, BI_RGB,
        DIB_RGB_COLORS, HDC, HGDIOBJ,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        DestroyIcon, GetIconInfo, PrivateExtractIconsW, HICON, ICONINFO,
    };

    struct RawIcon {
        hicon: HICON,
        color: HGDIOBJ,
        mask: HGDIOBJ,
    }
    impl Drop for RawIcon {
        fn drop(&mut self) {
            unsafe {
                if !self.color.is_null() {
                    DeleteObject(self.color);
                }
                if !self.mask.is_null() {
                    DeleteObject(self.mask);
                }
                if !self.hicon.is_null() {
                    DestroyIcon(self.hicon);
                }
            }
        }
    }

    fn dib_bits(
        hdc: HDC,
        bitmap: HGDIOBJ,
        width: i32,
        height: i32,
        bit_count: u16,
    ) -> Option<Vec<u8>> {
        unsafe {
            let mut info = BmiBuffer::zeroed();
            info.header.biSize = size_of::<BITMAPINFOHEADER>() as u32;
            info.header.biWidth = width;
            info.header.biHeight = -height;
            info.header.biPlanes = 1;
            info.header.biBitCount = bit_count;
            info.header.biCompression = BI_RGB;

            let stride = if bit_count == 32 {
                width as usize * 4
            } else {
                (width as usize).div_ceil(32) * 4
            };
            let mut buffer = vec![0u8; stride * height as usize];
            let copied = GetDIBits(
                hdc,
                bitmap,
                0,
                height as u32,
                buffer.as_mut_ptr() as *mut c_void,
                &mut info.header as *mut BITMAPINFOHEADER as *mut BITMAPINFO,
                DIB_RGB_COLORS,
            );
            (copied == height).then_some(buffer)
        }
    }

    let wide: Vec<u16> = exe
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();
    let mut hicon: HICON = null_mut();
    let mut icon_id = 0u32;
    let count = unsafe {
        PrivateExtractIconsW(
            wide.as_ptr(),
            0,
            ICON_SIZE as i32,
            ICON_SIZE as i32,
            &mut hicon,
            &mut icon_id,
            1,
            0,
        )
    };
    if count == 0 || hicon.is_null() {
        return None;
    }

    let mut icon_info = ICONINFO::default();
    if unsafe { GetIconInfo(hicon, &mut icon_info) } == 0 {
        unsafe { DestroyIcon(hicon) };
        return None;
    }
    let icon = RawIcon {
        hicon,
        color: icon_info.hbmColor,
        mask: icon_info.hbmMask,
    };
    if icon.color.is_null() {
        return None;
    }

    let mut bitmap = BITMAP::default();
    let got = unsafe {
        GetObjectW(
            icon.color,
            size_of::<BITMAP>() as i32,
            &mut bitmap as *mut BITMAP as *mut c_void,
        )
    };
    if got == 0 || bitmap.bmWidth <= 0 || bitmap.bmHeight <= 0 {
        return None;
    }

    let screen = unsafe { GetDC(null_mut()) };
    if screen.is_null() {
        return None;
    }
    let color = match dib_bits(screen, icon.color, bitmap.bmWidth, bitmap.bmHeight, 32) {
        Some(color) => color,
        None => {
            unsafe { ReleaseDC(null_mut(), screen) };
            return None;
        }
    };
    let width = bitmap.bmWidth as usize;
    let height = bitmap.bmHeight as usize;
    let has_alpha = color.chunks_exact(4).any(|pixel| pixel[3] != 0);
    let mask = if !has_alpha && !icon.mask.is_null() {
        dib_bits(screen, icon.mask, bitmap.bmWidth, bitmap.bmHeight, 1)
    } else {
        None
    };
    unsafe { ReleaseDC(null_mut(), screen) };

    let mask_stride = width.div_ceil(32) * 4;
    let mut rgba = Vec::with_capacity(width * height * 4);
    for y in 0..height {
        for x in 0..width {
            let offset = (y * width + x) * 4;
            let alpha = if has_alpha {
                color[offset + 3]
            } else if let Some(mask) = &mask {
                let byte = mask[y * mask_stride + x / 8];
                if byte & (0x80 >> (x % 8)) != 0 {
                    0
                } else {
                    255
                }
            } else {
                255
            };
            rgba.extend_from_slice(&[
                color[offset + 2],
                color[offset + 1],
                color[offset],
                alpha,
            ]);
        }
    }

    let image = RgbaImage::from_raw(width as u32, height as u32, rgba)?;
    let image = if width as u32 != ICON_SIZE || height as u32 != ICON_SIZE {
        image::imageops::resize(&image, ICON_SIZE, ICON_SIZE, image::imageops::FilterType::Lanczos3)
    } else {
        image
    };
    encode_png(&image)
}

#[cfg(not(windows))]
pub fn extract_exe_png(_exe: &Path) -> Option<Vec<u8>> {
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn identifies_auxiliary_executables() {
        for name in [
            "unins000.exe",
            "uninstall.exe",
            "setup.exe",
            "update.exe",
            "updater.exe",
            "crashpad_handler.exe",
            "vc_redist.x64.exe",
        ] {
            assert!(is_auxiliary_exe(name), "{name}");
        }
        for name in ["chrome.exe", "Code.exe", "7zFM.exe"] {
            assert!(!is_auxiliary_exe(name), "{name}");
        }
    }

    #[test]
    fn chooses_real_app_over_auxiliary_and_prefers_name_match() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join("unins000.exe"), vec![0u8; 8192]).unwrap();
        std::fs::write(dir.path().join("update.exe"), vec![0u8; 4096]).unwrap();
        std::fs::write(dir.path().join("app.exe"), vec![0u8; 100]).unwrap();
        std::fs::write(dir.path().join("helper.exe"), vec![0u8; 8192]).unwrap();
        let chosen = choose_exe(dir.path(), Some("app")).unwrap();
        assert_eq!(chosen.file_name().unwrap(), "app.exe");
    }

    #[test]
    fn chooses_largest_non_auxiliary_executable_without_name_match() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join("unins000.exe"), vec![0u8; 9000]).unwrap();
        std::fs::write(dir.path().join("small.exe"), vec![0u8; 100]).unwrap();
        std::fs::write(dir.path().join("large.exe"), vec![0u8; 5000]).unwrap();
        let chosen = choose_exe(dir.path(), Some("unrelated")).unwrap();
        assert_eq!(chosen.file_name().unwrap(), "large.exe");
    }

    #[cfg(windows)]
    #[test]
    fn extracts_icon_from_windows_explorer() {
        let windir = std::env::var("WINDIR").unwrap_or_else(|_| r"C:\Windows".into());
        let exe = Path::new(&windir).join("explorer.exe");
        let png = extract_exe_png(&exe).expect("explorer icon");
        assert_eq!(&png[..8], &[0x89, b'P', b'N', b'G', 0x0d, 0x0a, 0x1a, 0x0a]);
    }

    #[test]
    fn missing_executable_returns_none() {
        assert!(extract_exe_png(Path::new("Z:\\definitely-missing.exe")).is_none());
    }

    #[test]
    fn builds_root_favicon_urls_for_https_sites() {
        let urls = site_icon_urls("https://www.example.com/download/page?x=1").unwrap();
        assert_eq!(urls[0], "https://www.example.com/favicon.ico");
        assert_eq!(urls[1], "https://www.example.com/apple-touch-icon.png");
    }

    #[test]
    fn rejects_non_https_sites() {
        assert!(site_icon_urls("http://example.com").is_none());
        assert!(site_icon_urls("javascript:alert(1)").is_none());
        assert!(site_icon_urls("not a url").is_none());
    }

    #[tokio::test]
    #[ignore = "network integration check"]
    async fn fetches_real_favicon() {
        let png = fetch_site_png("https://www.7-zip.org/", "")
            .await
            .expect("7-zip favicon");
        assert_eq!(&png[..8], &[0x89, b'P', b'N', b'G', 0x0d, 0x0a, 0x1a, 0x0a]);
    }

    #[test]
    fn rejects_html_and_oversized_images() {
        assert!(normalize_png(b"<html>not an image</html>", 64).is_none());
        let source = RgbaImage::from_pixel(5000, 1, image::Rgba([255, 0, 0, 255]));
        let mut input = Vec::new();
        DynamicImage::ImageRgba8(source)
            .write_to(
                &mut std::io::Cursor::new(&mut input),
                image::ImageFormat::Png,
            )
            .unwrap();
        assert!(normalize_png(&input, 64).is_none());
    }

    #[test]
    fn site_locks_are_shared_per_host() {
        assert!(std::sync::Arc::ptr_eq(&site_lock("a"), &site_lock("a")));
        assert!(!std::sync::Arc::ptr_eq(&site_lock("a"), &site_lock("b")));
    }

    #[cfg(windows)]
    #[test]
    fn bmi_buffer_has_room_for_color_table() {
        assert!(
            std::mem::size_of::<BmiBuffer>()
                >= std::mem::size_of::<BITMAPINFOHEADER>()
                    + 2 * std::mem::size_of::<RGBQUAD>()
        );
    }

    #[test]
    fn normalizes_small_png_to_square_png() {
        let source = RgbaImage::from_pixel(2, 1, image::Rgba([255, 0, 0, 255]));
        let mut input = Vec::new();
        DynamicImage::ImageRgba8(source)
            .write_to(
                &mut std::io::Cursor::new(&mut input),
                image::ImageFormat::Png,
            )
            .unwrap();
        let out = normalize_png(&input, 64).unwrap();
        let decoded = image::load_from_memory(&out).unwrap();
        assert_eq!((decoded.width(), decoded.height()), (64, 64));
    }
}
