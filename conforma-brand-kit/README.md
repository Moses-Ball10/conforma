# Conforma — Brand kit

Logo: **La Loupe**. The C is a magnifying glass that examines the document; the green check coming out of it is the verdict: valid.

## Folder contents

| Folder | What's inside | Who uses it |
| --- | --- | --- |
| `svg/logo/` | Full logo: horizontal, horizontal + Arabic, stacked. Each in color, white, black | Designer, web, print |
| `svg/mark/` | The symbol alone (no text) | Designer, social media avatars |
| `svg/app-icon/` | App icon (square and rounded), Android adaptive icon layers | App developer |
| `svg/favicon/` | `favicon.svg` (heavier strokes for small sizes) | Web developer |
| `png/logo/` | PNG of every logo, transparent, 600 / 1200 / 2400 px wide | Docs, slides, social media |
| `png/mark/` | PNG of the symbol, transparent, 256 / 512 / 1024 px | Avatars, profile pictures |
| `png/app-icon/ios/` | iOS icons 20 → 1024 px (no transparency, as Apple requires) | iOS developer |
| `png/app-icon/android/` | Launcher icons mdpi → xxxhdpi, Play Store 512, adaptive foreground/background 432 | Android developer |
| `png/favicon/` | `favicon.ico` (16/32/48), PNG 16/32/48/192/512, `apple-touch-icon-180.png` | Web developer |
| `tokens/` | Colors, fonts and radii as CSS variables and JSON | Developer, designer |

All text in the SVG files is converted to outlines, so the logo looks right without the fonts installed.

## Colors

| Name | Hex | Use |
| --- | --- | --- |
| Navy | `#13294B` | Primary: logo, headings, main buttons |
| Green | `#19A974` | "Valid / approved": the check mark, success states |
| Green on dark | `#2BD18A` | The green on navy backgrounds |
| Slate | `#5A6573` | Secondary text, Arabic name under the logo |
| Surface | `#F3F5F8` | App background |
| White | `#FFFFFF` | Cards, logo on dark backgrounds |

Status colors for check results: valid `#19A974`, warning `#E8A317`, error `#D64545`.
Keep green for "valid" only, so users learn that green always means the document passed.

## Typography

- **Latin (French / English):** Manrope. The logo uses ExtraBold (800). Use 400–700 in the app.
- **Arabic:** IBM Plex Sans Arabic, 400–700.

Both are free on Google Fonts (links in `tokens/tokens.json`).

## Logo rules

- **Clear space:** keep empty space around the logo at least the width of the check mark's short stroke (≈ the height of the letter "o").
- **Minimum size:** horizontal logo 120 px wide on screen (30 mm in print); symbol alone 24 px. Below 32 px use the favicon version.
- **Backgrounds:** color version on white or light backgrounds; white version on navy or photos; black version for one-color printing (stamps, fax, engraving).
- **Don't:** change the colors, stretch or rotate the logo, add shadows or gradients, rewrite the name in another font, or put the color version on a dark background.

## For the app developer

- **iOS:** drop `png/app-icon/ios/AppIcon-1024.png` into the Xcode asset catalog (single-size), or use all sizes for older setups.
- **Android:** use the two `ic_launcher_*-432.png` layers (or the SVGs in `svg/app-icon/`) with Image Asset Studio for the adaptive icon; `ic_launcher-*.png` are the legacy icons; `play-store-512.png` is for the Play Console.
- **Web:**
  ```html
  <link rel="icon" href="/favicon.ico" sizes="any">
  <link rel="icon" href="/favicon.svg" type="image/svg+xml">
  <link rel="apple-touch-icon" href="/apple-touch-icon-180.png">
  ```
- **Splash screen:** navy `#13294B` background, white symbol (`conforma-mark-white.svg`) centered at about 30% of the screen width.
- **Styling:** import `tokens/tokens.css` and use the variables (`var(--cf-navy)` …).
