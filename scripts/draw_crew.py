"""Draw the crew as SVG files. Run it again after changing a shape: python scripts/draw_crew.py

The files have named groups, so they can be dragged into Figma and edited there.
"""

from pathlib import Path

OUT = Path(__file__).parent.parent / "src" / "fixcrew" / "web" / "static" / "crew"
INK = "#13262b"
SKINS = {  # base, shadow, light
    "detective": ("#8fbf4d", "#6c9a37", "#b4da74"),
    "planner": ("#5fb878", "#3f9159", "#8ed6a0"),
    "coder": ("#a9c93f", "#83a127", "#cde46f"),
    "tester": ("#b9c7c9", "#8a9da1", "#e3ecec"),
    "critic": ("#7aa86a", "#58834b", "#a3cb94"),
    "guide": ("#4fb39a", "#338772", "#83d6c1"),
}


def path(d, fill="none", width=6, stroke=INK, extra=""):
    return (
        f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" '
        f'stroke-linecap="round" stroke-linejoin="round" {extra}/>'
    )


def flat(d, fill, opacity=1.0):
    return f'<path d="{d}" fill="{fill}" opacity="{opacity}"/>'


def ellipse(x, y, rx, ry, fill, width=6, stroke=INK):
    return (
        f'<ellipse cx="{x}" cy="{y}" rx="{rx}" ry="{ry}" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="{width}"/>'
    )


def limb(d, color, light, thick=30):
    """An arm: a dark line, a coloured line on top and a light edge."""
    return (
        path(d, width=thick + 11)
        + path(d, width=thick, stroke=color)
        + f'<g transform="translate(-4 -5)">{path(d, width=5, stroke=light)}</g>'
    )


def hand(x, y, skin, turn=0):
    base, _, light = skin
    return (
        f'<g transform="translate({x} {y}) rotate({turn})">'
        + path("M-17 4C-20 -14 -8 -20 0 -18C10 -21 21 -12 18 4C16 18 -14 19 -17 4Z", base, 5.5)
        + path("M-5 -16L-5 -5M7 -16L7 -5", width=4)
        + flat("M-12 -2C-12 -9 -9 -12 -8 -13L-9 -3Z", light)
        + "</g>"
    )


def group(name, *parts):
    return f'<g id="{name}">{"".join(parts)}</g>'


def shell():
    return group(
        "shell",
        path(
            "M66 262C54 190 104 166 160 166C216 166 266 190 254 262C246 326 206 348 160 348C114 348 74 326 66 262Z",
            "#8a5a34",
        ),
        flat(
            "M72 262C64 206 98 176 140 171C104 190 90 226 96 268C101 304 118 328 138 342C102 336 78 310 72 262Z",
            "#b27a48",
        ),
        path("M70 232L92 240M72 288L96 282M250 232L228 240M248 288L224 282", width=5),
    )


def legs(skin, boots=None):
    base, shadow, _ = skin
    color, dark = boots or (base, shadow)
    parts = []
    for x, side in ((122, -1), (198, 1)):
        parts.append(path(f"M{x - 21} 318L{x - 20} 362L{x + 20} 362L{x + 21} 318Z", base))
        parts.append(
            path(
                f"M{x - 23} 352C{x - 24} 344 {x + 24} 344 {x + 23} 352L{x + 24 + 8 * side} 378"
                f"C{x + 26 + 8 * side} 392 {x - 26 + 8 * side} 392 {x - 24 + 8 * side} 378Z",
                color,
            )
        )
        parts.append(
            flat(
                f"M{x - 20 + 8 * side} 378L{x + 20 + 8 * side} 378L{x + 16 + 8 * side} 386L{x - 16 + 8 * side} 386Z",
                dark,
            )
        )
    return group("legs", *parts)


def belly(skin):
    return group(
        "body",
        path(
            "M92 258C86 206 118 190 160 190C202 190 234 206 228 258C224 314 200 336 160 336C120 336 96 314 92 258Z",
            "#f0d9a0",
        ),
        flat(
            "M200 200C222 210 230 230 225 262C221 306 200 328 172 333C206 306 214 250 200 200Z",
            "#d8b973",
        ),
        path(
            "M98 238L222 238M96 276L224 276M106 310L214 310M160 194L160 334",
            width=4,
            stroke="#b8944f",
        ),
    )


HEAD = "M84 116C80 64 114 38 160 38C206 38 240 64 236 116C234 160 206 182 160 182C114 182 86 160 84 116Z"


