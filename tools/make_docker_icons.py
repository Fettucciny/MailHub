"""Icons for MailHub's containers in Unraid's Docker tab (server/icons/*.png), drawn without packages.

The MailHub envelope with a badge per container: Spam = green shield, Bridge = orange link.
Unraid loads them from the public repo (raw.githubusercontent.com/Fettucciny/MailHub/main/server/icons/).
"""
import os

import make_icons as mi

GREEN, ORANGE, WHITE = (35, 165, 90), (230, 126, 34), (255, 255, 255)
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
    print("docker icons written to", out)
