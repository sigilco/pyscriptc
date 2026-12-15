"""markdownnative: a compile-native markdown renderer, the static-site lane's
second piece (after jinjaot).

The same file runs in both worlds: interpreted under CPython/PyPy for the
debugging loop, lowered straight into the static binary by pyscriptc. The
guarantee the package makes is byte-identical output across the two worlds;
the conformance claim is the commonmark core subset documented below.

In scope (the shapes static-site content actually uses):
  ATX and setext headings, paragraphs, fenced and indented code blocks,
  blockquotes (nestable), unordered and ordered lists (nestable, lazy
  continuation), thematic breaks, links, images, autolinks, inline code,
  emphasis and strong, hard and soft line breaks, entity-escaped text.

Out of scope for v1 (the divergence contract): raw embedded HTML blocks,
reference-style links, tables, footnotes, smart punctuation, attribute
lists. Content using them renders degraded but never crashes. python-
markdown and commonmark differ among themselves on edge whitespace; the
oracle here is the spec's intent, not either implementation's bytes.
"""

ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}


def escape_text(text: str) -> str:
    out = ""
    for ch in text:
        rep = ESCAPES.get(ch)
        if rep is None:
            out += ch
        else:
            out += rep
    return out


def escape_attr(text: str) -> str:
    return escape_text(text)


def is_blank(line: str) -> bool:
    return line.strip() == ""


def fence_of(line: str) -> str:
    """The fence character of an opening or closing code fence, or empty.
    Three or more backticks or tildes lead the line; anything after the
    run is the info string (or, on a closer, nothing we care about)."""
    stripped = line.strip()
    if len(stripped) < 3:
        return ""
    ch = stripped[0]
    if ch != "`" and ch != "~":
        return ""
    count = 0
    for c in stripped:
        if c == ch:
            count += 1
        else:
            break
    if count < 3:
        return ""
    rest = stripped[count:]
    if rest == "" or rest.startswith(" "):
        return ch
    # an info string follows the opening fence directly, no space needed
    return ch


def fence_info(line: str) -> str:
    stripped = line.strip()
    if not stripped:
        return ""
    ch = stripped[0]
    count = 0
    for c in stripped:
        if c == ch:
            count += 1
        else:
            break
    rest = stripped[count:].strip()
    if rest.startswith("`") or rest.startswith("~"):
        return ""
    return rest


def hr_match(line: str) -> bool:
    stripped = line.strip()
    if len(stripped) < 3:
        return False
    ch = stripped[0]
    if ch != "-" and ch != "*" and ch != "_":
        return False
    count = 0
    for c in stripped:
        if c == ch:
            count += 1
        elif c != " ":
            return False
    return count >= 3


def atx_of(line: str) -> tuple[int, str] | None:
    stripped = line.lstrip()
    level = 0
    for ch in stripped:
        if ch == "#":
            level += 1
        else:
            break
    if level == 0 or level > 6:
        return None
    rest = stripped[level:]
    if rest != "" and not rest.startswith(" "):
        return None
    content = rest.strip()
    if content.endswith("#"):
        content = content.rstrip("#").rstrip()
    return level, content


def list_marker(line: str) -> tuple[bool, int, str, int] | None:
    """(ordered, number, rest, indent) for a list item line, or None."""
    indent = len(line) - len(line.lstrip())
    stripped = line.lstrip()
    if len(stripped) >= 2 and stripped[0] in "-*+" and stripped[1] == " ":
        return (False, 0, stripped[2:], indent)
    digits = ""
    i = 0
    while i < len(stripped) and stripped[i].isdigit():
        digits += stripped[i]
        i += 1
    if digits and i < len(stripped) - 1 and stripped[i] in ".)" and stripped[i + 1] == " ":
        return (True, int(digits), stripped[i + 2 :], indent)
    return None