def head(skin):
    base, shadow, light = skin
    return group(
        "head",
        path("M136 164L136 204C146 214 174 214 184 204L184 164Z", shadow),
        path(HEAD, base),
        flat(
            "M206 52C228 66 236 88 233 118C230 158 206 177 168 179C206 158 222 104 206 52Z", shadow
        ),
        flat("M96 92C102 66 120 52 142 47C122 60 110 76 105 98C102 108 94 104 96 92Z", light),
    )


def eyes(left=(0, 0), right=(0, 0), lids=0, brows="", size=1.0):
    parts = []
    for x, look in ((130, left), (190, right)):
        parts.append(ellipse(x, 108, 23 * size, 26 * size, "#ffffff", 5.5))
        px, py = x + (5 if x < 160 else -5) + look[0], 111 + look[1]
        parts.append(
            f'<ellipse cx="{px}" cy="{py}" rx="{10.5 * size}" ry="{13 * size}" fill="{INK}"/>'
        )
        parts.append(f'<circle cx="{px - 4}" cy="{py - 6}" r="{4.2 * size}" fill="#fff"/>')
        if lids:
            parts.append(
                path(f"M{x - 24} {104}C{x - 22} {74} {x + 22} {74} {x + 24} {104}Z", lids, 5.5)
            )
    return group("eyes", *parts, brows)


def mouth(kind):
    shapes = {
        "smile": path("M134 150C148 164 174 164 188 148", width=6),
        "grin": path("M128 146C146 152 176 152 194 144C190 172 136 176 128 146Z", "#7c2b2b", 5.5)
        + flat("M134 150C150 155 174 155 189 149L187 156C172 160 150 160 136 157Z", "#fff"),
        "smirk": path("M140 154C156 160 178 158 192 144M192 144C194 142 197 143 198 146", width=6),
        "stern": path("M138 156C150 148 172 148 184 155", width=6),
        "ooh": ellipse(160, 154, 10, 9, "#7c2b2b", 5.5),
    }
    nose = path("M154 132L154 134M167 132L167 134", width=5)
    return group("mouth", nose, shapes[kind])


def detective(skin):
    coat, dark, light = "#c99a5b", "#a2753b", "#e6c288"
    body = group(
        "trench-coat",
        path(
            "M84 262C78 212 108 192 160 192C212 192 242 212 236 262L246 350C216 364 104 364 74 350Z",
            coat,
        ),
        flat(
            "M206 200C234 212 236 236 234 262L242 347C226 354 208 357 192 358C212 310 216 250 206 200Z",
            dark,
        ),
        path("M160 214L160 358", width=5),
        path("M160 240L126 194L104 208L122 250Z M160 240L194 194L216 208L198 250Z", light),
        path("M142 196L160 238L178 196Z", "#fff4dc", 5),
        path("M153 200L167 200L164 212L170 232L160 244L150 232L156 212Z", "#b8322a", 4.5),
        path("M80 284L240 284L241 304L79 304Z", dark),
        path("M146 279L174 279L174 309L146 309Z", "#f0c64a", 5),
        path("M96 326L124 322M196 322L224 326", width=5),
    )
    hat = group(
        "fedora",
        path("M96 62C98 20 122 4 140 14C152 20 168 20 180 14C198 4 222 20 224 62Z", "#7d5630"),
        flat("M196 14C212 18 220 38 220 60L192 60C200 44 202 28 196 14Z", "#5b3c1f"),
        path("M95 50C130 62 190 62 225 50L226 68C190 80 130 80 94 68Z", INK, 4),
        path(
            "M58 74C92 52 228 52 262 74C270 82 256 92 236 88C190 78 130 78 84 88C64 92 50 82 58 74Z",
            "#94683b",
        ),
        flat("M66 74C94 60 136 58 160 58C130 62 96 68 76 80C66 82 60 80 66 74Z", "#bd8c54"),
    )
    glass = group(
        "magnifier",
        path("M224 162L254 214", width=20),
        path("M226 166L253 211", width=10, stroke="#b8322a"),
        f'<circle cx="200" cy="114" r="46" fill="#d7f1f4" stroke="{INK}" stroke-width="16"/>',
        '<circle cx="200" cy="114" r="46" fill="none" stroke="#f0c64a" stroke-width="7"/>',
        f'<circle cx="196" cy="116" r="24" fill="{INK}"/><circle cx="187" cy="105" r="9" fill="#fff"/>',
        '<circle cx="205" cy="127" r="4" fill="#fff"/>',
        path("M170 96C174 86 182 80 190 78", width=6, stroke="#ffffff"),
    )
    brows = path("M108 80C118 72 134 74 144 82", width=8)
    return (
        shell(), legs(skin, ("#5b3c1f", "#3d2712")), body, limb("M92 226C64 246 60 282 82 300", coat, light),
        hand(88, 302, skin, 160), head(skin), eyes(left=(4, 0), brows=brows), mouth("smirk"), hat, glass,
        limb("M228 226C258 244 268 232 258 218", coat, light), hand(254, 210, skin, -20),
    )  # fmt: skip


