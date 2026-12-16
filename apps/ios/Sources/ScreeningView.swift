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
            ScrollView {
                if !shown.isEmpty {
                    LazyVStack(spacing: 0) {
                        ForEach(shown) { item in
                            SwipeRow(leading: leadingAction(item), trailing: trailingAction(item)) {
                                ScreeningRow(item: item, busy: busy.contains(item.key))
                                    .padding(.horizontal, 16).padding(.vertical, 10)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(Theme.rowOpaque)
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
                            .transition(.asymmetric(insertion: .opacity, removal: .opacity.combined(with: .scale(scale: 0.96, anchor: .top))))
                            if item.id != shown.last?.id {
                                Rectangle().fill(.white.opacity(0.08)).frame(height: 0.5).padding(.leading, 58)
                            }
                        }
                    }
                    .clipShape(.rect(cornerRadius: 18))
                    .padding(.horizontal, 14)
                    .padding(.top, 8)
                    Text("Swipe right to keep what MailHub did, left to undo it; swipe all the way to do it at once. "
                         + "You can swipe several at the same time. MailHub learns from both.")
                        .font(.footnote).foregroundStyle(.secondary)
                        .padding(.horizontal, 30).padding(.top, 8).padding(.bottom, 24)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .background(Theme.silk.ignoresSafeArea())
            .toolbarBackground(.hidden, for: .navigationBar)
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

    private func leadingAction(_ item: ScreeningItem) -> SwipeAction? {
        if item.state == "open" {
            return SwipeAction(label: item.keepLabel, icon: "checkmark", color: .green) { Task { await act("keep", item) } }
        }
        return item.canReopen != false ? reopen(item) : nil
    }

    private func trailingAction(_ item: ScreeningItem) -> SwipeAction? {
        if item.state == "open" {
            return SwipeAction(label: item.revertLabel, icon: "arrow.uturn.backward", color: .orange) {
                Task { await act("revert", item) }
            }
        }
        return item.canReopen != false ? reopen(item) : nil
    }

    private func reopen(_ item: ScreeningItem) -> SwipeAction {
        SwipeAction(label: "Undo", icon: "arrow.uturn.backward", color: .gray) { Task { await act("reopen", item) } }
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
