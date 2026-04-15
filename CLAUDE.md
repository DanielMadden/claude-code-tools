# claude-code-tools

A collection of CLI tools built for Claude to use during sessions.
These tools are in PATH (`~/bin/`) and available in every session.

## Available tools

### `sift` — HTML attribute extractor
Strips HTML noise and extracts a clean attribute/selector map.
Use this on any HTML file before reading it. Never read raw HTML directly.

```
sift [file.html]                   # parse file (default: structured output)
cat page.html | sift               # stdin
sift -m text file.html             # text content only, one per line
sift -m attrs file.html            # attribute key=value pairs, no tags
sift -m stripped file.html         # cleaned HTML with only relevant attrs
sift -m structured file.html       # selector map (default)
sift -f lwc- -f on file.html       # filter out prefixes before analysis
sift -e aria-label file.html       # force-enable a specific attr chip
sift -d class file.html            # force-disable a specific attr chip
sift --all file.html               # enable all chips (including prefix groups)
sift --list file.html              # show chip analysis, then exit
```

**Workflow:**
1. User saves HTML to a file (e.g. `pbpaste > /tmp/page.html`)
2. Claude runs `sift /tmp/page.html` — raw HTML never enters context
3. Claude works from the clean output

## Tool locations

| Tool | Source | Symlink |
|------|--------|---------|
| sift | `claude-code-tools/cct-sift/sift.py` | `~/bin/sift` |