def planner(skin):
    body = group(
        "shirt",
        path(
            "M88 262C82 210 112 192 160 192C208 192 238 210 232 262C230 316 204 340 160 340C116 340 90 316 88 262Z",
            "#fdf6e6",
        ),
        flat(
            "M204 200C228 212 232 236 229 262C226 308 204 332 176 337C210 300 216 244 204 200Z",
            "#dccfae",
        ),
        path(
            "M100 208C112 196 130 194 138 194L132 338C104 332 90 304 88 262C86 236 90 218 100 208Z",
            "#f08a24",
        ),
        path(
            "M220 208C208 196 190 194 182 194L188 338C216 332 230 304 232 262C234 236 230 218 220 208Z",
            "#cf6d10",
        ),
        path("M92 270L134 270M186 270L228 270", width=11, stroke="#fbe870"),
        path("M152 196L168 196L165 210L172 252L160 268L148 252L155 210Z", "#1f6f8b", 5),
    )
    helmet = group(
        "helmet",
        path("M88 84C84 24 122 2 160 2C198 2 236 24 232 84Z", "#ffc83a"),
        flat("M204 16C226 30 230 56 227 80L196 80C210 58 212 36 204 16Z", "#dd9b12"),
        path(
            "M144 4C142 30 142 56 144 82L176 82C178 56 178 30 176 4C166 1 154 1 144 4Z",
            "#ffdb74",
            5,
        ),
        path(
            "M72 84C110 70 210 70 248 84C258 92 248 100 236 98C190 88 130 88 84 98C72 100 62 92 72 84Z",
            "#ffc83a",
        ),
    )
    pencil = group(
        "pencil",
        f'<g transform="rotate(-32 226 112)">{path("M222 106L272 106L272 118L222 118Z", "#e2574c", 4.5)}'
        f"{path('M272 106L287 112L272 118Z', '#f6dcae', 4.5)}</g>",
    )
    plan = group(
        "blueprint",
        path(
            "M52 268C88 256 124 282 160 270C196 258 232 284 268 268L268 352C232 368 196 342 160 354C124 366 88 340 52 352Z",
            "#2169a8",
        ),
        flat("M56 272C70 268 84 270 98 273L98 348C84 345 70 345 56 348Z", "#3f8bcb"),
        path(
            "M112 292L112 334L160 336L160 296ZM160 312L196 306L196 330L160 336M130 293L130 312L112 311",
            width=3.5,
            stroke="#d9efff",
        ),
        path("M212 292L246 290M212 306L240 304M212 320L246 318", width=3.5, stroke="#d9efff"),
    )
    brows = path("M110 76C120 70 134 70 144 76M176 76C186 70 200 70 210 76", width=7)
    return (
        shell(), legs(skin, ("#8a5a2b", "#613c18")), body, head(skin), eyes(left=(0, 5), right=(0, 5), brows=brows),
        mouth("smile"), helmet, pencil, limb("M96 226C62 236 48 262 54 296", "#fdf6e6", "#ffffff"),
        limb("M224 226C258 236 272 262 266 296", "#fdf6e6", "#ffffff"), plan, hand(56, 306, skin, -90),
        hand(264, 306, skin, 90),
    )  # fmt: skip


