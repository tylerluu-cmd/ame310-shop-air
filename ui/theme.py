"""Shop Air look: palette, type, the global CSS and small helpers every screen uses.

The game is dark: one flat near-black field everywhere, warm off-white type, and colour only where it
means something (air temperature, or the state of a limit). Equipment is drawn as technical illustrations;
live numbers are bold and sit beside the thing they describe. Secondary screens (menu, mission select,
scorecard, compare, validation, how it works) are laid out like game screens or posters, with big numbers
and generous space, so build them with these helpers rather than with default Streamlit widgets:

    theme.inject_css(full_bleed=False)      once per full script run (app.py does this for every view)
    theme.page_header(title, lead=None)     big heavy title and one plain sentence under it
    theme.back_to_menu(key="back")          the small secondary "Menu" pill that returns to the title screen
    theme.button(label, key, tone="ink")    a flat pill button: tone "ink" is the primary action (a solid
                                            TEXT pill with BG lettering), "cream" the secondary one (a
                                            SURFACE pill with TEXT lettering). The tone names are kept from the
                                            first palette because the browser tests find buttons by them.
    theme.choice(label, options, key)       large flat segmented choice (st.segmented_control, restyled)
    theme.html(markup)                      st.html for poster-like blocks built from the helpers below
    theme.block(inner, fill, ...)           HTML for a flat colour block
    theme.big_number(value, unit, label)    HTML for a heavy numeral with a small unit and a caption
    theme.stars_svg(n, size=30)             HTML for the three mission stars, n of them filled
    theme.svg_image(svg, width, height)     an SVG drawing as an <img> (st.html strips inline <svg>)
    theme.pipe_strip(length)                air dots running along a pipe, for dividers and tracks
    theme.temp_colour(T_K)                  the temperature colour of air at T_K (the one shared scale)
    theme.style_figure(fig, ...)            Plotly figure in the game's chart style
    theme.PLOTLY_CONFIG                     pass as st.plotly_chart(fig, config=theme.PLOTLY_CONFIG)
    theme.fmt_money / fmt_clock / fmt_kpa / fmt_celsius / fmt_quantity(value, airlab unit string)
    theme.fmt_sci(x, digits=1)              HTML for a small number, 2.3 × 10<sup>−13</sup> (true minus; the
                                            exponent in ordinary digits raised by CSS, as Archivo has no
                                            superscript digits beyond 1, 2 and 3)
    theme.nice_name(catalog option name)    "Industrial, eta 0.80" -> "Industrial (η 0.80)"

Rules of the style: one type family (Archivo, variable width and weight), big heavy numerals, sentence
case, no all-caps labels, no monospace, no gradients, no glow, no bordered panels or card grids, no emoji.
Colour carries meaning: COOL, WARM and HOT are air temperature and are used for nothing else; OK, WARN and
DANGER are the state of a limit. Everything else is the grey scale BG, BG_RAISED, SURFACE, RULE, TEXT_DIM
and TEXT.
"""
import base64
import html as _html
import json
import re

import streamlit as st

from airlab.alarms import DISCHARGE_T_LIMIT

# --------------------------------------------------------------------------- palette (the only interface colours)
BG = "#14161A"             # the field, flat, on every screen
BG_RAISED = "#1C1F25"      # floor shapes and large quiet regions
SURFACE = "#252932"        # pop-outs, bubbles, tiles, secondary pills
RULE = "#353A45"           # hairlines, pipe casings, inactive marks
TEXT = "#F1ECE2"           # numbers, headings, body, primary pills
TEXT_DIM = "#A2A7B2"       # captions, units, secondary text
COOL = "#5CC8F5"           # air temperature scale: room air ...
WARM = "#FFB84A"           # ... warm air ...
HOT = "#FF5A3C"            # ... hot air
OK = "#45B5BD"             # a limit met, healthy
WARN = "#FFB84A"           # a warning or a forecast
DANGER = "#FF5A3C"         # a limit broken

PALETTE = dict(bg=BG, bg_raised=BG_RAISED, surface=SURFACE, rule=RULE, text=TEXT, text_dim=TEXT_DIM, cool=COOL,
               warm=WARM, hot=HOT, ok=OK, warn=WARN, danger=DANGER)

