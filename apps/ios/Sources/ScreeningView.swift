import SwiftUI

/// MailHub's recent automatic decisions (`/api/screening`): mail the spam filter moved, events the calendar
/// agent added, and spam-trial disagreements. Swipe right to keep a decision, left to revert it.
struct ScreeningView: View {
    @EnvironmentObject var model: AppModel
    @State private var items: [ScreeningItem] = []
    @State private var loaded = false
    @State private var error: String?
    @AppStorage("screeningFilter") private var filter = "open"
    @State private var busy: Set<String> = []

    private var shown: [ScreeningItem] { filter == "open" ? items.filter { $0.state == "open" } : items }

    var body: some View {
        NavigationStack {
            List {
                if !shown.isEmpty {
                    Section {
                        ForEach(shown) { item in
                            ScreeningRow(item: item, busy: busy.contains(item.key))
                                .swipeActions(edge: .leading, allowsFullSwipe: true) {
                                    if item.state == "open" {
                                        Button { Task { await act("keep", item) } } label: {
                                            Label(item.keepLabel, systemImage: "checkmark")
                                        }
                                        .tint(.green)
                                    } else if item.canReopen != false {
                                        Button { Task { await act("reopen", item) } } label: {
                                            Label("Undo", systemImage: "arrow.uturn.backward")
                                        }
                                        .tint(.gray)
                                    }
                                }
                                .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                                    if item.state == "open" {
                                        Button { Task { await act("revert", item) } } label: {
                                            Label(item.revertLabel, systemImage: "arrow.uturn.backward")
                                        }
                                        .tint(.orange)
                                    } else if item.canReopen != false {
                                        Button { Task { await act("reopen", item) } } label: {
                                            Label("Undo", systemImage: "arrow.uturn.backward")
                                        }
                                        .tint(.gray)
                                    }
                                }
                                .contextMenu {
                                    if let id = item.messageId {
                                        Button { model.openFromNotification(id) } label: { Label("Open mail", systemImage: "envelope") }
                                    }
                                    if item.state == "open" {
                                        Button { Task { await act("keep", item) } } label: { Label(item.keepLabel, systemImage: "checkmark") }
                                        Button { Task { await act("revert", item) } } label: {
                                            Label(item.revertLabel, systemImage: "arrow.uturn.backward")
                                        }
                                    }
                                }
                        }
                    } footer: {
                        Text("Swipe right to keep what MailHub did, left to undo it. MailHub learns from both.")
                    }
                    .silkRows()
                }
            }
            .silkBackground()
            .overlay {
                if !loaded && error == nil {
                    ProgressView()
                } else if let error, items.isEmpty {
                    ContentUnavailableView("Can't load", systemImage: "wifi.exclamationmark", description: Text(error))
                } else if shown.isEmpty {
                    ContentUnavailableView(filter == "open" ? "All reviewed" : "Nothing yet",
                                           systemImage: "checkmark.shield",
                                           description: Text("MailHub's spam and calendar decisions from the last two weeks show here."))
                }
            }
            .animation(.smooth, value: shown)
            .navigationTitle("Screening")
            .toolbar {
                ToolbarItem(placement: .principal) {
                    Picker("Show", selection: $filter.animation(.smooth)) {
                        Text("To review").tag("open")
                        Text("All").tag("all")
                    }
                    .pickerStyle(.segmented)
                    .frame(width: 200)
                }
            }
            .navigationBarTitleDisplayMode(.inline)
            .refreshable { await load() }
            .task { await load() }
        }
    }

    private func load() async {
        do {
            let list = try await API.get("api/screening", as: ScreeningList.self)
            withAnimation(.smooth) {
                items = list.items
                model.screeningOpen = list.open
                loaded = true
                error = nil
            }
        } catch {
            withAnimation(.smooth) { self.error = error.localizedDescription; loaded = true }
        }
    }

    private func act(_ action: String, _ item: ScreeningItem) async {
        let newState = action == "keep" ? "kept" : action == "revert" ? "reverted" : "open"
        let old = item.state
        busy.insert(item.key)
        defer { busy.remove(item.key) }
        withAnimation(.smooth) { set(item.key, newState) }
        do {
            try await API.send("POST", "api/screening/\(action)", ["key": item.key])
            UINotificationFeedbackGenerator().notificationOccurred(.success)
            if item.kind == "spam" { model.mailChanged() }
        } catch {
            withAnimation(.smooth) {
                set(item.key, old)
                self.error = error.localizedDescription
            }
        }
        withAnimation(.smooth) { model.screeningOpen = items.filter { $0.state == "open" }.count }
    }

    private func set(_ key: String, _ state: String) {
        if let i = items.firstIndex(where: { $0.key == key }) { items[i].state = state }
    }
}

struct ScreeningRow: View {
    let item: ScreeningItem
    let busy: Bool

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: icon)
                .font(.title3)
                .foregroundStyle(tint)
                .frame(width: 30, height: 30)
                .background(tint.opacity(0.14), in: .circle)
            VStack(alignment: .leading, spacing: 3) {
                HStack {
                    Text(item.summary).font(.caption.weight(.semibold)).foregroundStyle(tint)
                    Spacer()
                    if let w = item.when {
                        Text(Date(timeIntervalSince1970: w), format: .relative(presentation: .named))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                Text(item.title).font(.body.weight(.medium)).lineLimit(2)
                if !item.from.isEmpty { Text(item.from).font(.subheadline).foregroundStyle(.secondary).lineLimit(1) }
                if let s = item.start {
                    Label(Date(timeIntervalSince1970: s).formatted(date: .abbreviated, time: .shortened), systemImage: "calendar")
                        .font(.caption).foregroundStyle(.secondary)
                }
                if !item.reason.isEmpty {
                    Text(item.reason).font(.caption).foregroundStyle(.secondary).lineLimit(3)
                }
                if item.state != "open" {
                    Label(item.state == "kept" ? "Kept" : "Reverted",
                          systemImage: item.state == "kept" ? "checkmark.circle.fill" : "arrow.uturn.backward.circle.fill")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(item.state == "kept" ? .green : .orange)
                        .transition(.scale.combined(with: .opacity))
                }
            }
            .opacity(item.state == "open" ? 1 : 0.6)
            if busy { ProgressView() }
        }
        .padding(.vertical, 4)
        .animation(.smooth, value: item.state)
    }

    private var icon: String {
        switch item.kind {
        case "calendar": "calendar.badge.plus"
        case "trial": "scalemass"
        default: item.action == "rescue" ? "tray.and.arrow.up" : "xmark.bin"
        }
    }

    private var tint: Color {
        switch item.kind {
        case "calendar": .blue
        case "trial": .purple
        default: item.action == "rescue" ? .green : .red
        }
    }
}
