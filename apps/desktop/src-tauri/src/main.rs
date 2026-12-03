// No console window on Windows, ever.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    mailhub_lib::run()
}