# Tones of the materials in the equipment drawings (illustration only, never interface chrome): neutral
# greys for cast iron, machined steel, aluminium fins, rubber, painted sheet metal and the composite tank
# wall, the hatching of cut faces, and the pale face of a gauge or nameplate. The live scene (ui/scene.js),
# the instruments and the title drawing all take them from here, so that every colour that is not grey means
# a temperature or a state.
METAL = dict(iron="#3C4149", iron_lit="#4D535D", iron_dark="#2B2F36", steel="#8D949E", steel_dark="#666D77",
             steel_light="#B9BFC7", alu="#A7ADB5", alu_dark="#7B828C", rubber="#33363C", rubber_dark="#0B0C0E",
             paint="#4D545E", paint_lit="#5E6670", paint_dark="#393E46", cut="#565D68", composite="#5D6067",
             composite_lit="#6D7077", face="#E6E1D7")

# Temperature scale of the air, shared with the live scene (ui/scene.js) and the instruments: (T in K, colour)
# anchors, blended in OKLab between them so the steps look even, flat outside. COOL at 20°C and below, WARM at
# 150°C, HOT at the discharge-temperature limit (airlab.alarms.DISCHARGE_T_LIMIT, 320°C) and above, so air
# drawn in the full HOT colour (the same hex as DANGER) is air at or over that limit. A display convention,
# not physics.
TEMP_SCALE = ((293.15, COOL), (423.15, WARM), (DISCHARGE_T_LIMIT, HOT))
TEMP_SCALE_JS = json.dumps([[T, c] for T, c in TEMP_SCALE])     # the same anchors for a component's JS

def palette_js(source: str) -> str:
    """A component's JavaScript with the palette written in: the placeholders __PALETTE__, __METAL__ and
    __TEMP_SCALE__ become PALETTE, METAL and TEMP_SCALE as JSON, so a component keeps no copy of its own."""
    return (source.replace("__PALETTE__", json.dumps(PALETTE)).replace("__METAL__", json.dumps(METAL))
            .replace("__TEMP_SCALE__", TEMP_SCALE_JS))


def palette_css_vars(selector: str) -> str:
    """A CSS rule giving `selector` the palette and the metal tones as custom properties (--bg, --text-dim,
    --metal-iron-lit, ...), for a component stylesheet that must not repeat the hex values."""
    names = {k.replace("_", "-"): v for k, v in PALETTE.items()}
    names.update({"metal-" + k.replace("_", "-"): v for k, v in METAL.items()})
    return selector + " { " + " ".join(f"--{k}:{v};" for k, v in names.items()) + " }\n"


FONT_FAMILY = 'Archivo, "Arial Narrow", Arial, sans-serif'

# Button tones: (fill, text, hover fill). "ink" is the primary action, "cream" the secondary one.
TONES = dict(ink=(TEXT, BG, TEXT), cream=(SURFACE, TEXT, RULE))


def _oklab(hex_colour: str) -> list:
    """sRGB hex to OKLab (Bjorn Ottosson's published matrices)."""
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
           for c in (int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))]
    r, g, b = lin
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return [0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_]


def _from_oklab(lab) -> str:
    L, a, b = lab
    l_, m_, s_ = ((L + 0.3963377774 * a + 0.2158037573 * b) ** 3, (L - 0.1055613458 * a - 0.0638541728 * b) ** 3,
                  (L - 0.0894841775 * a - 1.2914855480 * b) ** 3)
    rgb = [4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
           -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
           -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_]
    srgb = [12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055 for c in (min(1, max(0, x)) for x in rgb)]
    return "#" + "".join(f"{round(min(1, max(0, c)) * 255):02x}" for c in srgb)


def temp_colour(T_K: float) -> str:
    """The colour of air at T_K on the shared temperature scale (TEMP_SCALE), as the live scene draws it."""
    (T0, c0), (T1, c1), (T2, c2) = TEMP_SCALE
    if not T_K > T0:
        return c0
    if T_K >= T2:
        return c2
    a, b, f = (c0, c1, (T_K - T0) / (T1 - T0)) if T_K < T1 else (c1, c2, (T_K - T1) / (T2 - T1))
    return _from_oklab([x + (y - x) * f for x, y in zip(_oklab(a), _oklab(b))])


