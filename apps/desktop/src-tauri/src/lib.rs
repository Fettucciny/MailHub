//! MailHub for Windows and macOS: a window onto the MailHub server's web GUI, plus what a browser
//! tab can't do: native notifications, unread badge, tray icon, keep running when the window closes.
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager, RunEvent, WebviewWindow, WindowEvent,
};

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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        .plugin(tauri_plugin_window_state::Builder::default().build())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![set_badge, change_server])
        .setup(|app| {
            let open = MenuItem::with_id(app, "open", "Open MailHub", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &quit])?;
            TrayIconBuilder::with_id("tray")
                .icon(app.default_window_icon().cloned().expect("icon"))
                .tooltip("MailHub")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, ev| match ev.id().as_ref() {
                    "open" => show_main(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, ev| {
                    if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = ev {
                        show_main(tray.app_handle());
                    }
                })
                .build(app)?;
            Ok(())
        })
        .on_window_event(|window, event| {
            // closing the window keeps MailHub running in the tray, so new-mail notifications still arrive
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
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