def coder(skin):
    hood, dark, light = "#e4553f", "#b53a28", "#ff8a70"
    body = group(
        "hoodie",
        path(
            "M84 262C78 210 108 190 160 190C212 190 242 210 236 262C234 322 206 344 160 344C114 344 86 322 84 262Z",
            hood,
        ),
        flat(
            "M208 200C232 212 236 236 233 262C230 314 206 336 178 341C214 300 220 244 208 200Z",
            dark,
        ),
        path("M140 206L138 252M180 206L182 252", width=5, stroke="#fff4e4"),
    )
    back = group(
        "hood",
        path("M72 142C70 206 112 222 160 222C208 222 250 206 248 142Z", dark),
    )
    phones = group(
        "headphones",
        path("M78 112C74 38 116 14 160 14C204 14 246 38 242 112", width=22),
        path("M78 112C74 38 116 14 160 14C204 14 246 38 242 112", width=11, stroke="#35c2c9"),
        path("M62 96C62 84 92 84 92 96L92 140C92 152 62 152 62 140Z", "#35c2c9"),
        path("M228 96C228 84 258 84 258 96L258 140C258 152 228 152 228 140Z", "#1f959c"),
        path("M70 100L70 134", width=6, stroke="#8fe9ec"),
    )
    laptop = group(
        "laptop",
        path("M84 262L236 262L244 352L76 352Z", "#48606a"),
        flat("M90 268L150 268L128 346L83 346Z", "#6d8792"),
        path("M58 352L262 352L256 370C254 374 66 374 64 370Z", "#cfdadd"),
        path(
            "M136 294L118 308L136 322M184 294L202 308L184 322M168 288L152 328",
            width=8,
            stroke="#c8f560",
        ),
    )
    base, _, _ = skin
    brows = path("M112 74C120 68 134 70 142 76M178 76C186 70 200 68 208 74", width=6)
    glasses = group(
        "glasses",
        path(
            "M104 84L154 84L152 128C140 138 116 138 106 128ZM166 84L216 84L214 128C204 138 180 138 168 128ZM154 98L166 98",
            width=7,
        ),
    )
    return (
        shell(), legs(skin, ("#ffffff", "#c7d3d6")), back, body, head(skin), eyes(left=(0, 4), right=(0, 4), lids=base, brows=brows),
        glasses, mouth("grin"), phones, laptop, limb("M96 232C60 254 52 296 74 332", hood, light),
        limb("M224 232C260 254 268 296 246 332", hood, light), hand(82, 342, skin, 90), hand(238, 342, skin, -90),
    )  # fmt: skip


def tester(skin):
    base, shadow, light = skin
    body = group(
        "machine",
        path(
            "M88 254C84 208 112 192 160 192C208 192 236 208 232 254C230 316 204 338 160 338C116 338 90 316 88 254Z",
            base,
        ),
        flat(
            "M206 200C228 212 230 232 229 256C226 308 204 330 176 335C210 300 218 244 206 200Z",
            shadow,
        ),
        path(
            "M112 222L208 222C212 222 214 226 214 230L210 288C210 294 206 298 200 298L120 298C114 298 110 294 110 288L106 230C106 226 108 222 112 222Z",
            "#163840",
        ),
        path("M122 246L130 254L144 236", width=7, stroke="#7be05a"),
        path("M122 276L130 284L144 266", width=7, stroke="#7be05a"),
        path("M158 246L198 246M158 276L186 276", width=7, stroke="#8fd3dc"),
        *(
            f'<circle cx="{x}" cy="{y}" r="4.5" fill="{INK}"/>'
            for x, y in ((112, 312), (208, 312), (136, 322), (184, 322))
        ),
    )
    robot_head = group(
        "head",
        path("M138 168L138 200L182 200L182 168Z", shadow),
        path("M144 180L176 180M144 190L176 190", width=4),
        path("M160 40L160 14", width=8),
        ellipse(160, 12, 12, 12, "#ff5a43"),
        '<circle cx="156" cy="8" r="4" fill="#ffc3b8"/>',
        path("M84 108C82 58 112 40 160 40C208 40 238 58 236 108L234 146C232 170 208 180 160 180C112 180 88 170 86 146Z", base),
        flat("M208 50C230 62 235 84 233 110L231 146C228 166 208 174 176 177C212 150 222 96 208 50Z", shadow),
        flat("M96 96C98 72 114 58 138 52C120 64 110 78 107 100C106 108 95 106 96 96Z", light),
        path("M104 82L216 82C224 82 226 88 226 94L224 122C223 132 218 136 210 136L110 136C102 136 97 132 96 122L94 94C94 88 96 82 104 82Z", "#163840"),
        path("M116 118C118 100 140 100 142 118M178 118C180 100 202 100 204 118", width=9, stroke="#5fe6f2"),
        path("M130 156L190 156M140 150L140 162M152 150L152 162M164 150L164 162M176 150L176 162", width=4.5),
        ellipse(82, 118, 10, 16, shadow), ellipse(238, 118, 10, 16, shadow),
    )  # fmt: skip
    joints = group(
        "arms",
        limb("M94 226C62 238 52 262 60 292", shadow, light, 22),
        path("M46 296C44 318 56 326 60 312M74 296C78 318 66 326 62 312", width=12),
        limb("M226 226C260 226 270 202 262 176", shadow, light, 22),
    )
    tube = group(
        "test-tube",
        path("M248 96L280 96L280 160C280 182 248 182 248 160Z", "#e6fbfd"),
        flat("M251 128C260 122 270 134 277 128L277 160C277 176 251 176 251 160Z", "#7be05a"),
        '<circle cx="260" cy="146" r="4" fill="#d6ffc4"/><circle cx="269" cy="156" r="3" fill="#d6ffc4"/>',
        path("M242 96L286 96", width=9),
        path("M246 176C242 160 252 156 262 160C274 156 286 160 282 176", shadow, 5.5),
    )
    return shell(), legs(skin, ("#5d7378", "#3d5055")), body, robot_head, joints, tube