# --------------------------------------------------------------------------- number formatting
def fmt_money(x, cents: bool = False) -> str:
    """$1,840 (or $0.03 with cents=True). None gives a dash."""
    if x is None:
        return "-"
    return f"${x:,.2f}" if cents else f"${x:,.0f}"


def fmt_clock(seconds) -> str:
    """Seconds as m:ss (or h:mm:ss past an hour), rounded to the nearest second: a duration the engine gives
    as 599.9999999999999 s reads 10:00, as the same 600 s does elsewhere on the screen."""
    s = int(round(max(0.0, seconds or 0.0)))
    h, m, sec = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def fmt_kpa(p) -> str:
    """Pressure in kPa without a thousands separator (as on the game screen: 1100 kPa)."""
    return "-" if p is None else f"{p:.0f} kPa"


def fmt_sci(x, digits: int = 1) -> str:
    """HTML for a number that may be tiny: 0 stays 0, |x| >= 0.01 is written plainly, anything smaller as
    mantissa × 10 with a raised exponent and a true minus sign (-2.3e-13 -> "−2.3 × 10<sup>−13</sup>").
    The result is markup: insert it unescaped (big_number takes it with label_html=True)."""
    if x is None:
        return "-"
    if x == 0:
        return "0"
    if abs(x) >= 0.01:
        return f"{x:.3f}".replace("-", "−")
    mantissa, exp = f"{abs(x):.{digits}e}".split("e")
    return f"{'−' if x < 0 else ''}{mantissa} × 10<sup>{str(int(exp)).replace('-', '−')}</sup>"


def fmt_celsius(T_K) -> str:
    return "-" if T_K is None else f"{T_K - 273.15:,.0f}°C"


def nice_name(name: str) -> str:
    """A catalog option name for display, with the symbols the game screen uses: "Industrial, eta 0.80" ->
    "Industrial (η 0.80)", "Standard, exit 50 C" -> "Standard (exit 50°C)"; names that already carry
    parentheses keep their commas."""
    name = re.sub(r"(\d) C\b", r"\1°C", re.sub(r"\beta (\d)", r"η \1", name))
    if "(" not in name and ", " in name:
        head, tail = name.split(", ", 1)
        name = f"{head} ({tail})"
    return name


# Decimal places per engine unit for fmt_quantity (anything not listed gets none).
UNIT_DECIMALS = {"kg": 2, "kJ/kg": 1, "%": 1, "starts/h": 1, "kW": 2, "g/s": 1}


def fmt_quantity(x, unit: str) -> str:
    """A value in an airlab unit string, e.g. fmt_quantity(347.2, "s") -> "347 s", fmt_quantity(505.5, "$/yr")
    -> "$506/yr", fmt_quantity(1.234, "kg") -> "1.23 kg". None gives a dash."""
    if x is None:
        return "-"
    if unit.startswith("$"):
        return fmt_money(x) + unit[1:]
    d = UNIT_DECIMALS.get(unit, 0)
    return f"{x:,.{d}f} {unit}".strip()


# --------------------------------------------------------------------------- global CSS
def _button_css() -> str:
    rules = []
    for tone, (fill, text, hover) in TONES.items():
        sel = f'div[class*="st-key-sa-{tone}-"] [data-testid="stButton"] button'
        rules.append(f"{sel}{{background:{fill};color:{text}}}"
                     f"{sel}:hover{{background:{hover};color:{text};transform:translateY(-1px)}}"
                     f"{sel}:active{{transform:translateY(1px)}}")
    return "\n".join(rules)