def render_inline(text: str) -> str:
    """The inline pass: code spans, images, links, autolinks, strong, em,
    hard breaks (already newline-joined by the block pass)."""
    out = ""
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "`":
            j = text.find("`", i + 1)
            if j >= 0:
                out += "<code>" + escape_text(text[i + 1 : j]) + "</code>"
                i = j + 1
                continue
            out += "`"
            i += 1
            continue
        if ch == "!" and i + 1 < n and text[i + 1] == "[":
            close = text.find("](", i + 2)
            if close >= 0:
                end = text.find(")", close + 2)
                if end >= 0:
                    alt = escape_attr(text[i + 2 : close])
                    src = escape_attr(text[close + 2 : end])
                    out += '<img src="' + src + '" alt="' + alt + '" />'
                    i = end + 1
                    continue
            out += "!"
            i += 1
            continue
        if ch == "[":
            close = text.find("](", i + 1)
            if close >= 0:
                end = text.find(")", close + 2)
                if end >= 0:
                    label = render_inline(text[i + 1 : close])
                    href = escape_attr(text[close + 2 : end])
                    out += '<a href="' + href + '">' + label + "</a>"
                    i = end + 1
                    continue
            out += "["
            i += 1
            continue
        if ch == "<":
            end = text.find(">", i + 1)
            if end >= 0:
                inner = text[i + 1 : end]
                if inner.startswith("http://") or inner.startswith("https://"):
                    href = escape_attr(inner)
                    out += '<a href="' + href + '">' + escape_text(inner) + "</a>"
                    i = end + 1
                    continue
            out += "&lt;"
            i += 1
            continue
        if ch == "*" or ch == "_":
            if text[i : i + 2] == ch * 2:
                end = text.find(ch * 2, i + 2)
                if end > i + 2:
                    out += "<strong>" + render_inline(text[i + 2 : end]) + "</strong>"
                    i = end + 2
                    continue
            end = text.find(ch, i + 1)
            if end > i + 1 and not text[i + 1].isspace():
                out += "<em>" + render_inline(text[i + 1 : end]) + "</em>"
                i = end + 1
                continue
            out += escape_text(ch)
            i += 1
            continue
        if ch == "\n":
            if out.endswith("  ") or (len(out) >= 2 and out[-2:] == "\\"):
                out = out.rstrip(" ").rstrip("\\")
                out += "<br />\n"
            else:
                out += "\n"
            i += 1
            continue
        if ch == "\\" and i + 1 < n and text[i + 1] in "\\`*{}_[]()#+-.!":
            out += escape_text(text[i + 1])
            i += 2
            continue
        out += escape_text(ch)
        i += 1
    return out