def critic(skin):
    robe, dark, light = "#2c3440", "#1b212a", "#55616f"
    body = group(
        "robe",
        path(
            "M84 262C78 210 108 192 160 192C212 192 242 210 236 262L252 362C216 376 104 376 68 362Z",
            robe,
        ),
        flat(
            "M206 200C234 212 236 236 234 262L248 359C230 366 212 369 194 370C216 318 218 250 206 200Z",
            dark,
        ),
        path(
            "M112 214C104 262 100 312 98 364M208 214C216 262 220 312 222 364", width=5, stroke=light
        ),
        path("M140 196L180 196L186 218C176 226 144 226 134 218Z", "#ffffff", 5),
        path("M142 218L178 218L190 268C176 278 144 278 130 268Z", "#ffffff", 5),
        path("M150 224L146 266M160 224L160 270M170 224L174 266", width=3.5, stroke="#b8c4cc"),
    )
    curl = "".join(
        path(f"M{x} {y}C{x - 20} {y - 2} {x - 20} {y + 26} {x} {y + 26}C{x + 20} {y + 26} {x + 20} {y - 2} {x} {y}Z", "#f4f1e6", 5)
        + path(f"M{x - 5} {y + 15}C{x - 5} {y + 8} {x + 6} {y + 8} {x + 5} {y + 16}", width=3.5)
        for x in (78, 242) for y in (74, 98, 122, 146)
    )  # fmt: skip
    wig = group(
        "wig",
        path(
            "M82 88C76 34 112 8 160 8C208 8 244 34 238 88C222 62 190 56 160 58C130 56 98 62 82 88Z",
            "#f4f1e6",
        ),
        flat("M206 22C228 36 236 58 234 78C224 64 212 60 200 58C210 48 212 34 206 22Z", "#d3cdb8"),
        path("M110 58C112 36 130 24 146 20M160 56L160 18M210 58C208 36 190 24 174 20", width=4.5),
        curl,
    )
    brows = path("M108 84C118 78 132 80 146 92M174 92C188 72 202 68 212 74", width=9)
    monocle = group(
        "monocle",
        '<circle cx="190" cy="109" r="30" fill="none" stroke="#13262b" stroke-width="11"/>',
        '<circle cx="190" cy="109" r="30" fill="none" stroke="#f0c64a" stroke-width="5"/>',
        path("M214 128C226 160 222 190 206 212", width=4, stroke="#f0c64a"),
    )
    gavel = group(
        "gavel",
        path("M58 236L92 316", width=19),
        path("M58 236L92 316", width=9, stroke="#a4632d"),
        f'<g transform="rotate(-23 52 222)">{path("M12 202L92 202L92 242L12 242Z", "#b9733a")}'
        f"{flat('M16 206L88 206L88 216L16 216Z', '#dc9a5c')}{path('M26 202L26 242M78 202L78 242', 'none', 9, '#f0c64a')}"
        f"{path('M12 202L92 202L92 242L12 242Z')}</g>",
    )
    scroll = group(
        "marked-page",
        path("M218 264L274 256L282 326L226 334Z", "#ffffff", 5),
        path("M230 280L262 276M232 294L256 291M234 308L266 304", width=4, stroke="#9fb0b8"),
        path("M250 316L259 325L274 298", width=7, stroke="#d8342a"),
    )
    return (
        shell(), legs(skin, (INK, "#000000")), body, head(skin), eyes(left=(3, 2), right=(0, 2), brows=brows), mouth("stern"), wig, monocle,
        gavel, limb("M94 230C70 246 66 270 78 288", robe, light), hand(80, 288, skin, 60), scroll,
        limb("M226 230C256 244 262 270 246 296", robe, light), hand(236, 304, skin, -110),
    )  # fmt: skip


