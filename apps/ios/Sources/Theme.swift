import SwiftUI

/// The app's colours, taken from the icon: gambiered silk shading from oxblood through plum to indigo,
/// the seal's red as the accent, ivory for text on it. The app is always dark.
enum Theme {
    static let oxblood = Color(red: 0.176, green: 0.059, blue: 0.031)   // #2d0f08
    static let plum = Color(red: 0.125, green: 0.039, blue: 0.173)      // #200a2c
    static let indigo = Color(red: 0.047, green: 0.024, blue: 0.145)    // #0c0625
    static let seal = Color(red: 0.84, green: 0.25, blue: 0.21)         // the seal's red, lifted for dark screens
    static let ivory = Color(red: 0.984, green: 0.949, blue: 0.863)     // #fbf2dc
    static let gold = Color(red: 0.86, green: 0.68, blue: 0.40)
    /// List rows and cards: a lighter wash of plum over the silk.
    static let row = Color(red: 0.30, green: 0.16, blue: 0.34).opacity(0.38)
    /// `row` laid over the silk's plum, opaque: for rows that slide over something (swipe actions).
    static let rowOpaque = Color(red: 0.17, green: 0.075, blue: 0.21)
    static let rowStrong = Color(red: 0.34, green: 0.18, blue: 0.38).opacity(0.55)

    static let silk = LinearGradient(colors: [oxblood, plum, indigo], startPoint: UnitPoint(x: 0.3, y: 0),
                                     endPoint: UnitPoint(x: 0.7, y: 1))
}

/// The silk behind a screen. Lists and forms hide their own background so it shows through.
struct SilkBackground: ViewModifier {
    func body(content: Content) -> some View {
        content
            .scrollContentBackground(.hidden)
            .background(Theme.silk.ignoresSafeArea())
            .toolbarBackground(.hidden, for: .navigationBar)
    }
}

extension View {
    func silkBackground() -> some View { modifier(SilkBackground()) }
    /// Rows tinted with the silk's plum, for lists and forms on the silk.
    func silkRows() -> some View { listRowBackground(Theme.row) }
}