_CSS = """
:root { color-scheme:dark; --sa-bg:%(bg)s; --sa-text:%(text)s; --sa-dim:%(text_dim)s; --sa-surface:%(surface)s;
  --sa-rule:%(rule)s; --sa-cool:%(cool)s; }
html, body, .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] { background:%(bg)s; }
header[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"],
[data-testid="stStatusWidget"], #MainMenu, footer, [data-testid="stSidebar"],
[data-testid="stSidebarCollapsedControl"] { display:none !important; }
%(stale)s
.stApp { color:%(text)s; }
.stApp, .stApp p, .stApp li, .stApp label, .stApp button, .stApp input {
  font-family:%(font)s; font-variant-numeric:tabular-nums; }
[data-testid="stMain"] { overflow-x:hidden; }
.block-container, [data-testid="stMainBlockContainer"] {
  padding:%(pad)s !important; max-width:%(maxw)s !important; }
h1, h2, h3, h4 { font-family:%(font)s !important; color:%(text)s !important; letter-spacing:0; }
h1 { font-weight:900 !important; font-stretch:88%%; }
h2, h3 { font-weight:800 !important; }
.stApp sup { font-size:.62em; vertical-align:.55em; line-height:0; }

/* Buttons: flat pills, never a grey outlined default. Keyboard focus is a COOL ring. */
[data-testid="stButton"] button {
  border:none !important; border-radius:999px; padding:.65em 1.5em; min-height:0;
  font-weight:800; font-size:1.05rem; letter-spacing:0; transition:background .12s ease, transform .08s ease;
  background:%(surface)s; color:%(text)s; box-shadow:none; }
[data-testid="stButton"] button p { font-weight:800; font-size:1.05rem; color:inherit; }
[data-testid="stButton"] button:focus-visible { outline:3px solid %(cool)s !important; outline-offset:3px; }
[data-testid="stButton"] button:disabled { opacity:.45; }
%(buttons)s

/* Segmented choices: chunky flat pills; the chosen one is a solid TEXT pill */
[data-testid="stButtonGroup"] button {
  border:none !important; border-radius:999px !important; margin-right:8px; padding:.55em 1.2em;
  background:%(surface)s !important; color:%(text)s; font-weight:700; box-shadow:none; }
[data-testid="stButtonGroup"] button:hover { background:%(rule)s !important; }
[data-testid="stButtonGroup"] button p { font-weight:700; color:inherit !important; }
[data-testid="stButtonGroup"] button[aria-checked="true"], [data-testid="stButtonGroup"] button[kind*="Active"] {
  background:%(text)s !important; color:%(bg)s !important; }
[data-testid="stButtonGroup"] button[aria-checked="true"] *, [data-testid="stButtonGroup"] button[kind*="Active"] * {
  color:%(bg)s !important; }
[data-testid="stButtonGroup"] button:focus-visible { outline:3px solid %(cool)s !important; outline-offset:3px; }

/* Inputs and sliders */
[data-baseweb="input"], [data-baseweb="select"] > div, [data-baseweb="base-input"], textarea {
  background:%(surface)s !important; border:none !important; color:%(text)s !important; }
[data-testid="stWidgetLabel"] p { font-weight:700; font-size:1rem; color:%(text)s; }
[data-testid="stSlider"] [role="slider"] { background:%(text)s; box-shadow:none; }
[data-testid="stSlider"] [role="slider"]:focus-visible { outline:3px solid %(cool)s; outline-offset:3px; }

/* Plotly sits straight on the field */
[data-testid="stPlotlyChart"] { background:transparent; }

/* Poster helpers (see block / big_number) */
.sa-title { font-weight:900; font-stretch:88%%; font-size:clamp(40px,5.4vw,76px); line-height:.95;
  margin:0; color:%(text)s; }
.sa-lead { font-weight:500; font-size:20px; line-height:1.35; max-width:62ch; margin:.5em 0 0; color:%(text_dim)s; }
.sa-block { border-radius:24px; padding:24px 28px; color:%(text)s; }
.sa-num { font-weight:900; font-stretch:85%%; line-height:.9; display:block; }
.sa-num small { font-size:.36em; font-weight:700; font-stretch:100%%; margin-left:.15em; color:%(text_dim)s; }
.sa-cap { font-weight:600; font-size:16px; line-height:1.3; display:block; margin-top:6px; color:%(text_dim)s; }
"""


