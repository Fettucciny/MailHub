//! MailHub for Windows and macOS: a window onto the MailHub server's web GUI, plus what a browser
//! tab can't do: native notifications, unread badge, tray icon, keep running when the window closes,
//! and updates from the MailHub server (see `updates` below and server/core/mailhub/app_updates.py).
use std::sync::Mutex;
use std::time::{Duration, SystemTime};

use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager, RunEvent, WebviewWindow, WindowEvent, Wry,
};
use tauri_plugin_updater::{Update, UpdaterExt};
use tauri_plugin_window_state::StateFlags;

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

/// Unread count: dock badge on macOS, window title (taskbar) on Windows.
#[tauri::command]
fn set_badge(window: WebviewWindow, count: i64) {
    #[cfg(target_os = "macos")]
    {
        let _ = window.set_badge_count(if count > 0 { Some(count) } else { None });
    }
    let title = if count > 0 { format!("MailHub ({count})") } else { "MailHub".to_string() };
    let _ = window.set_title(&title);
}

/// Back to the local "connect" page to pick another server.
#[tauri::command]
fn change_server(window: WebviewWindow) -> Result<(), String> {
    let url = if cfg!(windows) { "http://tauri.localhost/?change=1" } else { "tauri://localhost/?change=1" };
    window
        .navigate(url.parse::<tauri::Url>().map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())
}

// ---------------------------------------------------------------- updates
// The app asks the MailHub server for a newer build a minute after it starts and every 6 hours, and downloads it
// in the background. A downloaded update installs as soon as the window is closed to the tray (right away if it
// already is), or from the tray menu's "Restart to update". The download is checked against the public key in
// tauri.conf.json (the private key is the GitHub secret TAURI_SIGNING_PRIVATE_KEY). An update installed while
// the window was closed starts MailHub again in the tray, not with its window open.

const CHECK_EVERY: Duration = Duration::from_secs(6 * 3600);
const FIRST_CHECK: Duration = Duration::from_secs(60);
const HIDDEN_MARK: &str = "relaunch-hidden";
const MARK_FRESH: Duration = Duration::from_secs(300);

struct Updates {
    pending: Mutex<Option<(Update, Vec<u8>)>>,
    busy: Mutex<bool>,
    item: MenuItem<Wry>,
}

fn window_hidden(app: &AppHandle) -> bool {
    app.get_webview_window("main").map(|w| !w.is_visible().unwrap_or(true)).unwrap_or(true)
}

fn mark_path(app: &AppHandle) -> Option<std::path::PathBuf> {
    app.path().app_data_dir().ok().map(|d| d.join(HIDDEN_MARK))
}

/// Started by an update that was installed while the window was closed: the mark is left just before installing,
/// and only a fresh one counts (if the installer doesn't start the app again, the next start opens the window).
fn relaunched_hidden(app: &AppHandle) -> bool {
    let Some(m) = mark_path(app) else { return false };
    let fresh = std::fs::metadata(&m)
        .and_then(|md| md.modified())
        .map(|t| SystemTime::now().duration_since(t).unwrap_or_default() < MARK_FRESH)
        .unwrap_or(false);
    let _ = std::fs::remove_file(&m);
    fresh
}

/// Install the downloaded update, if there is one. On Windows the installer takes over and this process ends;
/// on macOS the app bundle is replaced and the app restarts.
fn install_pending(app: &AppHandle) {
    let Some(state) = app.try_state::<Updates>() else { return };
    let Some((update, bytes)) = state.pending.lock().unwrap().take() else { return };
    let mark = mark_path(app);
    if window_hidden(app) {
        if let Some(m) = mark.as_ref() {
            if let Some(dir) = m.parent() {
                let _ = std::fs::create_dir_all(dir);
            }
            let _ = std::fs::write(m, b"1");
        }
    }
    match update.install(&bytes) {
        Ok(()) => app.restart(),
        Err(e) => {
            eprintln!("update install failed: {e}");
            if let Some(m) = mark {
                let _ = std::fs::remove_file(m);
            }
            let _ = state.item.set_text("Check for updates");
        }
    }
}

async fn check_now(app: AppHandle) {
    let Some(state) = app.try_state::<Updates>() else { return };
    {
        let mut busy = state.busy.lock().unwrap();
        let pending = state.pending.lock().unwrap().is_some();
        if *busy || pending {
            return;
        }
        *busy = true;
    }
    let _ = state.item.set_text("Checking for updates…");
    let found = match app.updater() {
        Ok(u) => u.check().await,
        Err(e) => Err(e),
    };
    let text = match found {
        Ok(Some(update)) => {
            let _ = state.item.set_text(format!("Downloading MailHub {}…", update.version));
            match update.download(|_, _| {}, || {}).await {
                Ok(bytes) => {
                    let label = format!("Restart to update to {}", update.version);
                    *state.pending.lock().unwrap() = Some((update, bytes));
                    label
                }
                Err(e) => {
                    eprintln!("update download failed: {e}");
                    "Check for updates".to_string()
                }
            }
        }
        Ok(None) => format!("Up to date ({})", app.package_info().version),
        Err(e) => {
            eprintln!("update check failed: {e}");
            "Check for updates".to_string()
        }
    };
    let _ = state.item.set_text(text);
    *state.busy.lock().unwrap() = false;
    let ready = state.pending.lock().unwrap().is_some();
    if ready && window_hidden(&app) {
        let a = app.clone();
        let _ = app.run_on_main_thread(move || install_pending(&a));
    }
}

fn start_update_checks(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(FIRST_CHECK).await;
        loop {
            check_now(app.clone()).await;
            tokio::time::sleep(CHECK_EVERY).await;
        }
    });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        // the window starts hidden and setup shows it (unless an update restarted the app from the tray), so the
        // saved state mustn't decide whether it's visible
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_state_flags(StateFlags::all().difference(StateFlags::VISIBLE))
                .build(),
        )
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![set_badge, change_server])
        .setup(|app| {
            let open = MenuItem::with_id(app, "open", "Open MailHub", true, None::<&str>)?;
            let update = MenuItem::with_id(app, "update", "Check for updates", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &update, &quit])?;
            app.manage(Updates { pending: Mutex::new(None), busy: Mutex::new(false), item: update.clone() });
            TrayIconBuilder::with_id("tray")
                .icon(app.default_window_icon().cloned().expect("icon"))
                .tooltip("MailHub")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, ev| match ev.id().as_ref() {
                    "open" => show_main(app),
                    "update" => {
                        let pending = app.state::<Updates>().pending.lock().unwrap().is_some();
                        if pending {
                            install_pending(app);
                        } else {
                            tauri::async_runtime::spawn(check_now(app.clone()));
                        }
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, ev| {
                    if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = ev {
                        show_main(tray.app_handle());
                    }
                })
                .build(app)?;

            let handle = app.handle().clone();
            if !relaunched_hidden(&handle) {
                show_main(&handle);
            }
            start_update_checks(handle);
            Ok(())
        })
        .on_window_event(|window, event| {
            // closing the window keeps MailHub running in the tray, so new-mail notifications still arrive;
            // a downloaded update installs then
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
                install_pending(window.app_handle());
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building MailHub");

    app.run(|app, event| {
        #[cfg(target_os = "macos")]
        if let RunEvent::Reopen { .. } = event {
            show_main(app);
        }
        let _ = (app, event);
    });
}
