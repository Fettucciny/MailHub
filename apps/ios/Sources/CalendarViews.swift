import SwiftUI

enum CalMode: String, CaseIterable, Identifiable {
    case day = "Day", week = "Week", month = "Month", trips = "Trips"
    var id: String { rawValue }
}

@MainActor
final class CalendarStore: ObservableObject {
    @Published var calendars: [CalendarInfo] = []
    @Published var events: [CalendarEvent] = []
    @Published var connected = true
    @Published var loading = false
    @Published var error: String?
    private var loadedRange: (Date, Date)?

    func load(_ start: Date, _ end: Date, force: Bool = false) async {
        if !force, let r = loadedRange, r.0 <= start, r.1 >= end { return }
        loading = true
        defer { loading = false }
        // a little either side, so moving a day or a week rarely waits
        let s = Calendar.current.date(byAdding: .day, value: -7, to: start)!
        let e = Calendar.current.date(byAdding: .day, value: 7, to: end)!
        do {
            let r = try await API.get("api/calendar/view?start=\(Int(s.timeIntervalSince1970))&end=\(Int(e.timeIntervalSince1970))",
                                      as: CalendarRange.self)
            withAnimation(.smooth) {
                connected = r.connected ?? true
                calendars = r.calendars
                events = r.events
                error = nil
            }
            loadedRange = (s, e)
        } catch {
            withAnimation(.smooth) { self.error = error.localizedDescription }
        }
    }

    func invalidate() { loadedRange = nil }

    func color(_ e: CalendarEvent) -> Color {
        let hex = calendars.first { $0.url == e.calendar }?.color ?? ""
        return Color(hex: hex) ?? .accentColor
    }

    func events(on day: Date) -> [CalendarEvent] {
        let cal = Calendar.current
        let start = cal.startOfDay(for: day), end = cal.date(byAdding: .day, value: 1, to: start)!
        let key = Self.dayKey(day)
        return events.filter { e in
            if e.allDay, let s = e.startDate {
                let en = e.endDate ?? s
                return s <= key && (key < en || s == en)
            }
            return e.startDateValue < end && e.endDateValue > start
        }
        .sorted { ($0.allDay ? 0 : 1, $0.start) < ($1.allDay ? 0 : 1, $1.start) }
    }

    nonisolated static func dayKey(_ d: Date) -> String {
        let c = Calendar.current.dateComponents([.year, .month, .day], from: d)
        return String(format: "%04d-%02d-%02d", c.year!, c.month!, c.day!)
    }
}

struct CalendarRoot: View {
    @EnvironmentObject var model: AppModel
    @StateObject private var store = CalendarStore()
    @AppStorage("calMode") private var mode: CalMode = .month
    @State private var selected = Calendar.current.startOfDay(for: .now)
    @State private var creating = false
    @State private var shownEvent: CalendarEvent?
    @State private var direction: Edge = .trailing

    private var cal: Calendar { Calendar.current }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Picker("View", selection: $mode.animation(.smooth)) {
                    ForEach(CalMode.allCases) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)
                .padding(.horizontal)
                .padding(.bottom, 8)

