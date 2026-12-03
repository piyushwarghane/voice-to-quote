# Mannchaha design system

The look of the dashboard (`dashboard/`) and the public pages (`backend/app/site.py`, `privacy.py`, the
`/pay/{token}` page in `main.py`). Inspired by the getdesign.md "Spotify" DESIGN.md (dark media-app
style), adapted to our brand. Never copy another company's name, logo or artwork.

## Principles
- **Dark first, light too.** Dark mode is the default on the dashboard; users switch light / dark / system
  in the sidebar (desktop) or the sun/moon button (phone). Public pages follow the device setting.
- **Content gives colour, the UI stays grey.** Surfaces are shades of near-black (dark) or light grey
  (light). Depth comes from shade, not borders.
- **One accent: green `#1ed760`.** For primary actions, the active nav item and money owed to the
  contractor. Never as decoration. On white, green *text* uses `--brand-ink` (`#117a37`) for contrast.
- **Pills and circles.** Buttons, inputs, filters and badges are fully rounded. Cards are 8 px (`rounded-lg`).
- **Bold, compact type.** Figtree (dashboard) / system stack (public pages). Headings 800–900 weight with
  tight tracking; labels are 11–12 px bold uppercase with wide tracking. Big buttons (`size="lg"`) are uppercase.
- **Mobile first.** Phones get a top bar + bottom tab bar; `md` and up get the two-panel sidebar on a
  black frame. Tap targets are at least 36 px.

## Tokens (`dashboard/src/app/globals.css`)
| Token | Dark | Light | Use |
|---|---|---|---|
| `frame` | `#000` | `#e8e8e8` | Behind the rounded panels |
| `background` | `#121212` | `#fff` | Panels, page |
| `card` / `surface` | `#181818` | `#f6f6f6` | Cards, lists |
| `surface-hover` | `#282828` | `#ececec` | Row / card hover, active nav |
| `secondary` / `muted` | `#1f1f1f` | `#ececec` | Inputs, chips |
| `muted-foreground` | `#b3b3b3` | `#5e5e5e` | Secondary text |
| `primary` | `#1ed760` | `#1ed760` | Green buttons (black text) |
| `brand-ink` | `#1ed760` | `#117a37` | Green text and links |
| `destructive` | `#f3727f` | `#d42a3c` | Errors |
| `--good` / `--info` / `--warn` | green / `#539df5` / `#ffa42b` | darker versions | Status badges |
| `shadow-lift` / `shadow-float` | `0 8px 8px /.3`, `0 8px 24px /.5` | | Cover tiles; dialogs, floating buttons |

Cover tiles (quote = green gradient, invoice = blue; shortcut tiles orange/red) stand in for album art.
The public pages use the same values as CSS variables in `backend/app/web_style.py`.

## Components
- `Button`: `default` green pill (scales up on hover), `outline` (grey ring), `secondary`, `ghost`, `link`.
- `Input` / `NativeSelect`: filled pill (`bg-secondary`), border appears on hover, white border on focus.
- `Card`: no ring, `bg-card`, `rounded-lg`; titles bold.
- Lists (`QuoteList`, payments): track-list rows, rounded hover, no dividers.
- `PageHeader`: 3xl–4xl extra-bold title. `SectionTitle`: xl bold with an uppercase "show all" link.
- `ThemeSwitch` / `ThemeButton` (`components/theme-toggle.tsx`), `Logo` (`components/logo.tsx`).
