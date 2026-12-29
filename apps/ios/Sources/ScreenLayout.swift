import SwiftUI

/// Which kind of screen the app is on, to notice the iPhone Duo being unfolded.
///
/// The Duo's outer screen is 466 × 678 pt; its inner screen 669 × 951 pt as rendered (about 626 × 890 from the panel's
/// pixels; sources differ). Flat iPhones are at most 440 pt on their short side (Pro Max), so a phone window with a
/// short side of 560 or more is the inner screen. The Duo reports the phone idiom on both screens; an iPad never counts.
/// The layout itself needs no switch: the system moves the tab bar and toolbar into the inner screen's reserved bar.
enum ScreenKind: Equatable {
    case phone       // flat iPhones and the Duo's outer screen
    case foldInner   // the Duo's inner screen

    static let innerShortSide: CGFloat = 560

    static func of(_ size: CGSize) -> ScreenKind {
        guard UIDevice.current.userInterfaceIdiom == .phone, size.width > 0, size.height > 0 else { return .phone }
        return min(size.width, size.height) >= innerShortSide ? .foldInner : .phone
    }
}

// ------------------------------------------------------------------ unfold animation
// Each time the phone is unfolded the page opens out from the middle (0.94 → 1 with a soft spring) and a light runs
// from the crease (whichever way the phone is held) to both edges, while the system moves the tabs into the reserved
// bar. Off with Reduce Motion.

extension View {
    func unfoldEffect(trigger: Int, enabled: Bool) -> some View {
        modifier(UnfoldEffect(trigger: trigger, enabled: enabled))
    }
}

struct UnfoldEffect: ViewModifier {
    let trigger: Int
    let enabled: Bool

    func body(content: Content) -> some View {
        content
            .keyframeAnimator(initialValue: CGFloat(1), trigger: trigger) { view, scale in
                view.scaleEffect(enabled ? scale : 1, anchor: .center)
            } keyframes: { _ in
                KeyframeTrack {
                    MoveKeyframe(0.94)
                    SpringKeyframe(1, duration: 0.55, spring: .init(duration: 0.55, bounce: 0.16))
                }
            }
            .overlay { if enabled { CreaseLight(trigger: trigger) } }
    }
}

/// A soft light along the crease that widens to both edges and fades, each time `trigger` changes. The crease runs
/// along the inner screen's short side: up and down when the phone is held sideways, across when it's upright.
struct CreaseLight: View {
    let trigger: Int

    var body: some View {
        GeometryReader { geo in
            let sideways = geo.size.width > geo.size.height
            LinearGradient(colors: [.clear, Theme.ivory.opacity(0.28), Theme.gold.opacity(0.18), .clear],
                           startPoint: sideways ? .leading : .top, endPoint: sideways ? .trailing : .bottom)
                .keyframeAnimator(initialValue: CGFloat(1), trigger: trigger) { light, t in
                    light
                        .scaleEffect(x: sideways ? max(0.02, t) : 1, y: sideways ? 1 : max(0.02, t), anchor: .center)
                        .opacity(Double(1 - t))
                } keyframes: { _ in
                    KeyframeTrack {
                        MoveKeyframe(0)
                        CubicKeyframe(1, duration: 0.8)
                    }
                }
        }
        .ignoresSafeArea()
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}
