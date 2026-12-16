import SwiftUI

/// Which kind of screen the app is on, for the tab layout.
///
/// The iPhone Duo folds: its outer screen (5.4", 1398 × 2034 px, 466 × 678 pt) is laid out like any iPhone, with the
/// Liquid Glass tab bar; its inner screen (7.6", 1878 × 2670 px, about 626–670 pt on the short side) gets the tabs as
/// a side bar on the right instead (the user's choice, 2026-12-16).
/// Told apart by the window's size, not the phone's model: the same phone moves the app between its two screens
/// when it's folded or unfolded. Flat iPhones are at most 440 pt on their short side (Pro Max), so 560 leaves room
/// both ways; an iPad never counts (it isn't a phone).
enum ScreenKind: Equatable {
    case phone       // flat iPhones and the Duo's outer screen: the tab bar at the bottom
    case foldInner   // the Duo's inner screen: the side bar on the right

    static let innerShortSide: CGFloat = 560

    static func of(_ size: CGSize) -> ScreenKind {
        guard UIDevice.current.userInterfaceIdiom == .phone, size.width > 0, size.height > 0 else { return .phone }
        return min(size.width, size.height) >= innerShortSide ? .foldInner : .phone
    }
}

/// The four tabs as one list, for the side bar.
struct TabItem: Identifiable {
    let tab: AppTab
    let title: String
    let icon: String
    var id: AppTab { tab }

    static let all = [
        TabItem(tab: .mail, title: "Mail", icon: "envelope"),
        TabItem(tab: .calendar, title: "Calendar", icon: "calendar"),
        TabItem(tab: .screening, title: "Screening", icon: "checkmark.shield"),
        TabItem(tab: .settings, title: "Settings", icon: "gearshape"),
    ]
}

/// The tabs on the Duo's inner screen: the pages fill the screen and the tabs sit in a Liquid Glass bar on the
/// right. All four pages stay alive (as in a TabView), so switching keeps each one's place.
struct SideBarTabs: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        ZStack {
            page(.mail) { MailRoot() }
            page(.calendar) { CalendarRoot() }
            page(.screening) { ScreeningView() }
            page(.settings) { SettingsView() }
        }
        // the pages keep clear of the bar; their silk backgrounds still run under its glass
        .safeAreaInset(edge: .trailing, spacing: 0) { SideBar() }
    }

    @ViewBuilder
    private func page<V: View>(_ tab: AppTab, @ViewBuilder _ content: () -> V) -> some View {
        let shown = model.tab == tab
        content()
            .opacity(shown ? 1 : 0)
            .allowsHitTesting(shown)
            .accessibilityHidden(!shown)
    }
}

struct SideBar: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        GlassEffectContainer {
            VStack(spacing: 4) {
                ForEach(TabItem.all) { item in
                    button(item)
                }
            }
            .padding(6)
            .glassEffect(.regular, in: .rect(cornerRadius: 28))
        }
        .padding(.leading, 6)
        .padding(.trailing, 8)
        .frame(maxHeight: .infinity)
    }

    private func button(_ item: TabItem) -> some View {
        let selected = model.tab == item.tab
        let waiting: String = item.tab == .screening && model.screeningOpen > 0 ? "\(model.screeningOpen) to review" : ""
        return Button {
            withAnimation(.smooth(duration: 0.25)) { model.tab = item.tab }
        } label: {
            VStack(spacing: 3) {
                Image(systemName: item.icon)
                    .font(.system(size: 20, weight: .medium))
                    .symbolVariant(selected ? .fill : .none)
                    .overlay(alignment: .topTrailing) {
                        if item.tab == .screening && model.screeningOpen > 0 {
                            Text("\(model.screeningOpen)")
                                .font(.caption2.weight(.bold).monospacedDigit())
                                .foregroundStyle(.white)
                                .padding(.horizontal, 5)
                                .frame(minWidth: 17, minHeight: 17)
                                .background(Theme.seal, in: .capsule)
                                .offset(x: 11, y: -7)
                        }
                    }
                Text(item.title)
                    .font(.caption2.weight(.medium))
                    .lineLimit(1)
                    .minimumScaleFactor(0.75)
            }
            .frame(width: 66, height: 58)
            .foregroundStyle(selected ? Theme.seal : Theme.ivory.opacity(0.75))
            .background {
                if selected { RoundedRectangle(cornerRadius: 22).fill(.white.opacity(0.12)) }
            }
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(item.title)
        .accessibilityValue(waiting)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}
