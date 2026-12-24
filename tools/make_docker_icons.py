"""Icons for MailHub's containers in Unraid's Docker tab (server/icons/*.png), drawn without packages.

The MailHub envelope with a badge per container: Spam = green shield, Bridge = orange link. The test containers are
purple: MailHub-Test (and the test bridge and Thunderbird) = flask, TestMail = @, TestCal = calendar page.
Unraid loads them from the public repo (raw.githubusercontent.com/Fettucciny/MailHub/main/server/icons/).
"""
import os

import make_icons as mi

GREEN, ORANGE, WHITE = (35, 165, 90), (230, 126, 34), (255, 255, 255)
PURPLE, DARK = (124, 77, 196), (62, 33, 112)  # test containers
BX, BY, BR = 0.74, 0.74, 0.24  # badge centre and radius (bottom right)


def shield(x, y):
    # a shield inside the badge: flat top, pointed bottom, with a white tick
    u, v = (x - BX) / BR, (y - BY) / BR
    inside = -0.55 <= u <= 0.55 and -0.6 <= v <= 0.75 and (v < 0.1 or abs(u) <= 0.55 * (0.75 - v) / 0.65)
    if not inside:
        return GREEN
    tick = mi.dist_seg(u, v, -0.28, 0.05, -0.05, 0.3) < 0.11 or mi.dist_seg(u, v, -0.05, 0.3, 0.32, -0.22) < 0.11
    return GREEN if tick else WHITE


def link(x, y):
    # two interlocking rounded links
    u, v = (x - BX) / BR, (y - BY) / BR

    def ring(cu, cv):
        return abs(mi.dist_seg(u, v, cu - 0.18, cv + 0.18, cu + 0.18, cv - 0.18) - 0.2) < 0.08
    return WHITE if ring(-0.2, 0.2) or ring(0.2, -0.2) else ORANGE


def flask(x, y):
    # a conical flask, half full
    u, v = (x - BX) / BR, (y - BY) / BR
    half = 0.15 if v < -0.15 else 0.15 + (v + 0.15) * 0.62   # half width of the glass at this height
    if -0.62 <= v <= -0.48 and abs(u) <= 0.27:
        return WHITE   # rim
    if -0.62 <= v <= 0.58 and abs(u) <= half:
        glass = abs(u) > half - 0.1 or v > 0.47
        return WHITE if glass or v > 0.12 else DARK
    return DARK


def at_sign(x, y):
    u, v = (x - BX) / BR, (y - BY) / BR
    r = (u * u + v * v) ** 0.5
    inner = abs(r - 0.22) < 0.075
    stem = abs(u - 0.29) < 0.07 and -0.26 <= v <= 0.2
    tail = v > 0 and abs(((u - 0.44) ** 2 + (v - 0.17) ** 2) ** 0.5 - 0.15) < 0.07
    outer = abs(r - 0.59) < 0.075 and not (u > 0.1 and v > 0.17)
    return WHITE if inner or stem or tail or outer else DARK


def calendar(x, y):
    u, v = (x - BX) / BR, (y - BY) / BR
    if abs(abs(u) - 0.27) < 0.07 and -0.66 <= v <= -0.4:
        return WHITE   # rings
    if not (abs(u) <= 0.55 and -0.52 <= v <= 0.55):
        return DARK
    if -0.24 <= v <= -0.12:
        return DARK    # line under the header
    dot = any(abs(u - cu) < 0.09 and abs(v - cv) < 0.09 for cu in (-0.3, 0, 0.3) for cv in (0.07, 0.34))
    return DARK if dot else WHITE


def with_badge(badge):
    def color(x, y, full_bleed):
        d = ((x - BX) ** 2 + (y - BY) ** 2) ** 0.5
        if d <= BR:
            return badge(x, y)
        if d <= BR + 0.035:
            return WHITE  # ring that separates the badge from the envelope
        return base(x, y, full_bleed)
    return color


base = mi.color

if __name__ == "__main__":
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server", "icons")
    mi.png(256, os.path.join(out, "mailhub.png"))
    mi.color = with_badge(shield)
    mi.png(256, os.path.join(out, "mailhub-spam.png"))
    mi.color = with_badge(link)
    mi.png(256, os.path.join(out, "mailhub-bridge.png"))
    mi.BLUE = PURPLE
    for name, badge in (("test", flask), ("testmail", at_sign), ("testcal", calendar)):
        mi.color = with_badge(badge)
        mi.png(256, os.path.join(out, f"mailhub-{name}.png"))
    print("docker icons written to", out)
