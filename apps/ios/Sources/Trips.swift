import SwiftUI

// Flights, trains, hotels and bookings found in mail, as trips. Every time is on the clock of the place it happens in.

/// A date and time as the clock on the wall there shows them.
struct WallTime: Codable, Hashable {
    let date: String   // 2027-01-21
    let time: String   // 13:05
    let zone: String?

    /// The same clock reading as a Date in the phone's time zone, only for formatting.
    private var asLocal: Date? { WallTime.parser.date(from: "\(date) \(time)") }
    private static let parser: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "yyyy-MM-dd HH:mm"
        return f
    }()
    private static func style(_ template: String) -> DateFormatter {
        let f = DateFormatter()
        f.timeZone = TimeZone(identifier: "UTC")
        f.setLocalizedDateFormatFromTemplate(template)
        return f
    }
    private static let clockStyle = style("jmm")
    private static let dayStyle = style("EEEEMMMMd")
    private static let shortStyle = style("MMMd")
    private static let weekdayStyle = style("EEEMMMd")

    var clock: String { asLocal.map(Self.clockStyle.string(from:)) ?? time }
    var day: String { asLocal.map(Self.dayStyle.string(from:)) ?? date }
    var shortDay: String { asLocal.map(Self.shortStyle.string(from:)) ?? date }
    var weekday: String { asLocal.map(Self.weekdayStyle.string(from:)) ?? date }

    /// "+1" when this is the day after `start`'s, on their own calendars.
    func plusDays(from start: WallTime) -> String {
        guard let a = Self.parser.date(from: start.date + " 00:00"), let b = Self.parser.date(from: date + " 00:00") else { return "" }
        let n = Int((b.timeIntervalSince(a) / 86400).rounded())
        return n == 0 ? "" : n > 0 ? "+\(n)" : "\(n)"
    }

    static func day(_ iso: String) -> WallTime { WallTime(date: iso, time: "12:00", zone: nil) }
}

/// A flight's times on the clocks of its two airports (in calendar events).
struct FlightTimes: Codable, Hashable {
    let from: String
    let to: String
    let departs: WallTime?
    let arrives: WallTime?
    let terminal: String?
    let arrivalTerminal: String?

    /// "1:00 PM ORD → 6:10 PM +1 HKG"
    var line: String {
        guard let departs, let arrives else { return "\(from) → \(to)" }
        let plus = arrives.plusDays(from: departs)
        return "\(departs.clock) \(from) → \(arrives.clock)\(plus.isEmpty ? "" : " " + plus) \(to)"
    }
}

struct TripItem: Codable, Identifiable, Hashable {
    let id: Int
    let messageId: Int?
    let kind: String
    let title: String
    let allDay: Bool
    let start: Double
    let end: Double?
    let starts: WallTime
    let ends: WallTime?
    let location: String
    let code: String
    let from: String?
    let to: String?
    let fromCity: String?
    let toCity: String?
    let seat: String?
    let terminal: String?
    let arrivalTerminal: String?
    let gate: String?
    let confirmation: String?
    let changed: Bool
    let endKnown: Bool
    let layover: Int?

    var symbol: String {
        switch kind {
        case "flight": "airplane"
        case "hotel": "bed.double.fill"
        case "train": "tram.fill"
        case "bus": "bus.fill"
        default: "calendar"
        }
    }

    var details: String {
        var out: [String] = []
        if !code.isEmpty { out.append(code) }
        if let terminal { out.append("Terminal \(terminal)") }
        if let gate { out.append("Gate \(gate)") }
        if let seat { out.append("Seat \(seat)") }
        if kind == "flight" {
            if endKnown, let end { out.append(TripItem.length(Int((end - start) / 60))) }
        } else if !location.isEmpty {
            out.append(location)
        }
        return out.joined(separator: " · ")
    }

    var when: String {
        if kind == "hotel" {
            let out = ends.map { $0.shortDay + (allDay ? "" : ", " + $0.clock) } ?? ""
            return allDay ? "Until \(out)" : "Check-in \(starts.clock), check-out \(out)"
        }
        if allDay { return "All day" }
        return starts.clock + (ends.map { " – " + $0.clock } ?? "")
    }

    static func length(_ minutes: Int) -> String {
        let h = minutes / 60, m = minutes % 60
        return [h > 0 ? "\(h) h" : nil, m > 0 ? "\(m) min" : nil].compactMap { $0 }.joined(separator: " ")
    }
}

struct Trip: Codable, Identifiable, Hashable {
    let id: Int
    let title: String
    let past: Bool
    let firstDay: String
    let lastDay: String
    let items: [TripItem]

    var dates: String {
        let a = WallTime.day(firstDay).shortDay
        return firstDay == lastDay ? a : a + " – " + WallTime.day(lastDay).shortDay
    }
}