                if mode == .trips {
                    TripsView().transition(.opacity)
                } else if !store.connected {
                    ContentUnavailableView {
                        Label("No calendar connected", systemImage: "calendar.badge.exclamationmark")
                    } description: {
                        Text("Connect your iCloud calendar in Settings → Calendar.")
                    } actions: {
                        Button("Open Settings") { model.tab = .settings }.buttonStyle(.glass)
                    }
                    .frame(maxHeight: .infinity)
                } else {
                    Group {
                        switch mode {
                        case .month: MonthView(store: store, selected: $selected, open: { shownEvent = $0 })
                        case .week: WeekView(store: store, selected: $selected, open: { shownEvent = $0 })
                        case .day: DayTimeline(store: store, day: selected, open: { shownEvent = $0 })
                        case .trips: EmptyView()
                        }
                    }
                    .id("\(mode.rawValue)-\(periodKey)")
                    .transition(.asymmetric(insertion: .move(edge: direction).combined(with: .opacity),
                                            removal: .move(edge: direction == .trailing ? .leading : .trailing)
                                                .combined(with: .opacity)))
                    .gesture(DragGesture(minimumDistance: 30).onEnded { g in
                        guard abs(g.translation.width) > abs(g.translation.height) * 1.5 else { return }
                        step(g.translation.width < 0 ? 1 : -1)
                    })
                }
            }
            .background(Theme.silk.ignoresSafeArea())
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button {
                        if mode == .trips { withAnimation(.smooth) { mode = .day } }
                        direction = selected < cal.startOfDay(for: .now) ? .trailing : .leading
                        withAnimation(.smooth) { selected = cal.startOfDay(for: .now) }
                    } label: { Label("Today", systemImage: "calendar.badge.clock") }
                }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    Button { step(-1) } label: { Label("Previous", systemImage: "chevron.left") }
                        .disabled(mode == .trips)
                    Button { step(1) } label: { Label("Next", systemImage: "chevron.right") }
                        .disabled(mode == .trips)
                }
                ToolbarSpacer(.fixed, placement: .topBarTrailing)
                ToolbarItem(placement: .topBarTrailing) {
                    Button { creating = true } label: { Label("New event", systemImage: "plus") }
                        .disabled(!store.connected)
                }
            }
            .overlay(alignment: .top) {
                if store.loading && store.events.isEmpty { ProgressView().padding(.top, 80) }
            }
            .task(id: rangeKey) { await store.load(range.0, range.1) }
            .onChange(of: model.calendarVersion) {
                store.invalidate()
                Task { await store.load(range.0, range.1, force: true) }
            }
            .refreshable { store.invalidate(); await store.load(range.0, range.1, force: true) }
            .sheet(isPresented: $creating) {
                EventEditor(store: store, day: selected) {
                    store.invalidate()
                    Task { await store.load(range.0, range.1, force: true) }
                }
            }
            .sheet(item: $shownEvent) { e in
                EventDetail(event: e, color: store.color(e)) {
                    store.invalidate()
                    Task { await store.load(range.0, range.1, force: true) }
                }
                .presentationDetents([.medium, .large])
            }
        }
    }

    private var title: String {
        switch mode {
        case .month: return selected.formatted(.dateTime.month(.wide).year())
        case .week:
            let w = cal.dateInterval(of: .weekOfYear, for: selected)!
            return w.start.formatted(.dateTime.month(.abbreviated).day()) + " – " +
                cal.date(byAdding: .day, value: 6, to: w.start)!.formatted(.dateTime.month(.abbreviated).day())
        case .day: return selected.formatted(.dateTime.weekday(.wide).month(.abbreviated).day())
        case .trips: return "Trips"
        }
    }

    private var periodKey: String {
        switch mode {
        case .month: "\(cal.component(.year, from: selected))-\(cal.component(.month, from: selected))"
        case .week: "\(cal.dateInterval(of: .weekOfYear, for: selected)!.start.timeIntervalSince1970)"
        case .day, .trips: CalendarStore.dayKey(selected)
        }
    }

    private var range: (Date, Date) {
        switch mode {
        case .month:
            let m = cal.dateInterval(of: .month, for: selected)!
            let start = cal.dateInterval(of: .weekOfYear, for: m.start)!.start
            return (start, cal.date(byAdding: .day, value: 42, to: start)!)
        case .week:
            let w = cal.dateInterval(of: .weekOfYear, for: selected)!
            return (w.start, w.end)
        case .day, .trips:
            let s = cal.startOfDay(for: selected)
            return (s, cal.date(byAdding: .day, value: 1, to: s)!)
        }
    }

    private var rangeKey: String { "\(range.0.timeIntervalSince1970)" }

    private func step(_ n: Int) {
        let unit: Calendar.Component = mode == .month ? .month : mode == .week ? .weekOfYear : .day
        direction = n > 0 ? .trailing : .leading
        withAnimation(.smooth(duration: 0.3)) {
            selected = cal.date(byAdding: unit, value: n, to: selected)!
        }
    }
}

// ------------------------------------------------------------------ month
struct MonthView: View {
    @ObservedObject var store: CalendarStore
    @Binding var selected: Date
    let open: (CalendarEvent) -> Void
    private let cal = Calendar.current

