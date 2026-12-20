# DESIGN.md — CRYO // PHANTOM RAID DECK

## 1. Visual Direction & Philosophy

**CRYO // PHANTOM RAID DECK** rejects conventional enterprise admin dashboards in favor of a stylized **Persona 5 × Borderlands comic-raid tactical menu**.

Because CryoColab is a personal entertainment and AI tinkering rig for summoning short-lived Google Colab GPUs (`L4`, `T4`, `G4`, `A100`, `H100`) and aggressively dropping back to `0 CU` when idle, every metric and action maps naturally to RPG combat HUD metaphors:
- **Remaining CU Balance** is rendered as a high-contrast **SP Gauge (`剩余 CU / SP 槽`)** with diagonal energy stripes and animated number rolling.
- **9-Stage Remote Bootstrap (`apt` → `ready`)** is rendered as a **9-cell skewed combo charge meter (`combo-meter`)**, pulsing red on the active bootstrap step and locking cyan as stages complete.
- **Force Destroy (`强行中断销毁` / `销毁`)** is treated as an emergency tactical abort rather than a buried secondary menu item, giving users an unmistakable red panic lever when a cold start stalls.

## 2. Color & Surface Tokens

All colors are defined as CSS custom properties on `:root` in `cryo_colab/web_page.py`:

| Token | Value | Role |
| :--- | :--- | :--- |
| `--theme` | `#d90429` (Colab) / `#005bbb` (Kaggle) | Active provider stage backdrop, form shadow, active combo segment, and modal header |
| `--theme-split` | `#b30221` (Colab) / `#003f88` (Kaggle) | `125deg` split halftone stage shadow |
| `--accent` (`--yellow`) | `#ffbe0b` (Colab) / `#20beff` (Kaggle) | Tactical highlight, SP gauge card, port stamp, and active tab contrast ink |
| `--cyan` | `#00f5d4` (Colab) / `#7bf1a8` (Kaggle) | Active tunnel / running status, SP fill bar, launch (`启动 !`) & focus ring |
| `--cyan-ink` | `#003b36` (Colab) / `#052e16` (Kaggle) | Deep foreground ink paired with `--cyan` fills for WCAG AA/AAA contrast |
| `--red` | `#d90429` | Semantic danger, error cards, and emergency abort (`销毁`) fill across both themes |
| `--red-dark` | `#9b021d` | High-contrast danger link & error ink on warm paper |
| `--ink` | `#0b090a` | Heavy comic ink borders (`3px`–`4px`), hard offset shadows, HUD header chassis |
| `--paper` | `#fbf8f1` | Warm newsprint card & gauge surface (avoids sterile `#ffffff` glare) |
| `--paper-dim` | `#ece4d3` | Secondary chip, URL slot, and ghost control surface |

### Background Treatment
The page body layers a drifting comic Ben-Day halftone dot matrix (`radial-gradient(rgba(11,9,10,0.26) 2px, transparent 2.4px)`) over a `125deg` split crimson backdrop (`#d90429` / `#b30221`), keeping all interactive reading surfaces grounded on opaque `--paper` or `--ink` plates.

## 3. Typography & Hierarchy

- **Display / Telemetry Numerals (`--comic`)**: `'Bangers', 'Noto Sans SC', sans-serif` — used for the ransom-cut masthead (`CRYO // PHANTOM DECK`), full-screen All-Out Cut-In banners (`ALL-OUT RAID !!`, `FORCE ABORT !!`), and tabular HUD numerals (`42.80 CU`, `15.35 /HR`).
- **UI & Chinese Copy (`--sans`)**: `'Noto Sans SC', -apple-system, BlinkMacSystemFont, sans-serif` (`500 / 700 / 900`) — ensures crisp legibility for status explanations (`status_detail`), form labels, and sticky-note project remarks (`备注信息`).
- **Technical Identifiers (`--mono`)**: System monospace stack — used for app slugs, GPU/port chips, shell launch commands (`$ start_cmd`), and raw `colab` CLI snapshots.

## 4. Layout & Component Architecture

1. **Top Tactical HUD (`.hud-banner`)**:
   - Slightly canted (`rotate(-0.35deg)`) black ink chassis with an `8px` offset yellow drop shadow.
   - Contains 4 interactive skewed (`skewX(-6deg)`) `<button class="gauge-box">` telemetry controls with counter-skewed inner content (`skewX(6deg)`):
     - `Colab 总状态 (#g-all)`: Resets squad list filter to show all contracts.
     - `启动中的任务 (#g-starting)`: Filters squad list to bootstrapping / auth-pending tasks.
     - `剩余 CU (SP 槽) (#g-cu)`: Toggles the raw CLI reconnaissance drawer (`#raw-panel` for `colab usage` & `colab sessions`).
     - `每小时消耗 CU (#g-rate)`: Filters squad list to actively CU-consuming instances.
