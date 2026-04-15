# cct-sift

CLI port of [HTML Lens (sift)](../../../sift) for use by Claude during sessions.

## What it does
Parses HTML and extracts a clean attribute map, eliminating framework noise
(LWC, SLDS, Tailwind, etc.) so only semantically useful selectors remain.

## Output modes
| Mode | Description |
|------|-------------|
| `structured` (default) | `<tag\n  attr="val"\n  [text]: "text"\n>` — full selector map |
| `stripped` | original HTML with only enabled attrs kept |
| `text` | text content of matching elements, one per line |
| `attrs` | `attr="value"` pairs only, no tag wrappers |

## Key flags
| Flag | Description |
|------|-------------|
| `-f PREFIX` | Hard-exclude attrs with this prefix before analysis (repeatable) |
| `-m MODE` | Output mode |
| `-e ATTR` | Force-enable a chip |
| `-d ATTR` | Force-disable a chip |
| `--all` | Enable all chips including prefix groups |
| `--list` | Print chip analysis to stderr and exit |

## Algorithm (mirrors parser.ts)
- Scans all elements, counts attribute occurrences
- Detects hierarchical prefix groups (min 3 members, up to 3 levels deep)
- Prefix chips: **disabled by default** (framework noise)
- Attrs appearing >2 times: **repeated** — enabled by default
- Attrs appearing 1-2 times: **unique** — enabled by default
- Attrs appearing 5+ times under a prefix: promoted to their own chip, enabled

## Source
`sift.py` — pure Python, no dependencies beyond stdlib.
Symlinked to `~/bin/sift`.