def guide(skin):
    shirt, dark, light = "#d8c48a", "#b39c5c", "#f2e5b8"
    body = group(
        "explorer-shirt",
        path(
            "M88 262C82 210 112 192 160 192C208 192 238 210 232 262C230 316 204 340 160 340C116 340 90 316 88 262Z",
            shirt,
        ),
        flat(
            "M204 200C228 212 232 236 229 262C226 308 204 332 176 337C210 300 216 244 204 200Z",
            dark,
        ),
        path("M160 212L160 336", width=4.5),
        path("M160 226L132 194L118 206L138 236ZM160 226L188 194L202 206L182 236Z", light, 5),
        path("M104 206L126 334M216 206L194 334", width=17),
        path("M104 206L126 334M216 206L194 334", width=8, stroke="#b8322a"),
        path("M92 296L228 296L225 314L95 314Z", "#6a4321", 5),
    )
    hat = group(
        "helmet",
        path("M92 74C90 24 124 4 160 4C196 4 230 24 228 74Z", "#f3e6bd"),
        flat("M202 18C222 30 226 52 224 72L194 72C206 54 208 34 202 18Z", "#cbb67a"),
        path("M92 60C130 72 190 72 228 60L229 76C190 88 130 88 91 76Z", "#6a4321", 5),
        path("M58 88C84 62 236 62 262 88C268 98 252 104 236 98C190 84 130 84 84 98C68 104 52 98 58 88Z", "#f3e6bd"),
        ellipse(160, 46, 20, 20, "#fff3a8"), '<circle cx="154" cy="40" r="7" fill="#ffffff"/>',
    )  # fmt: skip
    lantern = group(
        "lantern",
        '<circle cx="262" cy="272" r="62" fill="#ffe27a" opacity=".28"/>',
        path("M246 238C246 214 278 214 278 238", width=7),
        path("M238 238L286 238L280 250L244 250Z", "#b8322a", 5),
        path("M244 250L280 250L284 300L240 300Z", "#ffe27a", 5),
        path("M262 262C274 276 270 290 262 292C254 290 250 276 262 262Z", "#ff8b2b", 4),
        path("M236 300L288 300L284 312L240 312Z", "#b8322a", 5),
    )
    chart = group(
        "map",
        path("M30 244L62 232L92 246L122 234L128 316L98 328L68 314L36 326Z", "#fbefc9"),
        flat("M62 232L92 246L98 328L68 314Z", "#e5d29a"),
        path(
            "M46 300C58 270 72 300 84 276C92 262 102 276 106 262",
            width=5,
            stroke="#1f6f8b",
            extra='stroke-dasharray="1 10"',
        ),
        path("M104 248L116 260M116 248L104 260", width=6, stroke="#d8342a"),
    )
    brows = path("M108 78C118 70 134 70 144 76M176 76C186 70 202 70 212 78", width=7)
    return (
        shell(), legs(skin, ("#8a5a2b", "#613c18")), body, head(skin), eyes(brows=brows, size=1.05), mouth("grin"), hat, chart,
        limb("M96 226C66 238 56 262 66 296", shirt, light), hand(72, 306, skin, -30), lantern,
        limb("M224 226C254 224 268 218 264 206", shirt, light), hand(262, 212, skin, 180),
    )  # fmt: skip


