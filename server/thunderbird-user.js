// MailHub: let Thunderbird load the MailHub Bridge add-on that the bridge writes into extensions/
user_pref("extensions.autoDisableScopes", 0);
user_pref("xpinstall.signatures.required", false);
user_pref("devtools.console.stdout.chrome", true);
user_pref("devtools.console.stdout.content", true);
user_pref("browser.dom.window.dump.enabled", true);
user_pref("extensions.logging.enabled", true);
// MailHub reads every folder through the bridge: keep them all current, not just the Inbox
user_pref("mail.server.default.check_all_folders_for_new", true);
user_pref("mail.check_all_imap_folders_for_new", true);
user_pref("mail.server.default.check_time", 2);
// MailHub's own spam filter decides; Thunderbird's junk filter must not move or mark mail
user_pref("mail.server.default.spamLevel", 0);
user_pref("mail.spam.manualMark", false);
// one Archive folder (not per-year subfolders), no pop-ups or sounds on the server
user_pref("mail.identity.default.archive_granularity", 0);
user_pref("mail.biff.show_alert", false);
user_pref("mail.biff.play_sound", false);
user_pref("mailnews.start_page.enabled", false);
user_pref("mail.warn_on_send_accel_key", false);
// no "make Thunderbird your default mail app" dialog (it would sit on the server's screen)
user_pref("mail.shell.checkDefaultClient", false);
// show every folder on the server, not only subscribed ones (MailHub mirrors them all)
user_pref("mail.server.default.using_subscription", false);
