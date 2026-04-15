#!/usr/bin/env python3
"""
sift — HTML attribute extractor and stripper
Port of the HTML Lens (sift) TypeScript parser for CLI use.

Usage:
  sift [file.html]                  # parse file
  cat page.html | sift              # parse from stdin
  sift -f lwc- -f on file.html      # filter out prefixes before analysis
  sift -m text file.html            # output mode: text | attrs | structured | stripped
  sift --list                       # show attribute chip analysis, then exit

Output modes:
  structured (default)  selector map: <tag\\n  attr="val"\\n  [text]: "text"\\n>
  stripped              original HTML with only relevant attrs kept
  text                  just the text content of matching elements, one per line
  attrs                 just attr=value pairs, no tag wrappers
"""

import sys
import argparse
import re
from html.parser import HTMLParser
from typing import Optional


# ── Constants (mirrored from parser.ts) ───────────────────────────────────────

PROMINENT_THRESHOLD = 5   # attrs appearing this many times under a prefix get their own chip
MAX_PREFIX_DEPTH    = 3   # max nesting depth for prefix detection
MIN_PREFIX_MEMBERS  = 3   # minimum distinct attrs to qualify a prefix
REPEAT_THRESHOLD    = 2   # >2 occurrences → repeated, else unique


# ── HTML parsing (attribute counting) ─────────────────────────────────────────

