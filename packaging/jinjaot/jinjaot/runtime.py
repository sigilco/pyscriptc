"""jinjaot.runtime: the compile-native helper surface generated renderers use.

Everything here is ordinary compile-native Python in both worlds - the
generated template code calls these the way jinja2's runtime calls its
filters, except the whole surface is typed and subset-clean. HTML escaping
is jinja2's exact entity set; striptags the same regex-free scan markupsafe
effectively performs.
"""

from __future__ import annotations

from typing import List


def escape(text: str) -> str:
    """markupsafe's entity substitution, the five XML entities."""
    out = ""
    for ch in text:
        if ch == "&":
            out += "&amp;"
        elif ch == "<":
            out += "&lt;"
        elif ch == ">":
            out += "&gt;"
        elif ch == '"':
            out += "&#34;"
        elif ch == "'":
            out += "&#39;"
        else:
            out += ch
    return out


def striptags(text: str) -> str:
    """Tags drop, entities stay literal, interior whitespace collapses to
    single spaces - close enough to jinja2's striptags for the corpus."""
    out = ""
    depth = 0
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">":
            if depth > 0:
                depth -= 1
        elif depth == 0:
            out += ch
    collapsed = ""
    pending = False
    for ch in out:
        if ch == " " or ch == "\\t" or ch == "\\n" or ch == "\\r":
            pending = True
        else:
            if pending and collapsed:
                collapsed += " "
            pending = False
            collapsed += ch
    return collapsed.strip()


def join_strings(items: List[str], sep: str) -> str:
    out = ""
    first = True
    for item in items:
        if not first:
            out += sep
        first = False
        out += item
    return out
