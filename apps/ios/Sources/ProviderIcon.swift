import SwiftUI

/// The mail provider's mark beside each inbox, drawn in code (no image files): Gmail's coloured M,
/// Outlook's blue tile, the University of Illinois Block I, else an envelope.
struct ProviderIcon: View {
    let provider: Provider
    var size: CGFloat = 24

    var body: some View {
        Group {
            switch provider {
            case .gmail: GmailMark()
            case .outlook: OutlookMark()
            case .illinois: IllinoisMark()
            case .other:
                Image(systemName: "envelope.fill")
                    .resizable().scaledToFit()
                    .padding(size * 0.2)
                    .foregroundStyle(.white)
                    .background(Circle().fill(Color.gray.gradient))
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

private struct GmailMark: View {
    var body: some View {
        Canvas { ctx, size in
            let w = size.width, h = size.height
            let top = h * 0.18, bottom = h * 0.84, post = w * 0.2
            let blue = Color(red: 0.26, green: 0.52, blue: 0.96)
            let green = Color(red: 0.20, green: 0.66, blue: 0.33)
            let red = Color(red: 0.92, green: 0.26, blue: 0.21)
            let yellow = Color(red: 0.98, green: 0.74, blue: 0.02)
            let darkRed = Color(red: 0.77, green: 0.13, blue: 0.12)
            // posts
            ctx.fill(Path(roundedRect: CGRect(x: 0, y: top, width: post, height: bottom - top),
                          cornerRadii: .init(topLeading: post * 0.5, bottomLeading: post * 0.3)), with: .color(blue))
            ctx.fill(Path(roundedRect: CGRect(x: w - post, y: top, width: post, height: bottom - top),
                          cornerRadii: .init(bottomTrailing: post * 0.3, topTrailing: post * 0.5)), with: .color(green))
            // the V of the envelope
            var v = Path()
            v.move(to: CGPoint(x: post * 0.15, y: top + post * 0.1))
            v.addLine(to: CGPoint(x: w / 2, y: h * 0.56))
            v.addLine(to: CGPoint(x: w - post * 0.15, y: top + post * 0.1))
            ctx.stroke(v, with: .color(red), style: StrokeStyle(lineWidth: post, lineCap: .round, lineJoin: .round))
            // corners
            var tl = Path()
            tl.move(to: CGPoint(x: post * 0.15, y: top + post * 0.1))
            tl.addLine(to: CGPoint(x: post, y: top + post * 0.75))
            ctx.stroke(tl, with: .color(darkRed), style: StrokeStyle(lineWidth: post, lineCap: .round))
            var tr = Path()
            tr.move(to: CGPoint(x: w - post * 0.15, y: top + post * 0.1))
            tr.addLine(to: CGPoint(x: w - post, y: top + post * 0.75))
            ctx.stroke(tr, with: .color(yellow), style: StrokeStyle(lineWidth: post, lineCap: .round))
        }
    }
}

private struct OutlookMark: View {
    var body: some View {
        GeometryReader { g in
            let s = g.size.width
            ZStack(alignment: .leading) {
                RoundedRectangle(cornerRadius: s * 0.18)
                    .fill(LinearGradient(colors: [Color(red: 0.16, green: 0.66, blue: 0.92),
                                                  Color(red: 0.01, green: 0.39, blue: 0.72)],
                                         startPoint: .topTrailing, endPoint: .bottomLeading))
                    .frame(width: s * 0.72, height: s * 0.78)
                    .offset(x: s * 0.28)
                Image(systemName: "envelope.fill")
                    .resizable().scaledToFit()
                    .foregroundStyle(.white.opacity(0.85))
                    .frame(width: s * 0.42)
                    .offset(x: s * 0.44)
                RoundedRectangle(cornerRadius: s * 0.12)
                    .fill(Color(red: 0.06, green: 0.36, blue: 0.70))
                    .frame(width: s * 0.56, height: s * 0.56)
                    .overlay(
                        Circle().stroke(.white, lineWidth: s * 0.08).padding(s * 0.12)
                    )
            }
            .frame(width: s, height: s)
        }
    }
}

/// The Block I: orange with a navy outline.
private struct IllinoisMark: View {
    var body: some View {
        GeometryReader { g in
            let s = g.size.width
            ZStack {
                BlockI().fill(Color(red: 0.075, green: 0.161, blue: 0.294))
                BlockI().fill(Color(red: 1.0, green: 0.373, blue: 0.020))
                    .scaleEffect(0.78)
            }
            .frame(width: s * 0.82, height: s)
            .frame(width: s, height: s)
        }
    }
}

private struct BlockI: Shape {
    func path(in r: CGRect) -> Path {
        let w = r.width, h = r.height
        let bar = h * 0.26, stem = w * 0.42
        var p = Path()
        p.move(to: CGPoint(x: r.minX, y: r.minY))
        p.addLine(to: CGPoint(x: r.maxX, y: r.minY))
        p.addLine(to: CGPoint(x: r.maxX, y: r.minY + bar))
        p.addLine(to: CGPoint(x: r.midX + stem / 2, y: r.minY + bar))
        p.addLine(to: CGPoint(x: r.midX + stem / 2, y: r.maxY - bar))
        p.addLine(to: CGPoint(x: r.maxX, y: r.maxY - bar))
        p.addLine(to: CGPoint(x: r.maxX, y: r.maxY))
        p.addLine(to: CGPoint(x: r.minX, y: r.maxY))
        p.addLine(to: CGPoint(x: r.minX, y: r.maxY - bar))
        p.addLine(to: CGPoint(x: r.midX - stem / 2, y: r.maxY - bar))
        p.addLine(to: CGPoint(x: r.midX - stem / 2, y: r.minY + bar))
        p.addLine(to: CGPoint(x: r.minX, y: r.minY + bar))
        p.closeSubpath()
        _ = w
        return p
    }
}
