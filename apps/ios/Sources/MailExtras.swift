import SwiftUI

// What a mail can offer besides its text: an invitation to answer, a list to leave, an event it changed,
// and the filters of the search.

struct Clash: Codable, Hashable { let title: String; let start: Double; let end: Double }

struct Invite: Codable {
    let title: String
    let location: String?
    let start: Double
    let end: Double
    let allDay: Bool
    let repeats: Bool
    let organizer: String
    let organizerName: String?
    var answer: String?
    let past: Bool
    let clashes: [Clash]?

    var from: String { organizerName?.isEmpty == false ? organizerName! : organizer }
}

struct InvitePage: Codable { let invite: Invite? }
struct InviteAnswer: Codable { let asFile: Bool?; let note: String? }
struct Unsubscribe: Codable, Hashable { let how: String; let url: String?; let done: Double? }
struct UnsubscribeResult: Codable { let how: String?; let url: String? }
struct EventChange: Codable, Identifiable, Hashable { let id: Int; let title: String; let change: String; let cancelled: Bool }

/// An invitation: when, what else is on then, and an answer to the organizer.
struct InviteCard: View {
    let messageId: Int
    @EnvironmentObject var model: AppModel
    @State private var invite: Invite?
    @State private var sending: String?
    @State private var note: String?
    @State private var loaded = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let v = invite {
                Label { Text(v.title).font(.headline) } icon: { Image(systemName: "calendar").foregroundStyle(Theme.gold) }
                Text(when(v)).font(.subheadline)
                if let l = v.location, !l.isEmpty { Text(l).font(.subheadline) }
                Text("From " + v.from).font(.footnote).foregroundStyle(.secondary)
                if let c = v.clashes, !v.past {
                    if c.isEmpty {
                        if !v.allDay {
                            Text(v.repeats ? "You're free at the first one" : "You're free then").font(.footnote).foregroundStyle(.green)
                        }
                    } else {
                        Text("You already have " + c.map { "\($0.title) \(time($0.start)) – \(time($0.end))" }.joined(separator: ", "))
                            .font(.footnote).foregroundStyle(.orange)
                    }
                }
                if v.past {
                    Text("This meeting is over.").font(.footnote).foregroundStyle(.secondary)
                } else {
                    HStack(spacing: 8) {
                        button("Accept", "accepted")
                        button("Maybe", "tentative")
                        button("Decline", "declined")
                    }
                    .padding(.top, 4)
                    .disabled(sending != nil)
                }
                if let note { Text(note).font(.footnote).foregroundStyle(.secondary) }
            } else if loaded {
                Text("Couldn't read this invitation.").font(.footnote).foregroundStyle(.secondary)
            } else {
                ProgressView()
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.row, in: .rect(cornerRadius: 12))
        .padding(.horizontal)
        .task {
            if let page = try? await API.get("api/messages/\(messageId)/invite", as: InvitePage.self) {
                withAnimation(.smooth) {
                    invite = page.invite
                }
            }
            loaded = true
        }
    }

    @ViewBuilder private func button(_ title: String, _ value: String) -> some View {
        let on = invite?.answer == value
        Button { Task { await answer(value) } } label: {
            if sending == value { ProgressView() } else { Text(on ? "✓ " + title : title) }
        }
        .buttonStyle(.bordered)
        .tint(on ? Theme.seal : .secondary)
    }

    private func answer(_ value: String) async {
        sending = value
        defer { sending = nil }
        do {
            let r = try await API.post("api/messages/\(messageId)/invite", ["answer": value], as: InviteAnswer.self)
            withAnimation(.smooth) {
                invite?.answer = value
                note = r.note ?? (r.asFile == true
                    ? "Told \(invite?.from ?? "the organizer") by mail. This account can't answer automatically, so they may have to note it themselves."
                    : nil)
            }
            model.calendarVersion &+= 1
        } catch {
            note = error.localizedDescription
        }
    }

    private func time(_ t: Double) -> String { Date(timeIntervalSince1970: t).formatted(date: .omitted, time: .shortened) }

    private func when(_ v: Invite) -> String {
        let start = Date(timeIntervalSince1970: v.start)
        let day = start.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day())
        return (v.allDay ? day : "\(day), \(time(v.start)) – \(time(v.end))") + (v.repeats ? " · repeats" : "")
    }
}

/// This mail moved or cancelled an event in the calendar: what changed, with Undo.
struct EventChangeCard: View {
    let change: EventChange
    let undone: () -> Void
    @EnvironmentObject var model: AppModel
    @State private var error: String?

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: "calendar.badge.exclamationmark").foregroundStyle(Theme.gold)
            VStack(alignment: .leading, spacing: 2) {
                Text(change.title).font(.subheadline.weight(.semibold))
                Text((change.cancelled ? "Cancelled, taken out of your calendar. It was " : "Changed in your calendar: ") + change.change)
                    .font(.footnote).foregroundStyle(.secondary)
                if let error { Text(error).font(.footnote).foregroundStyle(.red) }
            }
            Spacer(minLength: 0)
            Button("Undo") {
                Task {
                    do {
                        try await API.send("POST", "api/calendar/events/\(change.id)/revert")
                        model.calendarVersion &+= 1
                        undone()
                    } catch {
                        self.error = error.localizedDescription
                    }
                }
            }
            .bold()
        }
        .padding(12)
        .background(Theme.row, in: .rect(cornerRadius: 12))
        .padding(.horizontal)
    }
}

