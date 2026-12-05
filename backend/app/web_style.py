"""Shared look for the public HTML pages (home, privacy, customer pay page).

Same design language as the dashboard (see DESIGN.md at the repo root): near-black layers in dark mode,
light greys in light mode (follows the phone/computer setting), one green accent, pill buttons, bold
compact type. Plain CSS, no JavaScript, no web fonts (nothing loaded from third parties).
"""

import html

CSS = """
:root{color-scheme:light dark;
--frame:#e8e8e8;--bg:#fff;--fg:#121212;--muted:#5e5e5e;--surface:#f4f4f4;--surface-2:#eaeaea;--line:#e0e0e0;
--green:#1ed760;--green-hover:#3be477;--ink:#117a37;--on-green:#000;--warn:#9a5b00;--warn-bg:#fff0d9;
--shadow:0 8px 24px rgba(0,0,0,.12);--lift:0 8px 8px rgba(0,0,0,.08)}
@media (prefers-color-scheme:dark){:root{
--frame:#000;--bg:#121212;--fg:#fff;--muted:#b3b3b3;--surface:#181818;--surface-2:#282828;--line:#2a2a2a;
--ink:#1ed760;--warn:#ffa42b;--warn-bg:rgba(255,164,43,.14);
--shadow:0 8px 24px rgba(0,0,0,.5);--lift:0 8px 8px rgba(0,0,0,.3)}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);line-height:1.5;-webkit-font-smoothing:antialiased;
font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,"Noto Sans Devanagari",sans-serif}
a{color:inherit}
::selection{background:rgba(30,215,96,.35)}
.wrap{max-width:1120px;margin:0 auto;padding:0 20px}
.muted{color:var(--muted)}
.ink{color:var(--ink)}

/* top bar */
.nav{position:sticky;top:0;z-index:10;background:color-mix(in srgb,var(--bg) 88%,transparent);
backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px)}
.nav .wrap{display:flex;align-items:center;justify-content:space-between;gap:12px;height:64px}
.brand{display:inline-flex;align-items:center;gap:10px;font-weight:800;font-size:19px;letter-spacing:-.02em;text-decoration:none}
.brand svg{width:32px;height:32px;flex:none}
.nav-links{display:flex;align-items:center;gap:6px}
.nav-links a.plain{font-size:14px;font-weight:700;color:var(--muted);text-decoration:none;padding:8px 12px;border-radius:999px}
.nav-links a.plain:hover{color:var(--fg)}
@media (max-width:640px){.nav-links a.plain{display:none}}

/* buttons */
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;border-radius:999px;font-weight:700;
font-size:14px;text-decoration:none;padding:12px 28px;transition:transform .15s,background-color .15s;border:1px solid transparent;white-space:nowrap}
.btn:hover{transform:scale(1.04)}
.btn:active{transform:scale(.97)}
.btn.green{background:var(--green);color:var(--on-green)}
.btn.green:hover{background:var(--green-hover)}
.btn.big{padding:16px 36px;text-transform:uppercase;letter-spacing:.1em}
.btn.light{background:var(--fg);color:var(--bg)}
.btn.line{border-color:var(--muted);color:var(--fg)}
.btn.line:hover{border-color:var(--fg)}
.btn.sm{padding:9px 18px}

/* type */
h1,h2,h3{letter-spacing:-.03em;line-height:1.05;margin:0}
.eyebrow{font-size:12px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--ink);margin:0 0 12px}
.sec{padding:56px 0}
.sec h2{font-size:clamp(28px,4.5vw,44px);font-weight:800}
.sec .sub{font-size:17px;color:var(--muted);max-width:620px;margin:14px 0 0}

/* cards */
.card{background:var(--surface);border-radius:12px;padding:24px;transition:background-color .2s}
a.card{display:block;text-decoration:none}
a.card:hover,.card.hover:hover{background:var(--surface-2)}
.grid{display:grid;gap:12px}
@media (min-width:640px){.grid.two{grid-template-columns:repeat(2,1fr)}}
@media (min-width:900px){.grid.three{grid-template-columns:repeat(3,1fr)}.grid.two{gap:16px}}
@media (min-width:640px) and (max-width:899px){.grid.three{grid-template-columns:repeat(2,1fr)}}

footer.foot{padding:40px 0 56px;color:var(--muted);font-size:14px}
footer.foot .wrap{display:flex;flex-wrap:wrap;gap:14px 24px;align-items:center;justify-content:space-between;border-top:1px solid var(--line);padding-top:28px}
footer.foot a{color:var(--muted);text-decoration:none;font-weight:700}
footer.foot a:hover{color:var(--fg)}
footer.foot nav{display:flex;gap:20px;flex-wrap:wrap}
"""

