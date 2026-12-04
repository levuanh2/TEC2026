# "Phù Sa" visual redesign (2026-12-02)

The user approved the "Phù Sa" design proposal and asked for it on the Web
(Management and the Farmer web experience, since farmers also sign in on the
web) and on Flutter Android. This is a presentation-only change. API, auth,
business rules, routes and test-asserted copy are unchanged. There are no
backend, schema or deployment changes.

## Principles

| Rule | What it means on screen |
|---|---|
| Neutral paper, ink text | Workspace `#F3F4F0`, text `#101915`, white cards with thin rules, no shadows. |
| One focal panel per page | The only dark surface (forest `#0F3D2E`) holds the figure or context that matters most. It uses a paddy-field line texture (SVG on web, `CustomPainter` on Flutter) instead of a stock photo. |
| Green means "act" | `#157347` is the primary button and link colour. "Done" status uses the positive role colour, never the forest. |
| Grain gold means "you are here / do this" | `#E0A21B` marks the active sidebar item (dot), the next-action card, the CTA on the focal panel and the MRV bottleneck. |
| Figures are honest | Figures come only from data the page already read. An unknown value shows "—" with `aria-label="Chưa có số liệu"`, never 0. |
| Status needs more than colour | Every chip carries an icon or text as well as a colour. |

## Web (web-dashboard)

- `src/theme.css` holds the Phù Sa token block, which overrides the older
  oklch block (kept so the cascade can be compared). The aliases in
  `styles.css` and `farmer/tokens.css` still point at `--ac-work` / `--ac-cta`.
- `src/visual-refresh.css` is the shell and surface layer:
  - light sidebar, with the active row as an ink slab plus a grain dot;
  - translucent white top bar;
  - focal panel (`.ph-focal*`), MRV pipeline (`.ph-mrv*`);
  - Farmer overrides: gold next-action card, large centred quick-log tiles,
    light bottom nav on phones;
  - login retuned to forest/gold.
- `src/components/PhuSa.tsx` provides `FocalPanel`, `PaddyTexture` and
  `MrvPipeline`. In `MrvPipeline`, the bottleneck is the stage with the largest
  drop from the stage before it.
- Management overview (`pages/operations.tsx`):
  - The focal panel shows the cooperative's production-weighted carbon
    intensity: Σ CO₂e ÷ Σ yield, over seasons that have a calculated result.
    Next to it are seasons calculated / t CO₂e / seasons tracked, and a
    "Việc làm ngay" (do now) side panel.
  - The 5-stage season → MRV pipeline follows it. A stage shows "—" while its
    source is loading or failed.
- Farmer home (`farmer/pages/Home.tsx`):
  - the season context sits in the focal panel;
  - "Ghi nhanh công việc" (quick log) shows six large tiles: Gieo sạ, Bón phân,
    Tưới nước, Thuốc BVTV, Rơm rạ, Thu hoạch (sowing, fertiliser, watering,
    pesticide, straw, harvest);
  - on phones the bottom nav is light, with large tap targets.
- Removed the unused photo banner `FieldBanner`.

## Flutter Android (app)

- `lib/design/tokens.dart` has the same palette. Token names are unchanged, so
  screens did not need edits. `brandGold` is the grain gold; `forest` and
  `grain` are new aliases.
- Header and bottom navigation are light (white with a thin rule). The selected
  tab uses a grain-soft indicator with ink icon and label.
- `FocalPanel` + `PaddyTexturePainter` (`brand_surfaces.dart`).
  `MetricCard(hero: true)` now renders on the focal panel; it is used for the
  carbon result screen's hero figure.
- Home tab:
  - greeting;
  - season context in the focal panel (the slogan is a small eyebrow; "Đổi" /
    "Chọn ngay" change the season);
  - the gold "Việc nên làm" (do next) card;
  - large centred quick-log tiles;
  - cards are flat (no elevation).

## Verification (2026-12-02)

- Web:
  - `npx tsc -b` passes.
  - `npx vitest run`: 834/834. `brandGreen.test.ts` was rewritten for the
    Phù Sa policy. `opsQueueIncomplete.dom.test.tsx` now counts "—" per region:
    5 tiles and 4 focal figures.
  - `npm run build` passes.
  - Playwright mock suite: 129/129. Some gates encoded the superseded
    2026-11 rules and now follow Phù Sa:
    - the rail is the white `--ac-sidebar`;
    - the active row is an ink slab with a grain bar of at least 3×20 px;
    - the sidebar focus ring uses `--ac-focus`, because grain is under 3:1 on
      white;
    - each page has at most one dark panel, and it must be `.ph-focal`;
    - the farmer home has exactly one quick-log grid, which is tiles rather
      than filled buttons, so it still has one primary action;
    - the forest never fills a workspace control.
- Flutter:
  - `flutter analyze`: no issues.
  - `flutter test`: 493/493.
  - Screenshots via
    `flutter test test/visual_refresh_test.dart --dart-define=UI_SCREENSHOTS=true`
    land in `app/build/ui-refresh/`.
