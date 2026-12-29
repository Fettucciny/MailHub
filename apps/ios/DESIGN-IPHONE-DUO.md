# MailHub for iPhone: design rules for the iPhone Duo

The user's iPhone is an iPhone Duo (a foldable), so the app has to look right on both of its screens and while
switching between them. Follow these rules in every change to `apps/ios`. Decided with the user on 2026-12-16.

## The screens

| Screen | Size (points) | Layout |
|---|---|---|
| Flat iPhones | at most 440 on the short side (Pro Max 440 × 956) | the normal iPhone layout |
| Duo, folded: **outer screen** (5.4") | 466 × 678 | **exactly like a flat iPhone**: Liquid Glass tab bar at the bottom, toolbars at the top |
| Duo, unfolded: **inner screen** (7.6") | 669 × 951 as rendered (626 × 890 from the panel's pixels; sources differ) | the same app, with every menu item in the **reserved bar on the right edge, below the camera** |

- Tell the inner screen from the others by the window's size (`ScreenKind` in `Sources/ScreenLayout.swift`: short
  side ≥ 560 pt on a phone). Never by the phone's model, orientation or `userInterfaceIdiom` alone: the Duo
  reports the phone idiom on both screens, and the same phone moves the app between them when it folds.
- Don't hard-code the inner screen's size, the bar's width or the camera's position. Use safe areas, size
  classes and, for custom overlays, `reservedRegions(kind:)`.

## Rule 1: every menu item goes to the reserved bar

On the inner screen, the system (iOS 27.1 SDK and later) moves a standard `TabView`'s tabs and every toolbar item
of a `NavigationStack` into the bar below the camera on the right. The app's job is to let it:

- **Menus are always standard:** tabs are `Tab` items in the one `TabView` in `MainTabs`; actions are
  `ToolbarItem` / `ToolbarItemGroup` / `Menu` in a `.toolbar`. **Never draw a bar, tab bar or row of action
  buttons by hand**: the system doesn't move those, so they'd stay at the top or bottom on the inner screen.
- **Every toolbar button is a `Label` with a title and an SF Symbol:** `Label("Archive", systemImage: "archivebox")`.
  Text-only buttons (`Button("Today")`) stay horizontal and never reach the bar; image-only ones
  (`Image(systemName:)`) have no name for the overflow menu or VoiceOver. A toolbar shows only the icon anyway.
- **Never opt out** (`.toolbarVerticalBehavior(.disabled)`), and don't fight the system's order: primary
  navigation (Back, Close, Mailboxes) comes first, then the page's actions, then the tabs.
- What may not fit the bar: a segmented `Picker` in `.principal` (Screening's "To review / All") stays at the top.
  Don't put actions in `.principal`.
- If the bar gets crowded, rank items with `.visibilityPriority` (the rest go to the overflow menu) rather than
  removing them; `.topBarPinnedTrailing` never overflows.
- Buttons inside the page's content (Undo in the undo bar, "Cc" in a new mail, "Open Settings") aren't menu items
  and stay where they are.

## Rule 2: the outer screen is a flat iPhone

Nothing Duo-specific happens on the outer screen: the Liquid Glass tab bar at the bottom (it shrinks while you
scroll down), toolbars at the top and bottom as on any iPhone. A screen with its own bottom toolbar (an open
mail) hides the tab bar the whole time it's open, scrolled or not, as Apple Mail does; the tab bar comes back
only on the list. Both the open page and the page under it in the stack must ask for `.hidden`
(`.toolbar(..., for: .tabBar)`): the list's own "visible" otherwise wins when the mail is scrolled to the top, and
the floating tab bar covers the mail's buttons (it did, until 2026-12-16).

Every pushed page goes back with the system's swipe from the left edge, with Apple's own animation, on both
screens. Never hide the back button or the navigation bar of a pushed page (that turns the swipe off), and never
put a gesture of our own on the left edge of one. A UIKit view inside a page (the mail's web view) must let the
system's swipe go first: see `MailWebView.yieldToBackSwipe`. Test a change at 393 pt wide (a regular iPhone) and
at 466 × 678 pt.

## Rule 3: keep content clear of the bar, the camera and the fold

- Interactive content respects the safe area. Only backgrounds (the silk) use `.ignoresSafeArea()`, so they run
  under the bar's glass.
- Floating overlays you add yourself (the Undo bar, the mailbox sidebar, toasts) are placed inside the safe area,
  never at a fixed distance from the screen edge, so the bar doesn't cover them on the inner screen.
- Never put a control under the camera punch-out. Text and controls avoid the fold: on a half-open phone it is an
  active `.division` region (`reservedRegions(kind: .division)`), 40 pt wide with 20 pt margins.

## Rule 4: folding and unfolding keep your place

- The view tree stays the same on every screen (one `TabView`, no separate "inner" layout), so SwiftUI keeps each
  tab's state when the size changes. Don't switch to a different view tree by screen size.
- Navigation state the user would hate to lose lives in `AppModel` (the Mail tab's `mailbox` and `mailPath`), so an
  open mail stays open even if a view is rebuilt.
- Sheets (a new mail, a new event) stay open across a fold; their toolbars follow Rule 1 too.

## Rule 5: the unfold animation

- When the phone is unfolded while MailHub is open (`unfoldEffect` in `ScreenLayout.swift`): the page opens out from
  the middle (scale 0.94 → 1, spring 0.55 s, bounce 0.16) and a soft ivory-and-gold light runs from the crease to
  both edges and fades (0.8 s). The light follows the crease, which runs along the short side: up and down when the
  phone is held sideways, across when it's upright. The system animates the buttons into the bar at the same time; don't add a second
  animation for them.
- Folding needs no effect of ours: the system moves the bars back.
- Reduce Motion: no scale, no light.
- Not at launch, and not on rotation: only a real change from the outer to the inner screen counts. Measure the whole
  window (`.ignoresSafeArea()`): without the bars or the keyboard the inner screen's short side falls under 560.

## Rule 6: the look

- Liquid Glass from the system (tab bar, toolbars, `.glassEffect` for the few custom controls), on the app's silk
  (`Theme`: oxblood → plum → indigo, the seal's red for the selected tab and accents, ivory text). Always dark.
- Touch targets at least 44 × 44 pt. Text in the inner screen's wider rows keeps the iPhone's type sizes; use the
  extra room for more of each line, not bigger text.

## Checking

- The app's code compiles only in the `ios` workflow (no Mac here); every push under `apps/ios` builds and sends
  it to TestFlight. The workflow must use Xcode 27.1 or later (the vertical bar needs the 27.1 SDK; 2026-12-16:
  build 27B52).
- Mock-ups of both screens and the unfold animation: the private Design canvas "MailHub on iPhone Duo: unfold
  preview" (claude.ai artifact). Update it with any change to these layouts.
- The API details behind Rule 1 come from third-party write-ups and a sample project, not Apple's pages
  (github.com/artemnovichkov/iPhone-Duo-by-Examples, heynavid.com/duo/developers). They say the inner screen shows
  the vertical bar when held sideways; check on the phone and correct this file when the real behaviour is known.