    var body: some View {
        let month = cal.dateInterval(of: .month, for: selected)!
        let first = cal.dateInterval(of: .weekOfYear, for: month.start)!.start
        let days = (0..<42).map { cal.date(byAdding: .day, value: $0, to: first)! }
        let weeks = cal.isDate(days[35], equalTo: month.start, toGranularity: .month) ? 6 : 5
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                ForEach(0..<7, id: \.self) { i in
                    Text(cal.veryShortStandaloneWeekdaySymbols[(i + cal.firstWeekday - 1) % 7])
                        .font(.caption2.weight(.semibold)).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity)
                }
            }
            .padding(.bottom, 4)
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 0), count: 7), spacing: 2) {
                ForEach(days.prefix(weeks * 7), id: \.self) { d in
                    DayCell(day: d, inMonth: cal.isDate(d, equalTo: month.start, toGranularity: .month),
                            selected: cal.isDate(d, inSameDayAs: selected),
                            colors: store.events(on: d).prefix(3).map(store.color))
                        .onTapGesture { withAnimation(.snappy) { selected = d } }
                }
            }
            .padding(.horizontal, 6)
            Divider().padding(.top, 6)
            DayAgenda(store: store, day: selected, open: open)
        }
    }
}

struct DayCell: View {
    let day: Date
    let inMonth: Bool
    let selected: Bool
    let colors: [Color]

    var body: some View {
        let today = Calendar.current.isDateInToday(day)
        VStack(spacing: 3) {
            Text("\(Calendar.current.component(.day, from: day))")
                .font(.callout.weight(today || selected ? .bold : .regular))
                .foregroundStyle(selected ? .white : today ? Theme.seal : inMonth ? .primary : .secondary.opacity(0.5))
                .frame(width: 32, height: 32)
                .background {
                    if selected {
                        Circle().fill(today ? Theme.seal : Theme.rowStrong)
                    }
                }
            HStack(spacing: 2) {
                ForEach(colors.indices, id: \.self) { Circle().fill(colors[$0]).frame(width: 5, height: 5) }
            }
            .frame(height: 5)
        }
        .frame(maxWidth: .infinity, minHeight: 46)
        .contentShape(Rectangle())
        .animation(.snappy, value: selected)
    }
}

struct DayAgenda: View {
    @ObservedObject var store: CalendarStore
    let day: Date
    let open: (CalendarEvent) -> Void

    var body: some View {
        let list = store.events(on: day)
        List {
            Section(day.formatted(.dateTime.weekday(.wide).month(.wide).day())) {
                if list.isEmpty {
                    Text("No events").foregroundStyle(.secondary)
                }
                ForEach(list) { e in
                    Button { open(e) } label: { EventRow(event: e, color: store.color(e)) }
                        .buttonStyle(.plain)
                }
            }
            .silkRows()
        }
        .silkBackground()
        .listStyle(.insetGrouped)
        .animation(.smooth, value: list)
    }
}

struct EventRow: View {
    let event: CalendarEvent
    let color: Color

    var body: some View {
        HStack(spacing: 10) {
            RoundedRectangle(cornerRadius: 2).fill(color).frame(width: 4)
            VStack(alignment: .leading, spacing: 2) {
                Text(event.title).font(.body.weight(.medium)).lineLimit(2)
                Text(event.allDay ? "All day" : event.startDateValue.formatted(date: .omitted, time: .shortened) + " – " +
                     event.endDateValue.formatted(date: .omitted, time: .shortened))
                    .font(.subheadline).foregroundStyle(.secondary)
                if let f = event.flight {
                    Label(f.line, systemImage: "airplane").font(.caption).foregroundStyle(.secondary).lineLimit(1)
                } else if let l = event.location, !l.isEmpty {
                    Label(l, systemImage: "mappin").font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 2)
        .contentShape(Rectangle())
    }
}

// ------------------------------------------------------------------ week
struct WeekView: View {
    @ObservedObject var store: CalendarStore
    @Binding var selected: Date
    let open: (CalendarEvent) -> Void
    private let cal = Calendar.current

    var body: some View {
        let start = cal.dateInterval(of: .weekOfYear, for: selected)!.start
        let days = (0..<7).map { cal.date(byAdding: .day, value: $0, to: start)! }
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                ForEach(days, id: \.self) { d in
                    let sel = cal.isDate(d, inSameDayAs: selected)
                    VStack(spacing: 2) {
                        Text(d.formatted(.dateTime.weekday(.narrow))).font(.caption2).foregroundStyle(.secondary)
                        Text("\(cal.component(.day, from: d))")
                            .font(.callout.weight(sel ? .bold : .regular))
                            .foregroundStyle(sel ? .white : cal.isDateInToday(d) ? Theme.seal : .primary)
                            .frame(width: 30, height: 30)
                            .background { if sel { Circle().fill(cal.isDateInToday(d) ? Theme.seal : Theme.rowStrong) } }
                    }
                    .frame(maxWidth: .infinity)
                    .contentShape(Rectangle())
                    .onTapGesture { withAnimation(.snappy) { selected = d } }
                }
            }
            .padding(.leading, Timeline.gutter)
            .padding(.bottom, 6)
            Timeline(store: store, days: days, open: open)
        }
    }
}