class AttributeCollector(HTMLParser):
    """First pass: collect every attribute name, count, and up to 5 sample values."""

    VOID_ELEMENTS = {
        'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
        'link', 'meta', 'param', 'source', 'track', 'wbr',
    }

    def __init__(self, filter_prefixes: list[str]):
        super().__init__()
        self.filter_prefixes = filter_prefixes
        self.attr_counts: dict[str, int] = {}
        self.attr_values: dict[str, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        for name, value in attrs:
            if any(name.startswith(f) for f in self.filter_prefixes):
                continue
            self.attr_counts[name] = self.attr_counts.get(name, 0) + 1
            if name not in self.attr_values:
                self.attr_values[name] = []
            samples = self.attr_values[name]
            if len(samples) < 5 and value and value not in samples:
                samples.append(value)


# ── Prefix tree (mirrored from parser.ts) ─────────────────────────────────────

def extract_segment(attr_name: str, parent_prefix: str) -> Optional[str]:
    remainder = attr_name[len(parent_prefix):]
    m = re.match(r'^([a-zA-Z]{2,}[-_])', remainder)
    return m.group(1) if m else None


def build_prefix_tree(attr_names: list[str], parent_prefix: str, depth: int) -> list[dict]:
    if depth >= MAX_PREFIX_DEPTH:
        return []

    grouped: dict[str, list[str]] = {}
    for attr in attr_names:
        seg = extract_segment(attr, parent_prefix)
        if not seg:
            continue
        full_prefix = parent_prefix + seg
        grouped.setdefault(full_prefix, []).append(attr)

    nodes = []
    for full_prefix, matching_attrs in grouped.items():
        if len(matching_attrs) < MIN_PREFIX_MEMBERS:
            continue
        children = build_prefix_tree(matching_attrs, full_prefix, depth + 1)
        nodes.append({
            'prefix': full_prefix,
            'parent_prefix': parent_prefix,
            'depth': depth,
            'attrs': matching_attrs,
            'children': children,
        })

    return nodes


def chips_from_prefix_tree(
    nodes: list[dict],
    attr_counts: dict[str, int],
    attr_values: dict[str, list[str]],
) -> list[dict]:
    chips = []

    for node in nodes:
        total_count = sum(attr_counts.get(a, 0) for a in node['attrs'])
        chips.append({
            'key': node['prefix'],
            'category': 'prefix',
            'count': total_count,
            'sample_values': [],
            'enabled': False,   # prefix chips off by default
            'depth': node['depth'],
            'parent_prefix': node['parent_prefix'] or None,
        })

        chips.extend(chips_from_prefix_tree(node['children'], attr_counts, attr_values))

        covered_by_children = set()
        for child in node['children']:
            covered_by_children.update(child['attrs'])

        for attr in node['attrs']:
            if attr in covered_by_children:
                continue
            count = attr_counts.get(attr, 0)
            if count < PROMINENT_THRESHOLD:
                continue
            chips.append({
                'key': attr,
                'category': 'repeated',
                'count': count,
                'sample_values': attr_values.get(attr, []),
                'enabled': True,
                'depth': node['depth'] + 1,
                'parent_prefix': node['prefix'],
            })

    return chips


def parse_chips(html: str, filter_prefixes: list[str]) -> list[dict]:
    collector = AttributeCollector(filter_prefixes)
    collector.feed(html)
    attr_counts = collector.attr_counts
    attr_values = collector.attr_values

    all_attr_names = list(attr_counts.keys())
    prefix_tree = build_prefix_tree(all_attr_names, '', 0)

    prefix_covered: set[str] = set()
    for node in prefix_tree:
        prefix_covered.update(node['attrs'])

    chips = chips_from_prefix_tree(prefix_tree, attr_counts, attr_values)

    for attr, count in attr_counts.items():
        if attr in prefix_covered:
            continue
        category = 'repeated' if count > REPEAT_THRESHOLD else 'unique'
        chips.append({
            'key': attr,
            'category': category,
            'count': count,
            'sample_values': attr_values.get(attr, []),
            'enabled': True,
            'depth': 0,
            'parent_prefix': None,
        })

    def sort_key(c: dict):
        in_tree = c['category'] == 'prefix' or c.get('parent_prefix')
        cat_order = {'prefix': 0, 'repeated': 1, 'unique': 2}
        if in_tree:
            return (0, c['depth'], c['key'], 0)
        return (1, cat_order[c['category']], -c['count'], 0)

    chips.sort(key=sort_key)
    return chips


# ── Element-level traversal for output generation ─────────────────────────────

class ElementExtractor(HTMLParser):
    """Second pass: walk elements and collect tag / attrs / text for output generation."""

    SKIP_TAGS = {'svg', 'path'}
    VOID_ELEMENTS = {
        'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
        'link', 'meta', 'param', 'source', 'track', 'wbr',
    }

    def __init__(
        self,
        enabled_attrs: set[str],
        enabled_prefixes: set[str],
        filter_prefixes: list[str],
    ):
        super().__init__()
        self.enabled_attrs = enabled_attrs
        self.enabled_prefixes = enabled_prefixes
        self.filter_prefixes = filter_prefixes

        # stack: list of {'tag', 'relevant_attrs', 'text_parts', 'children_count'}
        self._stack: list[dict] = []
        self.elements: list[dict] = []   # completed elements

    def _attr_relevant(self, name: str) -> bool:
        if any(name.startswith(f) for f in self.filter_prefixes):
            return False
        if any(name.startswith(p) for p in self.enabled_prefixes):
            return True
        return name in self.enabled_attrs

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        relevant = {
            name: (value or '')
            for name, value in attrs
            if self._attr_relevant(name)
        }
        frame = {'tag': tag, 'relevant_attrs': relevant, 'text_parts': [], 'depth': len(self._stack)}

        if tag not in self.VOID_ELEMENTS:
            self._stack.append(frame)
        else:
            # void elements have no children or endtag
            if relevant:
                self.elements.append({'tag': tag, 'attrs': relevant, 'text': ''})

    def handle_endtag(self, tag: str) -> None:
        if not self._stack:
            return
        if self._stack[-1]['tag'] == tag:
            frame = self._stack.pop()
            text = ''.join(frame['text_parts']).strip()
            if frame['relevant_attrs']:
                self.elements.append({'tag': frame['tag'], 'attrs': frame['relevant_attrs'], 'text': text})

    def handle_data(self, data: str) -> None:
        if self._stack:
            # Only attribute direct text (not nested element text) to the parent
            self._stack[-1]['text_parts'].append(data)


# ── Output generators ──────────────────────────────────────────────────────────

def _extract_elements(
    html: str,
    enabled_attrs: set[str],
    enabled_prefixes: set[str],
    filter_prefixes: list[str],
) -> list[dict]:
    extractor = ElementExtractor(enabled_attrs, enabled_prefixes, filter_prefixes)
    extractor.feed(html)
    return extractor.elements


def generate_structured_map(
    html: str,
    enabled_attrs: set[str],
    enabled_prefixes: set[str],
    filter_prefixes: list[str],
) -> str:
    elements = _extract_elements(html, enabled_attrs, enabled_prefixes, filter_prefixes)
    blocks = []
    for el in elements:
        attr_lines = [f'  {k}="{v}"' for k, v in el['attrs'].items()]
        if el['text']:
            attr_lines.append(f'  [text]: "{el["text"]}"')
        blocks.append(f'<{el["tag"]}\n' + '\n'.join(attr_lines) + '\n>')
    return '\n\n'.join(blocks)


def generate_text_output(
    html: str,
    enabled_attrs: set[str],
    enabled_prefixes: set[str],
    filter_prefixes: list[str],
) -> str:
    elements = _extract_elements(html, enabled_attrs, enabled_prefixes, filter_prefixes)
    lines = [el['text'] for el in elements if el['text']]
    return '\n'.join(lines)


def generate_attrs_output(
    html: str,
    enabled_attrs: set[str],
    enabled_prefixes: set[str],
    filter_prefixes: list[str],
) -> str:
    elements = _extract_elements(html, enabled_attrs, enabled_prefixes, filter_prefixes)
    blocks = []
    for el in elements:
        lines = [f'{k}="{v}"' for k, v in el['attrs'].items()]
        if el['text']:
            lines.append(f'[text]: "{el["text"]}"')
        blocks.append('\n'.join(lines))
    return '\n\n'.join(blocks)


def generate_stripped_html(
    html: str,
    enabled_attrs: set[str],
    enabled_prefixes: set[str],
    filter_prefixes: list[str],
) -> str:
    """
    Rebuild the HTML keeping only enabled attributes.
    Uses a streaming rewrite approach since Python's html.parser is non-constructive.
    """

    class Stripper(HTMLParser):
        VOID_ELEMENTS = {
            'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
            'link', 'meta', 'param', 'source', 'track', 'wbr',
        }
        SKIP_TAGS = {'svg', 'path'}

        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.out: list[str] = []
            self._skip_depth = 0

        def _attr_keep(self, name: str) -> bool:
            if any(name.startswith(f) for f in filter_prefixes):
                return False
            if any(name.startswith(p) for p in enabled_prefixes):
                return True
            return name in enabled_attrs

        def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
            if tag in self.SKIP_TAGS:
                self._skip_depth += 1
                self.out.append(self.get_starttag_text() or '')
                return
            if self._skip_depth:
                self.out.append(self.get_starttag_text() or '')
                return
            kept = [(n, v) for n, v in attrs if self._attr_keep(n)]
            attr_str = ''
            if kept:
                parts = []
                for n, v in kept:
                    if v is None:
                        parts.append(n)
                    else:
                        parts.append(f'{n}="{v}"')
                attr_str = ' ' + ' '.join(parts)
            self.out.append(f'<{tag}{attr_str}>')

        def handle_endtag(self, tag: str) -> None:
            if tag in self.SKIP_TAGS and self._skip_depth:
                self._skip_depth -= 1
            self.out.append(f'</{tag}>')

        def handle_data(self, data: str) -> None:
            self.out.append(data)

        def handle_entityref(self, name: str) -> None:
            self.out.append(f'&{name};')

        def handle_charref(self, name: str) -> None:
            self.out.append(f'&#{name};')

        def handle_comment(self, data: str) -> None:
            self.out.append(f'<!--{data}-->')

    stripper = Stripper()
    stripper.feed(html)
    return ''.join(stripper.out)


# ── Chip listing (--list mode) ─────────────────────────────────────────────────

def print_chip_list(chips: list[dict]) -> None:
    cat_colors = {'prefix': '\033[33m', 'repeated': '\033[36m', 'unique': '\033[90m'}
    reset = '\033[0m'
    enabled_marker = '\033[32m●\033[0m'
    disabled_marker = '\033[90m○\033[0m'

    for chip in chips:
        indent = '  ' * chip['depth']
        marker = enabled_marker if chip['enabled'] else disabled_marker
        color = cat_colors.get(chip['category'], '')
        samples = ', '.join(chip['sample_values'][:3])
        sample_str = f'  [{samples}]' if samples else ''
        print(f"{indent}{marker} {color}{chip['key']}{reset}  ×{chip['count']}{sample_str}")


# ── Entry point ────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description='Strip and analyze HTML — port of HTML Lens (sift)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument('file', nargs='?', help='HTML file to parse (default: stdin)')
    parser.add_argument(
        '-f', '--filter', dest='filter_prefixes', action='append', default=[],
        metavar='PREFIX',
        help='Hard-exclude attributes starting with PREFIX before analysis (repeatable)',
    )
    parser.add_argument(
        '-m', '--mode', dest='mode', default='structured',
        choices=['structured', 'stripped', 'text', 'attrs'],
        help='Output mode (default: structured)',
    )
    parser.add_argument(
        '-e', '--enable', dest='enable', action='append', default=[],
        metavar='ATTR_OR_PREFIX',
        help='Enable a specific attribute or prefix chip (overrides defaults)',
    )
    parser.add_argument(
        '-d', '--disable', dest='disable', action='append', default=[],
        metavar='ATTR_OR_PREFIX',
        help='Disable a specific attribute or prefix chip (overrides defaults)',
    )
    parser.add_argument(
        '--list', action='store_true',
        help='Print chip analysis to stderr and exit (no output generated)',
    )
    parser.add_argument(
        '--all', action='store_true',
        help='Enable all chips (including prefix chips, which are off by default)',
    )

    args = parser.parse_args()

    # Read input
    if args.file:
        with open(args.file, 'r', encoding='utf-8', errors='replace') as fh:
            html = fh.read()
    else:
        html = sys.stdin.read()

    if not html.strip():
        sys.stderr.write('sift: no input\n')
        sys.exit(1)

    filter_prefixes = [f.lower() for f in args.filter_prefixes]

    # Compute chips
    chips = parse_chips(html, filter_prefixes)

    # Apply --all / --enable / --disable overrides
    explicit_enables  = set(args.enable)
    explicit_disables = set(args.disable)

    for chip in chips:
        if args.all:
            chip['enabled'] = True
        if chip['key'] in explicit_enables:
            chip['enabled'] = True
        if chip['key'] in explicit_disables:
            chip['enabled'] = False

    if args.list:
        print_chip_list(chips)
        sys.exit(0)

    enabled_attrs    = {c['key'] for c in chips if c['enabled'] and c['category'] != 'prefix'}
    enabled_prefixes = {c['key'] for c in chips if c['enabled'] and c['category'] == 'prefix'}

    if args.mode == 'structured':
        output = generate_structured_map(html, enabled_attrs, enabled_prefixes, filter_prefixes)
    elif args.mode == 'stripped':
        output = generate_stripped_html(html, enabled_attrs, enabled_prefixes, filter_prefixes)
    elif args.mode == 'text':
        output = generate_text_output(html, enabled_attrs, enabled_prefixes, filter_prefixes)
    elif args.mode == 'attrs':
        output = generate_attrs_output(html, enabled_attrs, enabled_prefixes, filter_prefixes)
    else:
        output = ''

    print(output)


if __name__ == '__main__':
    main()
