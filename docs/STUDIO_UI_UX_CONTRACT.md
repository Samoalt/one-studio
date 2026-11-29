# STUDIO_UI_UX_CONTRACT

The approved interface patterns (Your Office design system, build 7 / 1.8.x). New screens use these; no redesigns
without an explicit decision.

## Structure
- **Shell:** the left navigation identifies the **office** (organisation), never a company.
  - Groups: Overview, Opportunities, My tenders, My companies, Action centre; Cost intelligence; Settings.
  - "Back to Studio" returns to the journey.
- **Company filter:** "All companies" by default on Overview, My tenders and Action centre. It narrows the view and never changes the office.
- **Page head:** an eyebrow (context), the H1 (the thing), one line of purpose, and actions on the right (one primary).
- **Output first:** a workstation shows the working output, then contributing components, then diagnostics under "Advanced".

## Components (`app/static/office/ui.css`, `app/templates/_ui.html`)
- Stat tiles, panels, chips, tab bars, toolbars and list items. Chips are shape-marked: status is never colour alone.
- Bar lists (`.mbars`) and column charts (`.mcols`): single-series magnitude in one hue, values printed as text, hover titles. The list doubles as the table view.
- Thumbnails and **the Universal Document Viewer**:
  - every internal document opens inline;
  - downloads are explicit (`download` attribute);
  - `data-page` and `data-hl` open at the source page and passage.

## Language (customer words, not engine words)
| Say | Not |
|---|---|
| "not answered yet" | "missing answer record" |
| "Complete your equipment information — 12 details" | 12 separate field findings |
| "Physical address" | `physical_address` |
| "These records may refer to the same company or tender" | "duplicate candidates" |
| "Studio could not complete its checks on this tender" | an engine exception |
| "Tender clarification open: …" with the pages | silently choosing one reading |

## Honesty rules
- Never show a figure without its source or basis. Show "Not stated" or "Not read yet" rather than a guess.
- Say what is demo or sample data, and which feed or document a figure came from, with its date.
- A complete-looking document is never presented as ready while release findings or critical clarifications are open.