LOGO_SVG = (  # same geometry as scripts/make_icons.py and dashboard/src/components/logo.tsx
    '<svg viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="16" fill="#1ed760"/><g fill="#000">'
    '<rect x="6.6" y="12" width="3.8" height="8" rx="1.9"/><rect x="11.6" y="8" width="3.8" height="16" rx="1.9"/>'
    '<rect x="16.6" y="10.5" width="3.8" height="11" rx="1.9"/><rect x="21.6" y="13.5" width="3.8" height="5" rx="1.9"/></g></svg>'
)

# Icon files served by main.py from app/static (made by scripts/make_icons.py).
ICON_FILES = {"favicon.ico": "image/x-icon", "icon.svg": "image/svg+xml", "apple-touch-icon.png": "image/png"}


def document(
    *, title: str, description: str = "", body: str, extra_css: str = "", meta: dict[str, str] | None = None
) -> str:
    """A full HTML page with the shared styles. `title`, `description` and `meta` (extra <meta name=...> tags,
    empty values skipped) are escaped; `body` is trusted HTML."""
    desc = f'<meta name="description" content="{html.escape(description)}">\n' if description else ""
    desc += "".join(
        f'<meta name="{html.escape(k)}" content="{html.escape(v)}">\n' for k, v in (meta or {}).items() if v
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        '<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)">\n'
        '<meta name="theme-color" content="#121212" media="(prefers-color-scheme: dark)">\n'
        '<link rel="icon" href="/favicon.ico" sizes="48x48">\n'
        '<link rel="icon" href="/icon.svg" type="image/svg+xml">\n'
        '<link rel="apple-touch-icon" href="/apple-touch-icon.png">\n'
        f"<title>{html.escape(title)}</title>\n{desc}"
        f"<style>{CSS}{extra_css}</style></head><body>\n{body}\n</body></html>"
    )


def top_nav(dashboard_url: str) -> str:
    d = html.escape(dashboard_url)
    return (
        '<header class="nav"><div class="wrap">'
        f'<a class="brand" href="/">{LOGO_SVG}Mannchaha</a>'
        '<nav class="nav-links"><a class="plain" href="/#how">How it works</a>'
        '<a class="plain" href="/privacy">Privacy</a>'
        '<a class="plain" href="/register">Register</a>'
        f'<a class="btn light sm" href="{d}">Contractor login</a></nav>'
        "</div></header>"
    )


def footer(dashboard_url: str) -> str:
    d = html.escape(dashboard_url)
    return (
        '<footer class="foot"><div class="wrap">'
        f'<a class="brand" href="/" style="font-size:16px;color:var(--fg)">{LOGO_SVG}Mannchaha</a>'
        f'<nav><a href="/register">Register</a><a href="/privacy">Privacy policy</a><a href="{d}">Dashboard</a></nav>'
        "</div></footer>"
    )


def dashboard_url(public_base_url: str) -> str:
    domain = public_base_url.split("://", 1)[-1].strip("/") or "mannchaha.com"
    return f"https://app.{domain}/"