struct DayTimeline: View {
    @ObservedObject var store: CalendarStore
    let day: Date
    let open: (CalendarEvent) -> Void
    var body: some View { Timeline(store: store, days: [Calendar.current.startOfDay(for: day)], open: open) }
}

/// Hours down the side, one column per day, all-day events in a strip on top. Scrolls to 7 am (or now).
struct Timeline: View {
    @ObservedObject var store: CalendarStore
    let days: [Date]
    let open: (CalendarEvent) -> Void
    static let gutter: CGFloat = 44
    private let hour: CGFloat = 52
    private let cal = Calendar.current

    var body: some View {
        VStack(spacing: 0) {
            let allDay = days.map { d in store.events(on: d).filter(\.allDay) }
            if allDay.contains(where: { !$0.isEmpty }) {
                HStack(alignment: .top, spacing: 2) {
                    Text("all-day").font(.caption2).foregroundStyle(.secondary).frame(width: Self.gutter - 2)
                    ForEach(days.indices, id: \.self) { i in
                        VStack(spacing: 2) {
                            ForEach(allDay[i]) { e in
                                Text(e.title).font(.caption2.weight(.medium)).lineLimit(1)
                                    .padding(.horizontal, 4).padding(.vertical, 2)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(store.color(e).opacity(0.25), in: .rect(cornerRadius: 4))
                                    .onTapGesture { open(e) }
                            }
                        }
                        .frame(maxWidth: .infinity)
                    }
                }
                .padding(.horizontal, 4).padding(.vertical, 4)
                Divider()
            }
            ScrollViewReader { proxy in
                ScrollView {
                    ZStack(alignment: .topLeading) {
                        VStack(spacing: 0) {
                            ForEach(0..<24, id: \.self) { h in
                                HStack(alignment: .top, spacing: 0) {
                                    Text(h == 0 ? "" : Self.hourLabel(h))
                                        .font(.caption2).foregroundStyle(.secondary)
                                        .frame(width: Self.gutter - 6, alignment: .trailing)
                                        .offset(y: -7)
                                    VStack { Divider() }.padding(.leading, 6)
                                }
                                .frame(height: hour, alignment: .top)
                                .id(h)
                            }
                        }
                        GeometryReader { g in
                            let colW = (g.size.width - Self.gutter) / CGFloat(days.count)
                            ForEach(days.indices, id: \.self) { i in
                                ForEach(layout(days[i])) { slot in
                                    let w = colW / CGFloat(slot.columns)
                                    EventBlock(event: slot.event, color: store.color(slot.event), compact: days.count > 1)
                                        .frame(width: max(w - 2, 10), height: max(slot.height, 20))
                                        .offset(x: Self.gutter + colW * CGFloat(i) + w * CGFloat(slot.column) + 1, y: slot.top)
                                        .onTapGesture { open(slot.event) }
                                }
                            }
                            if let i = days.firstIndex(where: cal.isDateInToday) {
                                let y = CGFloat(Date.now.timeIntervalSince(cal.startOfDay(for: .now)) / 3600) * hour
                                Rectangle().fill(Theme.seal).frame(width: colW, height: 2)
                                    .overlay(alignment: .leading) { Circle().fill(Theme.seal).frame(width: 8, height: 8).offset(x: -4) }
                                    .offset(x: Self.gutter + colW * CGFloat(i), y: y)
                            }
                        }
                    }
                    .frame(height: hour * 24)
                    .padding(.top, 8)
                }
                .onAppear {
                    let h = days.contains(where: cal.isDateInToday) ? max(cal.component(.hour, from: .now) - 1, 0) : 7
                    proxy.scrollTo(h, anchor: .top)
                }
            }
        }
    }

    static func hourLabel(_ h: Int) -> String {
        var c = DateComponents(); c.hour = h
        return (Calendar.current.date(from: c) ?? .now).formatted(.dateTime.hour())
    }

    struct Slot: Identifiable {
        let event: CalendarEvent
        var top: CGFloat, height: CGFloat, column: Int, columns: Int
        var id: String { event.id }
    }

