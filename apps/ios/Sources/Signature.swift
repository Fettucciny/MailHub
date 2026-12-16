import SwiftUI

/// Mail account signatures. The server keeps each account's signature as HTML (the web settings page keeps its
/// formatting and links); the phone shows and edits it as text.
enum Signature {
    /// The signature as plain text, for showing and editing on the phone.
    static func text(_ html: String?) -> String {
        guard var s = html, !s.isEmpty else { return "" }
        for (pattern, with) in [("(?i)<br\\s*/?>", "\n"), ("(?i)</(p|div|li|tr|h[1-6])>", "\n"), ("<[^>]+>", "")] {
            s = s.replacingOccurrences(of: pattern, with: with, options: .regularExpression)
        }
        for (entity, char) in [("&nbsp;", " "), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", "\""), ("&#39;", "'"), ("&amp;", "&")] {
            s = s.replacingOccurrences(of: entity, with: char)
        }
        return s.replacingOccurrences(of: "\n{3,}", with: "\n\n", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// Typed text as HTML (escaped, line breaks kept).
    static func html(_ text: String) -> String {
        text.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;").replacingOccurrences(of: "\n", with: "<br>")
    }

    /// True when the HTML has more than text and line breaks (links, fonts, pictures), which editing here
    /// would replace with plain text.
    static func isFormatted(_ html: String?) -> Bool {
        guard let html else { return false }
        let tags = html.replacingOccurrences(of: "(?i)</?(br|div|p|span)\\s*/?>", with: "", options: .regularExpression)
        return tags.range(of: "<[a-zA-Z]", options: .regularExpression) != nil
    }
}

/// Settings > an account: its signature.
struct SignatureEditor: View {
    let account: Account
    var onSaved: (String) -> Void = { _ in }
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        Form {
            Section {
                TextField("Your signature", text: $text, axis: .vertical)
                    .lineLimit(4...)
            } footer: {
                Text(Signature.isFormatted(account.signature)
                     ? "This signature has formatting from the web settings page. Saving here replaces it with plain text."
                     : "Added below new mail, replies and forwards from this account, here and on the PC.")
            }
            .silkRows()
            if let error {
                Section { Text(error).foregroundStyle(.red) }.silkRows()
            }
        }
        .silkBackground()
        .navigationTitle("Signature")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button { Task { await save() } } label: {
                    if saving { ProgressView() } else { Label("Save", systemImage: "checkmark") }
                }
                .disabled(saving || text == Signature.text(account.signature))
            }
        }
        .onAppear { text = Signature.text(account.signature) }
    }

    private func save() async {
        saving = true
        defer { saving = false }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let html = trimmed.isEmpty ? "" : Signature.html(trimmed)
        do {
            try await API.send("PATCH", "api/accounts/\(account.id)", ["signature": html])
            onSaved(html)
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }
}
