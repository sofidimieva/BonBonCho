# The Bonboncho Times (EE05 Daily Pipeline)

Automated daily 12-page **800×480 1-bit monochrome** newspaper generator for the **Seeed Studio EE05** (XIAO ESP32-S3 + 4.26" SSD1677 ePaper display).

## What Gets Generated
- `out/page_01.png`: Front page (*The Bonboncho Times* with swirls, `ИЗДАНИЕ № N`, Bulgarian subtitle, and two-column index: **БОНБОНЧО ИЗ СВЕТА** 1–5 & **БОНБОНЧО ИЗ БЪЛГАРИЯ** 6–10).
- `out/page_02.png` – `out/page_06.png`: 5 stories from *The Economist* (1 per page).
- `out/page_07.png` – `out/page_11.png`: 5 Bulgaria-focused stories from *Capital* (1 per page).
- `out/page_12.png`: Random Geography/History Q&A story.
- `state.json`: Starts at `{"edition": 1}` and increments only after validation succeeds.

## GitHub Actions Setup
1. Push this repository to GitHub.
2. Go to **Settings → Secrets and variables → Actions → New repository secret** and add `GEMINI_API_KEY`.
3. Optionally add a repository variable `GEMINI_MODEL` (defaults to `gemini-2.5-flash`).
4. Enable **Actions → Daily Bonboncho Edition** and run it manually once via **Run workflow** to verify.

## Pulling Images on the EE05
Once GitHub Actions commits `out/page_01.png` through `out/page_12.png`, your XIAO ESP32-S3 can fetch them over Wi-Fi from the raw GitHub URLs (or GitHub Pages) once per morning and use onboard `KEY1` / `KEY2` / `KEY3` to flip pages.