/// One mail of a conversation, folded, above or below the open one.
struct ConversationRow: View {
    let message: MessageSummary

    var body: some View {
        HStack(spacing: 8) {
            Circle().fill(message.seen ? Color.clear : Theme.seal).frame(width: 7, height: 7)
            Text(message.folderSpecial == "sent" ? "Me" : message.sender)
                .font(.subheadline.weight(message.seen ? .medium : .bold)).lineLimit(1).layoutPriority(1)
            Text(message.snippet).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
            Spacer(minLength: 0)
            if message.hasAtt { Image(systemName: "paperclip").font(.caption).foregroundStyle(.secondary) }
            Text(MessageRow.when(message.when)).font(.footnote).foregroundStyle(.secondary).fixedSize()
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
        .background(Theme.row, in: .rect(cornerRadius: 10))
        .contentShape(Rectangle())
    }
}

/// Every mail of the conversation, newest first, to read while answering one of them (which starts open).
struct EmailChain: View {
    let messageId: Int
    @State private var messages: [MessageSummary]?
    @State private var error: String?

    var body: some View {
        VStack(spacing: 6) {
            if let error { Text(error).font(.footnote).foregroundStyle(.red) }
            if messages == nil && error == nil { ProgressView() }
            ForEach(messages ?? []) { ChainMail(message: $0, open: $0.id == messageId) }
        }
        .frame(maxWidth: .infinity)
        .task {
            do {
                messages = try await API.get("api/messages/\(messageId)/thread", as: ConversationPage.self).messages.reversed()
            } catch {
                if !Task.isCancelled { self.error = "Couldn't load the email chain: " + error.localizedDescription }
            }
        }
    }
}

private struct ChainMail: View {
    let message: MessageSummary
    @State var open: Bool
    @State private var height: CGFloat = 120
    @State private var ready = false

    var body: some View {
        Button { withAnimation(.smooth) { open.toggle() } } label: { ConversationRow(message: message) }
            .buttonStyle(.plain)
        if open {
            MailBody(messageId: message.id, links: message.suspicious != true, height: $height, ready: $ready)
                .frame(height: height)
                .padding(8)
                .background(Color.white, in: .rect(cornerRadius: 12))
        }
    }
}

// ------------------------------------------------------------------ search filters
struct SearchFilters: Equatable {
    var from = ""
    var after: Date?
    var before: Date?
    var account: Int?
    var attachment = false

    var isEmpty: Bool { self == SearchFilters() }

    var query: String {
        var out = ""
        if !from.isEmpty { out += "&from=" + API.q(from) }
        if let after { out += "&after=" + CalendarStore.dayKey(after) }
        if let before { out += "&before=" + CalendarStore.dayKey(before) }
        if let account { out += "&account=\(account)" }
        if attachment { out += "&attachment=1" }
        return out
    }
}

struct SearchFilterSheet: View {
    let accounts: [Account]
    @State var filters: SearchFilters
    let apply: (SearchFilters) -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("From: name or address", text: $filters.from)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    date("Since", $filters.after)
                    date("Before", $filters.before)
                    Picker("Account", selection: $filters.account) {
                        Text("All accounts").tag(Int?.none)
                        ForEach(accounts) { Text($0.email).tag(Optional($0.id)) }
                    }
                    Toggle("Has an attachment", isOn: $filters.attachment).tint(Theme.seal)
                }
                .silkRows()
                Section {
                    Button("Clear filters", role: .destructive) {
                        apply(SearchFilters())
                        dismiss()
                    }
                }
                .silkRows()
            }
            .silkBackground()
            .navigationTitle("Search filters")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button { dismiss() } label: { Label("Close", systemImage: "xmark") }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button {
                        filters.from = filters.from.trimmingCharacters(in: .whitespaces)
                        apply(filters)
                        dismiss()
                    } label: { Label("Search", systemImage: "magnifyingglass") }
                }
            }
        }
        .presentationDetents([.medium, .large])
    }

    @ViewBuilder private func date(_ title: String, _ value: Binding<Date?>) -> some View {
        Toggle(title, isOn: Binding(get: { value.wrappedValue != nil },
                                    set: { value.wrappedValue = $0 ? Calendar.current.startOfDay(for: .now) : nil }).animation(.smooth))
            .tint(Theme.seal)
        if value.wrappedValue != nil {
            DatePicker(title, selection: Binding(get: { value.wrappedValue ?? .now }, set: { value.wrappedValue = $0 }),
                       displayedComponents: .date)
        }
    }
}