def render_blocks(lines: list[str]) -> str:
    """The block pass over a slice of lines, recursive for quotes/lists."""
    out = ""
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if is_blank(line):
            i += 1
            continue
        fence = fence_of(line)
        if fence:
            info = fence_info(line)
            body = ""
            i += 1
            while i < n and fence_of(lines[i]) != fence:
                body += lines[i] + "\n"
                i += 1
            i += 1
            cls = ""
            if info:
                cls = ' class="language-' + escape_attr(info.split()[0]) + '"'
            out += "<pre><code" + cls + ">" + escape_text(body) + "</code></pre>\n"
            continue
        if line.startswith("    "):
            body = ""
            while i < n and (lines[i].startswith("    ") or is_blank(lines[i])):
                if is_blank(lines[i]):
                    body += "\n"
                else:
                    body += lines[i][4:] + "\n"
                i += 1
            out += "<pre><code>" + escape_text(body.rstrip("\n") + "\n") + "</code></pre>\n"
            continue
        heading = atx_of(line)
        if heading is not None:
            level, content = heading
            out += "<h" + str(level) + ">" + render_inline(content) + "</h" + str(level) + ">\n"
            i += 1
            continue
        if hr_match(line):
            out += "<hr />\n"
            i += 1
            continue
        if line.lstrip().startswith(">"):
            inner: list[str] = []
            while i < n and (
                lines[i].lstrip().startswith(">")
                or (
                    not is_blank(lines[i])
                    and fence_of(lines[i]) == ""
                    and atx_of(lines[i]) is None
                    and list_marker(lines[i]) is None
                    and not lines[i].lstrip().startswith(">")
                    and inner
                )
            ):
                stripped = lines[i].lstrip()
                if stripped.startswith(">"):
                    rest = stripped[1:]
                    if rest.startswith(" "):
                        rest = rest[1:]
                    inner.append(rest)
                elif not is_blank(lines[i]):
                    inner.append(lines[i])
                else:
                    break
                i += 1
            out += "<blockquote>\n" + render_blocks(inner) + "</blockquote>\n"
            continue
        marker = list_marker(line)
        if marker is not None:
            ordered, number, rest, base_indent = marker
            tag = "ol" if ordered else "ul"
            items: list[list[str]] = [[rest]]
            i += 1
            while i < n:
                if is_blank(lines[i]):
                    probe = i + 1
                    while probe < n and is_blank(lines[probe]):
                        probe += 1
                    probe_marker = list_marker(lines[probe]) if probe < n else None
                    if probe_marker is not None and probe_marker[0] == ordered and probe_marker[3] <= base_indent:
                        i = probe
                        continue
                    if probe < n and len(lines[probe]) - len(lines[probe].lstrip()) > base_indent:
                        items[-1].append("")
                        i += 1
                        continue
                    break
                nxt = list_marker(lines[i])
                if nxt is not None and nxt[3] <= base_indent:
                    if nxt[0] != ordered:
                        break
                    items.append([nxt[2]])
                    i += 1
                    continue
                indent = len(lines[i]) - len(lines[i].lstrip())
                if indent > base_indent:
                    items[-1].append(lines[i].lstrip())
                    i += 1
                    continue
                break
            out += "<" + tag + ">\n"
            for item in items:
                nested = False
                for sub in item:
                    if list_marker(sub) is not None:
                        nested = True
                        break
                extra = False
                if len(item) > 1:
                    for x in item[1:]:
                        if not is_blank(x):
                            extra = True
                if nested or extra:
                    body = render_blocks(item)
                    # tight-list unwrap: the leading paragraph of an item
                    # renders bare, nested blocks keep their structure
                    if body.startswith("<p>"):
                        close = body.find("</p>\n")
                        if close >= 0:
                            body = body[3:close] + "\n" + body[close + 5 :]
                    out += "<li>" + body.rstrip("\n") + "</li>\n"
                else:
                    out += "<li>" + render_inline(item[0]) + "</li>\n"
            out += "</" + tag + ">\n"
            continue
        # paragraph, with setext-heading detection on the second line
        para = line.lstrip()
        i += 1
        is_setext = False
        while i < n and not is_blank(lines[i]):
            stripped = lines[i].strip()
            all_eq = stripped != ""
            for c in stripped:
                if c != "=":
                    all_eq = False
            all_dash = stripped != ""
            for c in stripped:
                if c != "-":
                    all_dash = False
            if all_eq:
                out += "<h1>" + render_inline(para) + "</h1>\n"
                i += 1
                is_setext = True
                break
            if all_dash and len(stripped) >= 2:
                out += "<h2>" + render_inline(para) + "</h2>\n"
                i += 1
                is_setext = True
                break
            if atx_of(lines[i]) is not None or fence_of(lines[i]) or hr_match(lines[i]):
                break
            if lines[i].lstrip().startswith(">") or list_marker(lines[i]) is not None:
                break
            para += "\n" + lines[i].lstrip()
            i += 1
        if is_setext:
            continue
        out += "<p>" + render_inline(para) + "</p>\n"
    return out


def render(text: str) -> str:
    """The document entry: markdown text in, html out, byte-identical in
    both worlds."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    return render_blocks(lines).rstrip("\n") + "\n"