struct TripPage: Codable { let trips: [Trip] }

struct TripsView: View {
    @EnvironmentObject var model: AppModel
    @State private var trips: [Trip] = []
    @State private var loaded = false
    @State private var error: String?

    var body: some View {
        List {
            ForEach(trips.filter { !$0.past }) { section($0) }
            ForEach(trips.filter(\.past)) { section($0) }
            if let error { Text(error).foregroundStyle(.red).listRowBackground(Theme.row) }
        }
        .listStyle(.insetGrouped)
        .silkBackground()
        .overlay {
            if !loaded {
                ProgressView()
            } else if trips.isEmpty && error == nil {
                ContentUnavailableView("No trips", systemImage: "airplane",
                                       description: Text("Flights, trains and hotels from your mail show up here."))
            }
        }
        .task(id: model.calendarVersion) { await load() }
        .refreshable { await load() }
    }

    private func section(_ t: Trip) -> some View {
        Section {
            ForEach(t.items) { i in
                VStack(alignment: .leading, spacing: 8) {
                    if isFirstOfDay(i, in: t) {
                        Text(i.starts.day).font(.footnote.weight(.semibold)).foregroundStyle(Theme.gold)
                    }
                    if let wait = i.layover {
                        Label("\(TripItem.length(wait)) in \(i.fromCity ?? i.from ?? "")", systemImage: "hourglass")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    Button {
                        if let m = i.messageId { model.openFromNotification(m) }
                    } label: {
                        TripItemRow(item: i)
                    }
                    .buttonStyle(.plain)
                }
                .contextMenu {
                    if let c = i.confirmation {
                        Button { UIPasteboard.general.string = c } label: { Label("Copy \(c)", systemImage: "doc.on.doc") }
                    }
                }
                .listRowBackground(Theme.row)
            }
        } header: {
            HStack(alignment: .firstTextBaseline) {
                Text(t.title).font(.title3.bold()).foregroundStyle(t.past ? .secondary : .primary)
                Spacer()
                Text(t.dates).font(.subheadline).foregroundStyle(.secondary)
            }
            .textCase(nil)
        }
    }

    private func isFirstOfDay(_ i: TripItem, in t: Trip) -> Bool {
        guard let n = t.items.firstIndex(of: i) else { return true }
        return n == 0 || t.items[n - 1].starts.date != i.starts.date
    }

    private func load() async {
        do {
            let page = try await API.get("api/trips", as: TripPage.self)
            withAnimation(.smooth) {
                trips = page.trips
                error = nil
            }
        } catch {
            if !Task.isCancelled { self.error = error.localizedDescription }
        }
        loaded = true
    }
}

struct TripItemRow: View {
    let item: TripItem

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: item.symbol).foregroundStyle(.secondary).frame(width: 24).padding(.top, 3)
            VStack(alignment: .leading, spacing: 4) {
                if item.kind == "flight", item.from != nil {
                    HStack(alignment: .top, spacing: 12) {
                        place(item.fromCity, item.from, item.starts.clock, "", nil)
                        Image(systemName: "arrow.right").font(.footnote).foregroundStyle(.secondary).padding(.top, 5)
                        place(item.toCity, item.to, item.endKnown ? item.ends?.clock ?? "–" : "–",
                              item.endKnown ? item.ends?.plusDays(from: item.starts) ?? "" : "", item.arrivalTerminal)
                    }
                } else {
                    Text(item.title).font(.body.weight(.medium))
                    Text(item.when).font(.subheadline)
                }
                if !item.details.isEmpty { Text(item.details).font(.footnote).foregroundStyle(.secondary) }
                HStack(spacing: 10) {
                    if let c = item.confirmation {
                        Text(c).font(.footnote.monospaced().weight(.semibold)).foregroundStyle(Theme.ivory)
                            .padding(.horizontal, 8).padding(.vertical, 3)
                            .background(Theme.rowStrong, in: .capsule)
                    }
                    if item.changed { Text("Changed").font(.footnote).foregroundStyle(.orange) }
                }
            }
            Spacer(minLength: 0)
        }
        .contentShape(Rectangle())
    }

    private func place(_ city: String?, _ code: String?, _ time: String, _ plus: String, _ terminal: String?) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            HStack(alignment: .top, spacing: 3) {
                Text(time).font(.headline)
                if !plus.isEmpty { Text(plus).font(.caption2.bold()).foregroundStyle(Theme.gold) }
            }
            Text(city ?? code ?? "").font(.subheadline)
            Text([city == nil ? nil : code, terminal.map { "Terminal \($0)" }].compactMap { $0 }.joined(separator: " · "))
                .font(.caption).foregroundStyle(.secondary)
        }
    }
}