def inject_css(full_bleed: bool = False) -> None:
    """Add the global stylesheet. Call once per full script run, before anything else is drawn.

    full_bleed=True removes all page padding (the live game screen); otherwise screens get a generous
    gutter and a 1320 px measure, like a poster.
    """
    css = _CSS % dict(PALETTE, font=FONT_FAMILY, buttons=_button_css(),
                      pad="0" if full_bleed else "clamp(20px,5vh,44px) 56px 72px",
                      maxw="none" if full_bleed else "1320px",
                      # The live screen re-runs a few times a second: its elements must never fade while a
                      # run is in flight. On the other screens an element still marked stale is left over from
                      # the previous run (for example the title screen's drawing while Compare computes), so it
                      # is hidden rather than shown faded inside the new screen.
                      stale='[data-stale="true"] { opacity:1 !important; transition:none !important; }'
                      if full_bleed else '[data-stale="true"] { display:none; }')
    st.html(f"<style>{css}</style>")


# --------------------------------------------------------------------------- page helpers
def html(markup: str) -> None:
    """Render trusted HTML built with these helpers (st.html; no iframe, inherits the global CSS)."""
    st.html(markup)


def esc(text) -> str:
    """HTML-escape a value for use inside the helpers' markup."""
    return _html.escape(str(text))


def page_header(title: str, lead: str = None) -> None:
    """Screen title in heavy Archivo with an optional one-sentence lead underneath."""
    lead_html = f'<p class="sa-lead">{esc(lead)}</p>' if lead else ""
    st.html(f'<div style="margin:8px 0 28px"><h1 class="sa-title">{esc(title)}</h1>{lead_html}</div>')


def button(label: str, key: str, tone: str = "ink", on_click=None, args=None, disabled: bool = False,
           help: str = None, use_container_width: bool = False) -> bool:
    """A flat pill button in one of TONES. Returns True on the run after it is clicked (like st.button).

    The tone is applied through the keyed container's class (st-key-sa-<tone>-<key>), so keys must be
    unique on the page.
    """
    if tone not in TONES:
        raise ValueError(f"tone must be one of {list(TONES)}")
    with st.container(key=f"sa-{tone}-{key}"):
        return st.button(label, key=key, on_click=on_click, args=args or (), disabled=disabled, help=help,
                         width="stretch" if use_container_width else "content")


def back_to_menu(key: str = "back") -> None:
    """The secondary 'Menu' pill that returns to the title screen. Put it at the top of every screen."""
    from . import state
    button("Menu", key=key, tone="cream", on_click=state.go, args=("menu",))


def choice(label: str, options, key: str, format_func=None, default=None, label_visibility="visible"):
    """Large flat single choice (restyled st.segmented_control). Returns the selected option."""
    return st.segmented_control(label, list(options), key=key, format_func=format_func or str,
                                default=default, selection_mode="single", label_visibility=label_visibility)


def block(inner: str, fill: str = SURFACE, text: str = TEXT, radius: int = 24, pad: str = "24px 28px",
          extra_style: str = "") -> str:
    """HTML for a flat colour block with no outline and no shadow. `inner` is trusted HTML; escape user
    text with esc()."""
    return (f'<div class="sa-block" style="background:{fill};color:{text};border-radius:{radius}px;'
            f'padding:{pad};{extra_style}">{inner}</div>')


def big_number(value, unit: str = "", label: str = "", size: int = 64, color: str = TEXT,
               label_html: bool = False) -> str:
    """HTML for a heavy numeral with a small unit and a caption under it (value is already formatted). The
    caption is escaped unless label_html is True (for a caption holding fmt_sci markup)."""
    unit_html = f"<small>{esc(unit)}</small>" if unit else ""
    cap = f'<span class="sa-cap">{label if label_html else esc(label)}</span>' if label else ""
    return (f'<div><span class="sa-num" style="font-size:{size}px;color:{color}">{esc(value)}{unit_html}'
            f"</span>{cap}</div>")