2. **Left Summon Panel (`.summon-panel`, `minmax(310px, 340px)`)**:
   - Dedicated contract-import form with multi-line `<textarea id="src">` supporting `.ipynb` URLs, local paths, or multi-line inline JSON, GPU override, expose mode (`local` / `trycloudflare`), project note (`#note`), and optional AI parsing.
3. **Right Squad Deck (`main.comic-panel`, `minmax(0, 1fr)`)**:
   - Displays `.raid-card` rows with 5 clear zones:
     1. **Fighter Identity**: Skewed ink nameplate, GPU chip, and port chip.
     2. **Runtime State**: Skewed status stamp, comic speech-bubble `status_detail`, 9-stage combo meter, optional Google Drive auth link, and clickable `$ start_cmd` button (copies full launch command to clipboard).
     3. **Sticky Note (`备注信息 // NOTE`)**: Yellow memo block (`#fff6cc`) editable via clicking the memo text or `改备注` (`POST /api/note/{app_name}`).
     4. **Portal Endpoints**: Access mode badge plus clickable `local` (`window.location.hostname` substituted for `0.0.0.0`) and `trycloudflare` tunnel links.
     5. **Tactical Actions**: Context-aware primary button (`启动 !` / `关闭` / `已完成授权，继续`), prominent crimson `强行中断销毁` / `销毁`, `查看` (opens `#inspector` JSON dossier), and `删除`.

### Responsive Breakpoints
- `> 1360px`: Full 5-column `.raid-card` horizontal squad layout alongside the sticky left summon panel.
- `<= 1360px`: Card portals and action buttons wrap cleanly into a second row inside each `.raid-card` with zero horizontal clipping.
- `<= 1080px`: HUD gauges shift to `2×2`; `.arena` stacks Add Project above Project List.
- `<= 680px`: Single-column mobile layout (`1fr`).

## 5. Motion & Honest Affordance Choreography

- **Honest Affordance Rule**: Only genuinely interactive controls (`<button>`, `<a>`, `<input>`, `<select>`, `<textarea>`, `.ai-toggle`) carry hover elevation or highlight transitions. Static display elements (`.ransom-title`, `.raid-card` frame, chips, status stamps) remain steady with zero fake hover movement, and native OS cursor behavior is preserved without custom cursor overlays.
- **Masthead Dual-Card Deck Switcher (`#deck-switch`)**: Two physical stacked comic cards (`CRYO // COLAB DECK` crimson and `CRYO // KAGGLE T4x2` cobalt-cyan) occupy the same `inline-grid` slot with a live running-instance pip on each card. Clicking triggers a `360ms cubic-bezier(0.16, 1, 0.3, 1)` two-card flick-and-draw shuffle (`card-flick-out` / `card-draw-in`), switches `body[data-deck]` theme tokens, scopes the HUD gauges and project list to that provider, and falls back to an instant non-spatial state swap under `prefers-reduced-motion`.
- **Full-Screen Cut-In Banner (`#cutin-stage`) & Screen Jolt (`screen-jolt`)**: High-commitment cloud actions (`启动 !`, `强行中断销毁`, `关闭`, `刷新战况`, validated `解析并缔结契约 !`, `删除`) slash a `-5deg` comic banner across the viewport (`260ms cubic-bezier(0.16, 1, 0.3, 1)`) paired with a `240ms` chassis jolt. Lightweight UI toggles (filters, note editing, dossier inspection) stay crisp without full-screen banners or particle bursts.
- **2D Canvas Comic Shard & Onomatopoeia Engine (`#fx-canvas`)**: Spawns inked polygon shards and comic callouts (`TAKE OVER!`, `SMASH!!`) exclusively on committed raid/abort/summon actions.
- **Staggered Squad Deal**: Squad cards deal in cleanly with `card-deal` (`45ms` stagger capped at `200ms`).
- **Reduced Motion Compliance**: `@media (prefers-reduced-motion: reduce)` and `window.matchMedia("(prefers-reduced-motion: reduce)")` disable canvas bursts, screen jolts, and number rolling.

## 6. Hard Engineering Guardrails

- **Zero `innerHTML`**: Every dynamic node in `cryo_colab/web_page.py` is constructed exclusively via `document.createElement`, `textContent`, and `replaceChildren`.
- **350-Line Source Budget**: `cryo_colab/web_page.py`, `cryo_colab/web_console.py`, and `cryo_colab/config.py` each remain strictly `<= 350` lines (enforced by `tests/test_cryo_colab.py`).