def tunnel():
    """The workshop under the city where the crew stands. The light falls in from the left."""
    bricks = []
    for row in range(13):
        y = row * 34
        for column in range(-1, 18):
            x = column * 100 + (row % 2) * 50
            shade = ("#0f565b", "#115e62", "#0d5055", "#13666a")[(row * 7 + column * 5) % 4]
            bricks.append(
                f'<rect x="{x + 2}" y="{y + 2}" width="96" height="30" rx="4" fill="{shade}"/>'
            )
    arch = [
        path(
            "M520 440L520 250C520 90 640 20 800 20C960 20 1080 90 1080 250L1080 440Z", "#c0603a", 8
        ),
        path(
            "M566 440L566 256C566 124 668 66 800 66C932 66 1034 124 1034 256L1034 440Z",
            "#0a3438",
            8,
        ),
        flat(
            "M590 440L590 262C590 146 684 92 800 92C916 92 1010 146 1010 262L1010 440Z", "#0e484c"
        ),
        flat(
            "M640 440L640 280C640 190 712 146 800 146C888 146 960 190 960 280L960 440Z", "#17706f"
        ),
        flat(
            "M690 440L690 300C690 236 742 204 800 204C858 204 910 236 910 300L910 440Z", "#3fa79a"
        ),
        flat(
            "M735 440L735 326C735 282 768 262 800 262C832 262 865 282 865 326L865 440Z", "#d6f7c4"
        ),
    ]
    joints = "".join(
        path(d, width=5)
        for d in (
            "M521 300L566 300", "M524 210L568 222", "M560 124L598 154", "M640 60L662 98", "M724 28L734 72",
            "M800 20L800 66", "M876 28L866 72", "M960 60L938 98", "M1040 124L1002 154", "M1076 210L1032 222",
            "M1079 300L1034 300", "M521 370L566 370", "M1079 370L1034 370",
        )
    )  # fmt: skip
    pipes = (
        path("M-20 96L300 96C340 96 356 112 356 150L356 460", width=52)
        + path("M-20 96L300 96C340 96 356 112 356 150L356 460", width=40, stroke="#c0603a")
        + path("M-20 86L300 86C346 86 366 108 366 150L366 460", width=7, stroke="#e58a5c")
        + path("M120 66L120 126M330 240L382 240M330 262L382 262M146 66L146 126", width=12)
        + path("M1620 150L1330 150C1290 150 1270 170 1270 210L1270 460", width=42)
        + path("M1620 150L1330 150C1290 150 1270 170 1270 210L1270 460", width=30, stroke="#e9b93f")
        + path("M1620 143L1330 143", width=6, stroke="#ffe08a")
        + path("M1440 126L1440 174M1246 300L1294 300", width=12)
        + ellipse(1440, 112, 34, 9, "#d8342a", 7)
    )
    beam = (
        '<path d="M168 -10L300 -10L520 470L-20 470Z" fill="#f4ffd0" opacity=".16"/>'
        '<path d="M206 -10L272 -10L400 470L110 470Z" fill="#f4ffd0" opacity=".16"/>'
    )
    floor = (
        path("M-20 430L1620 430L1620 500L-20 500Z", "#d9c79a", 8)
        + flat("M-20 470L1620 470L1620 497L-20 497Z", "#b39d68")
        + path(
            "M130 434L110 496M420 434L410 496M700 434L696 496M980 434L986 496M1260 434L1276 496M1500 434L1524 496",
            width=5,
        )
        + '<rect x="-20" y="500" width="1640" height="120" fill="#1b8a86"/>'
        + path(
            "M40 530L240 530M330 552L470 552M620 526L860 526M960 556L1080 556M1190 532L1440 532M1500 556L1590 556",
            width=8,
            stroke="#8fe3cf",
        )
    )
    lamp = "".join(
        path(f"M{x} -10L{x} 40", width=7)
        + path(f"M{x - 40} 70C{x - 36} 34 {x + 36} 34 {x + 40} 70Z", "#e9b93f", 7)
        + f'<circle cx="{x}" cy="76" r="13" fill="#fffbd6"/>'
        for x in (470, 1150)
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 600" '
        'preserveAspectRatio="xMidYMax slice"><rect width="1600" height="600" fill="#0a4145"/>'
        f"{group('bricks', *bricks)}{group('arch', *arch, joints)}{group('pipes', pipes)}"
        f"{group('lamps', lamp)}{group('floor', floor)}{group('light', beam)}</svg>\n"
    )


def draw(name):
    parts = "".join(globals()[name](SKINS[name]))
    ground = '<ellipse cx="160" cy="388" rx="104" ry="11" fill="#13262b" opacity=".28"/>'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 404" role="img" '
        f'aria-label="{name.capitalize()}">{ground}{parts}</svg>\n'
    )


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name in SKINS:
        (OUT / f"{name}.svg").write_text(draw(name), encoding="utf-8")
    (OUT / "tunnel.svg").write_text(tunnel(), encoding="utf-8")