def svg_image(svg: str, width=None, height=None, alt: str = "", cls: str = "") -> str:
    """HTML <img> showing an SVG drawing. st.html removes inline <svg> elements, so every drawing on a
    Streamlit-rendered screen goes through this. The SVG may carry its own <style> with @keyframes (they run
    inside an image) but cannot use web fonts, so keep text out of it. `svg` is a complete <svg> element."""
    if "xmlns=" not in svg[:200]:
        svg = svg.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    data = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    size = (f' width="{width}"' if width else "") + (f' height="{height}"' if height else "")
    role = f' alt="{esc(alt)}"' if alt else ' alt="" aria-hidden="true"'
    klass = f' class="{cls}"' if cls else ""
    return f'<img src="data:image/svg+xml;base64,{data}"{size}{role}{klass} style="display:inline-block">'


def pipe_strip(length: int = 3200, colour: str = COOL) -> str:
    """HTML for a strip of room-temperature air dots running along a pipe (put it inside a RULE-coloured
    block 30 px tall with overflow hidden): the game's pipe used as a divider or a level-map track."""
    style = ("line { stroke-width:7; stroke-linecap:round; stroke-dasharray:1 30; animation:go 1.6s linear "
             "infinite; } @keyframes go { to { stroke-dashoffset:-31; } } "
             "@media (prefers-reduced-motion:reduce) { line { animation:none; } }")
    return svg_image(f'<svg width="{length}" height="30" viewBox="0 0 {length} 30"><style>{style}</style>'
                     f'<line x1="-31" y1="15" x2="{length + 31}" y2="15" stroke="{colour}"/></svg>', length, 30)


def stars_svg(n: int, size: int = 30, color: str = TEXT) -> str:
    """HTML for three flat stars: the first n filled, the rest drawn as an empty outline of the same colour
    (the one star style of every screen)."""
    pts = "12,1.5 15.1,8.3 22.5,9.1 16.9,14.1 18.5,21.5 12,17.7 5.5,21.5 7.1,14.1 1.5,9.1 8.9,8.3"
    out = []
    for i in range(3):
        fill = color if i < n else "none"
        out.append(svg_image(f'<svg width="{size}" height="{size}" viewBox="0 0 24 24"><polygon points="{pts}" '
                             f'fill="{fill}" stroke="{color}" stroke-width="2.2" stroke-linejoin="round"/></svg>',
                             size, size, alt=f"{n} of 3 stars" if i == 0 else ""))
    return "".join(out)


# --------------------------------------------------------------------------- charts
PLOTLY_CONFIG = dict(displayModeBar=False, responsive=True)


def plotly_layout(x_title: str = None, y_title: str = None, height: int = 320, **overrides) -> dict:
    """Plotly layout in the game's chart style: the BG field, a TEXT_DIM axis line on the bottom only, RULE
    hairlines across, Archivo text in TEXT_DIM, no legend box (label lines directly instead)."""
    axis = dict(showline=True, linecolor=TEXT_DIM, linewidth=2, ticks="outside", tickcolor=TEXT_DIM, tickwidth=2,
                ticklen=6, zeroline=False, showgrid=False,
                tickfont=dict(family=FONT_FAMILY, size=14, color=TEXT_DIM),
                title=dict(font=dict(family=FONT_FAMILY, size=15, color=TEXT_DIM)))
    layout = dict(
        template="none",
        height=height, margin=dict(l=64, r=24, t=24, b=56),
        paper_bgcolor=BG, plot_bgcolor=BG,
        font=dict(family=FONT_FAMILY, size=15, color=TEXT_DIM), colorway=[TEXT, TEXT_DIM], showlegend=False,
        hoverlabel=dict(bgcolor=SURFACE, bordercolor=SURFACE, font=dict(family=FONT_FAMILY, size=14, color=TEXT)),
        xaxis=dict(axis, title=dict(axis["title"], text=x_title)),
        yaxis=dict(axis, showline=False, ticks="", showgrid=True, gridcolor=RULE, gridwidth=1,
                   title=dict(axis["title"], text=y_title)),
    )
    layout.update(overrides)
    return layout


def style_figure(fig, x_title: str = None, y_title: str = None, height: int = 320, **overrides):
    """Apply plotly_layout to a figure and thicken its scatter lines to 4 px. Returns the figure."""
    fig.update_layout(**plotly_layout(x_title, y_title, height, **overrides))
    fig.update_traces(selector=dict(type="scatter"), line=dict(width=4, shape="linear"))
    return fig