    /// Overlapping events share their column side by side.
    private func layout(_ day: Date) -> [Slot] {
        let start = cal.startOfDay(for: day)
        let end = cal.date(byAdding: .day, value: 1, to: start)!
        var slots: [Slot] = store.events(on: day).filter { !$0.allDay }.map { e in
            let s = max(e.startDateValue, start), en = min(e.endDateValue, end)
            return Slot(event: e, top: CGFloat(s.timeIntervalSince(start) / 3600) * hour,
                        height: CGFloat(en.timeIntervalSince(s) / 3600) * hour, column: 0, columns: 1)
        }
        slots.sort { $0.top < $1.top }
        var group: [Int] = []
        var groupEnd: CGFloat = -1
        func close() {
            let n = (group.map { slots[$0].column }.max() ?? 0) + 1
            for i in group { slots[i].columns = n }
            group = []
        }
        for i in slots.indices {
            if slots[i].top >= groupEnd { close(); groupEnd = -1 }
            var used = Set<Int>()
            for j in group where slots[j].top + max(slots[j].height, 20) > slots[i].top { used.insert(slots[j].column) }
            slots[i].column = (0...).first { !used.contains($0) }!
            group.append(i)
            groupEnd = max(groupEnd, slots[i].top + max(slots[i].height, 20))
        }
        close()
        return slots
    }
}

struct EventBlock: View {
    let event: CalendarEvent
    let color: Color
    let compact: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(event.title).font((compact ? Font.caption2 : .caption).weight(.semibold)).lineLimit(compact ? 3 : 2)
            if !compact {
                Text(event.startDateValue.formatted(date: .omitted, time: .shortened))
                    .font(.caption2).foregroundStyle(.secondary)
            }
            if let f = event.flight { Text(f.line).font(.caption2).foregroundStyle(.secondary).lineLimit(compact ? 4 : 1) }
        }
        .padding(.horizontal, 4).padding(.vertical, 2)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(color.opacity(0.22), in: .rect(cornerRadius: 5))
        .overlay(alignment: .leading) { RoundedRectangle(cornerRadius: 1.5).fill(color).frame(width: 3) }
        .clipShape(.rect(cornerRadius: 5))
    }
}

