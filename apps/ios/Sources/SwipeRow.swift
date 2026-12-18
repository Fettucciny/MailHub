import SwiftUI
import UIKit

/// One action a row reveals when swiped.
struct SwipeAction {
    let label: String
    let icon: String
    let color: Color
    let run: () -> Void
}

/// A row that swipes on its own, unlike `swipeActions`: several rows can be swiped at once with several
/// fingers, a long swipe (past `fullDistance` points, the same on every screen) runs the action on release, and a short one
/// leaves the button showing. Vertical drags go to the scroll view. The action's colour fills only the uncovered
/// part, so the row itself may be see-through.
struct SwipeRow<Content: View>: View {
    var leading: SwipeAction?
    var trailing: SwipeAction?
    var fullDistance: CGFloat
    var onTap: (() -> Void)?
    var content: Content

    init(leading: SwipeAction? = nil, trailing: SwipeAction? = nil,
         fullDistance: CGFloat = 175, onTap: (() -> Void)? = nil, @ViewBuilder content: () -> Content) {
        self.leading = leading
        self.trailing = trailing
        self.fullDistance = fullDistance
        self.onTap = onTap
        self.content = content()
    }

    static var buttonWidth: CGFloat { 92 }

    @State private var offset: CGFloat = 0
    @State private var rest: CGFloat = 0          // 0, or ±buttonWidth while a button is showing
    @State private var armed = false
    @State private var width: CGFloat = 360

    var body: some View {
        ZStack {
            actionBackground
            content
                .contentShape(Rectangle())
                .offset(x: offset)
                .onTapGesture { if rest != 0 { settle(0) } else { onTap?() } }
        }
        .clipped()
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { width = $0 }
        .gesture(HorizontalPan(changed: dragged, ended: released))
    }

    @ViewBuilder private var actionBackground: some View {
        if let a = offset > 0 ? leading : offset < 0 ? trailing : nil {
            let toRight = offset > 0
            HStack(spacing: 0) {
                if !toRight { Spacer(minLength: 0) }
                button(a, toRight: toRight, width: abs(offset), full: armed)
                if toRight { Spacer(minLength: 0) }
            }
            .animation(.spring(duration: 0.25), value: armed)
        }
    }

    private func button(_ a: SwipeAction, toRight: Bool, width w: CGFloat, full: Bool) -> some View {
        Button { run(a, toRight: toRight) } label: {
            VStack(spacing: 4) {
                Image(systemName: a.icon).font(.title3.weight(.semibold))
                    .scaleEffect(full ? 1.2 : 1)
                Text(a.label).font(.caption.weight(.semibold)).lineLimit(1)
            }
            .foregroundStyle(.white)
            .frame(width: max(Self.buttonWidth, w), alignment: .center)
            .frame(width: w, alignment: toRight ? .leading : .trailing)
            .frame(maxHeight: .infinity)
            .background(a.color)
            .clipped()
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func dragged(_ t: CGFloat) {
        var x = rest + t
        if x > 0 && leading == nil { x = 0 }
        if x < 0 && trailing == nil { x = 0 }
        if abs(x) > width { x = (x > 0 ? 1 : -1) * (width + (abs(x) - width) * 0.2) }   // rubber band
        offset = x
        let nowArmed = abs(x) > max(fullDistance, Self.buttonWidth + 24)
        if nowArmed != armed {
            armed = nowArmed
            UIImpactFeedbackGenerator(style: nowArmed ? .medium : .light).impactOccurred()
        }
    }

    private func released(_ t: CGFloat, _ velocity: CGFloat) {
        let x = offset
        let fling = abs(velocity) > 1400 && abs(x) > Self.buttonWidth * 0.6 && (velocity > 0) == (x > 0)
        if armed || fling, let a = x > 0 ? leading : trailing {
            run(a, toRight: x > 0)
        } else if abs(x) > Self.buttonWidth * 0.6 {
            settle(x > 0 ? Self.buttonWidth : -Self.buttonWidth)
        } else {
            settle(0)
        }
        armed = false
    }

    private func settle(_ x: CGFloat) {
        rest = x
        withAnimation(.spring(duration: 0.3)) { offset = x }
    }

    /// Slides the row out of the way, runs the action, then brings it back (the list updates the row).
    private func run(_ a: SwipeAction, toRight: Bool) {
        rest = 0
        armed = false
        withAnimation(.easeOut(duration: 0.18)) { offset = toRight ? width : -width }
        a.run()
        Task {
            try? await Task.sleep(for: .milliseconds(260))
            withAnimation(.spring(duration: 0.3)) { offset = 0 }
        }
    }
}

/// A horizontal pan that starts only when the finger moves more sideways than up or down (so the list still
/// scrolls), and runs alongside the same pan on other rows (several fingers, several rows).
struct HorizontalPan: UIGestureRecognizerRepresentable {
    var changed: (CGFloat) -> Void
    var ended: (CGFloat, CGFloat) -> Void

    func makeCoordinator(converter: CoordinateSpaceConverter) -> Coordinator { Coordinator() }

    func makeUIGestureRecognizer(context: Context) -> UIPanGestureRecognizer {
        let g = UIPanGestureRecognizer()
        g.maximumNumberOfTouches = 1
        g.delegate = context.coordinator
        return g
    }

    func handleUIGestureRecognizerAction(_ g: UIPanGestureRecognizer, context: Context) {
        let t = g.translation(in: g.view).x
        switch g.state {
        case .began, .changed: changed(t)
        case .ended, .cancelled, .failed: ended(t, g.velocity(in: g.view).x)
        default: break
        }
    }

    final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        func gestureRecognizerShouldBegin(_ g: UIGestureRecognizer) -> Bool {
            guard let p = g as? UIPanGestureRecognizer else { return true }
            let v = p.velocity(in: p.view)
            return abs(v.x) > abs(v.y) * 1.2
        }

        func gestureRecognizer(_ g: UIGestureRecognizer,
                               shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool {
            other.delegate is Coordinator   // other rows' swipes, not the scroll view
        }
    }
}