// ------------------------------------------------------------------ one event, new event
struct EventDetail: View {
    let event: CalendarEvent
    let color: Color
    let changed: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var confirm = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack(alignment: .top, spacing: 10) {
                        Circle().fill(color).frame(width: 12, height: 12).padding(.top, 6)
                        Text(event.title).font(.title3.bold())
                    }
                    Label(when, systemImage: "clock")
                    if let l = event.location, !l.isEmpty { Label(l, systemImage: "mappin.and.ellipse") }
                    if event.recurring == true { Label("Repeats", systemImage: "repeat") }
                }
                .silkRows()
                if let f = event.flight, let a = f.departs, let b = f.arrives {
                    Section("Local times") {
                        LabeledContent("Departs \(f.from)") { Text(localTime(a, f.terminal)).multilineTextAlignment(.trailing) }
                        LabeledContent("Arrives \(f.to)") { Text(localTime(b, f.arrivalTerminal)).multilineTextAlignment(.trailing) }
                    }
                    .silkRows()
                }
                if let n = event.notes, !n.isEmpty {
                    Section("Notes") { Text(n).textSelection(.enabled) }
                    .silkRows()
                }
                if event.href != nil {
                    Section {
                        Button("Delete event", role: .destructive) { confirm = true }
                    }
                    .silkRows()
                }
                if let error { Section { Text(error).foregroundStyle(.red) }.silkRows() }
            }
            .silkBackground()
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button { dismiss() } label: { Label("Close", systemImage: "xmark") }
                }
            }
            .confirmationDialog(event.recurring == true ? "Delete every occurrence of this event?" : "Delete this event?",
                                isPresented: $confirm, titleVisibility: .visible) {
                Button("Delete", role: .destructive) { Task { await delete() } }
            }
        }
    }

    private var when: String {
        if event.allDay { return event.startDateValue.formatted(date: .complete, time: .omitted) }
        let same = Calendar.current.isDate(event.startDateValue, inSameDayAs: event.endDateValue)
        return event.startDateValue.formatted(date: .abbreviated, time: .shortened) + " – " +
            (same ? event.endDateValue.formatted(date: .omitted, time: .shortened)
                  : event.endDateValue.formatted(date: .abbreviated, time: .shortened))
    }

    private func localTime(_ w: WallTime, _ terminal: String?) -> String {
        "\(w.weekday), \(w.clock)" + (terminal.map { "\nTerminal \($0)" } ?? "")
    }

    private func delete() async {
        guard let href = event.href else { return }
        do {
            try await API.send("POST", "api/calendar/view/delete", ["href": href])
            changed()
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

struct EventEditor: View {
    @ObservedObject var store: CalendarStore
    let day: Date
    let saved: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var title = ""
    @State private var allDay = false
    @State private var start = Date()
    @State private var end = Date()
    @State private var calendar = ""
    @State private var location = ""
    @State private var notes = ""
    @State private var alert = 15
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Title", text: $title)
                    TextField("Location", text: $location)
                }
                .silkRows()
                Section {
                    Toggle("All day", isOn: $allDay.animation(.smooth))
                    DatePicker("Starts", selection: $start, displayedComponents: allDay ? .date : [.date, .hourAndMinute])
                    DatePicker("Ends", selection: $end, in: start..., displayedComponents: allDay ? .date : [.date, .hourAndMinute])
                }
                .silkRows()
                Section {
                    if store.calendars.count > 1 {
                        Picker("Calendar", selection: $calendar) {
                            ForEach(store.calendars, id: \.url) { c in
                                Label { Text(c.name) } icon: {
                                    Image(systemName: "circle.fill").foregroundStyle(Color(hex: c.color) ?? .accentColor)
                                }
                                .tag(c.url)
                            }
                        }
                    }
                    Picker("Alert", selection: $alert) {
                        Text("None").tag(0)
                        Text("5 minutes before").tag(5)
                        Text("15 minutes before").tag(15)
                        Text("30 minutes before").tag(30)
                        Text("1 hour before").tag(60)
                        Text("1 day before").tag(1440)
                    }
                }
                .silkRows()
                Section { TextField("Notes", text: $notes, axis: .vertical).lineLimit(3...) }
                .silkRows()
                if let error { Section { Text(error).foregroundStyle(.red) }.silkRows() }
            }
            .silkBackground()
            .navigationTitle("New event")
            .navigationBarTitleDisplayMode(.inline)
            .onChange(of: start) { old, new in end = end.addingTimeInterval(new.timeIntervalSince(old)) }
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button { dismiss() } label: { Label("Close", systemImage: "xmark") }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button { Task { await save() } } label: {
                        if saving { ProgressView() } else { Label("Save", systemImage: "checkmark") }
                    }
                    .buttonStyle(.glassProminent)
                    .disabled(title.trimmingCharacters(in: .whitespaces).isEmpty || saving)
                }
            }
            .onAppear {
                let cal = Calendar.current
                let hour = cal.isDateInToday(day) ? cal.component(.hour, from: .now) + 1 : 9
                start = cal.date(bySettingHour: min(hour, 23), minute: 0, second: 0, of: day) ?? day
                end = start.addingTimeInterval(3600)
                calendar = store.calendars.first(where: \.default)?.url ?? store.calendars.first?.url ?? ""
            }
        }
    }

    private func save() async {
        saving = true
        defer { saving = false }
        var body: [String: Any] = ["calendar": calendar, "title": title, "all_day": allDay, "location": location,
                                   "notes": notes, "alert": allDay ? 0 : alert]
        if allDay {
            body["start_date"] = CalendarStore.dayKey(start)
            body["end_date"] = CalendarStore.dayKey(max(end, start))
        } else {
            body["start"] = start.timeIntervalSince1970
            body["end"] = max(end, start.addingTimeInterval(300)).timeIntervalSince1970
        }
        do {
            try await API.send("POST", "api/calendar/view/events", body)
            saved()
            dismiss()
        } catch {
            withAnimation(.smooth) { self.error = error.localizedDescription }
        }
    }
}

extension Color {
    init?(hex: String) {
        var s = hex.trimmingCharacters(in: .whitespaces)
        if s.hasPrefix("#") { s.removeFirst() }
        guard s.count == 6, let v = UInt32(s, radix: 16) else { return nil }
        self.init(red: Double((v >> 16) & 0xFF) / 255, green: Double((v >> 8) & 0xFF) / 255, blue: Double(v & 0xFF) / 255)
    }
}
