"""ininative: the configparser-shaped ini core, compile-native in both worlds.

The second stdlib-adjacent lane the showcase-tier migrations need (meson's
machine files, aws-cli's ~/.aws/config, tox/poetry config). ini parsing is
a line-oriented string scan - the typed-transform shape - so the package
rule covers it with zero compiler work.

Scope mirrors configparser's defaults: sections in brackets, `key = value`
and `key: value`, `#` and `;` comments, empty-value keys, continuation
lines (indented past the key), case-insensitive keys, DEFAULT section
fallback. Interpolation is OFF (the `raw` shape) - the compile-native
consumer wants the honest stored value, and interpolation is a layer a
caller can add on the typed result.
"""

from __future__ import annotations

import sys


class Section:
    """One section's ordered key-value pairs."""

    keys: list[str]
    values: list[str]

    def __init__(self) -> None:
        self.keys: list[str] = []
        self.values: list[str] = []

    def get(self, key: str) -> str:
        want = key.lower()
        i = 0
        for existing in self.keys:
            if existing.lower() == want:
                return self.values[i]
            i += 1
        return ""

    def has(self, key: str) -> bool:
        want = key.lower()
        for existing in self.keys:
            if existing.lower() == want:
                return True
        return False

    def set(self, key: str, value: str) -> None:
        want = key.lower()
        i = 0
        for existing in self.keys:
            if existing.lower() == want:
                self.values[i] = value
                return
            i += 1
        self.keys.append(key)
        self.values.append(value)


class IniFile:
    """The parsed document: ordered sections, DEFAULT fallback reads."""

    names: list[str]
    sections: list[Section]
    default: Section

    def __init__(self) -> None:
        self.names: list[str] = []
        self.sections: list[Section] = []
        self.default = Section()

    def _index_of(self, name: str) -> int:
        i = 0
        for existing in self.names:
            if existing == name:
                return i
            i += 1
        return -1

    def has_section(self, name: str) -> bool:
        return self._index_of(name) >= 0

    def section(self, name: str) -> Section:
        idx = self._index_of(name)
        if idx < 0:
            sec = Section()
            self.names.append(name)
            self.sections.append(sec)
            return sec
        return self.sections[idx]

    def get(self, section: str, key: str) -> str:
        """configparser's read: the section's value, or the DEFAULT
        fallback, or the empty string for a miss."""
        idx = self._index_of(section)
        if idx >= 0:
            sec = self.sections[idx]
            if sec.has(key):
                return sec.get(key)
        return self.default.get(key)


def parse(text: str) -> IniFile:
    """Parse the ini document - configparser's line semantics.

    A continuation line indents deeper than its key line; section headers
    are bracketed alone on the line; comments are full-line or, after a
    value, inline when whitespace-separated.
    """
    out = IniFile()
    current: Section = out.default
    last_key_indent = -1
    pending_key = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line == "":
            continue
        if line.startswith("#") or line.startswith(";"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if line.startswith("["):
            if line.endswith("]"):
                name = line[1 : len(line) - 1].strip()
                if name.upper() == "DEFAULT":
                    current: Section = out.default
                else:
                    current = out.section(name)
                last_key_indent = -1
                pending_key = ""
                continue
        if indent > 0 and last_key_indent >= 0 and indent > last_key_indent and pending_key != "":
            # continuation: joins onto the pending key's value
            prior = current.get(pending_key)
            if prior == "":
                current.set(pending_key, line)
            else:
                current.set(pending_key, prior + "\n" + line)
            continue
        key = ""
        value = ""
        eq = line.find("=")
        colon = line.find(":")
        at = -1
        if eq > 0 and colon > 0:
            if eq < colon:
                at = eq
            else:
                at = colon
        elif eq > 0:
            at = eq
        elif colon > 0:
            at = colon
        found = at > 0
        if found:
            key = line[:at].strip()
            value = line[at + 1 :].strip()
        if not found:
            # empty-value key (configparser's allow_no_value shape)
            key = line.strip()
            value = ""
        if key != "":
            # inline comments strip when whitespace-separated off the value
            if value != "":
                for marker in (" #", " ;"):
                    cut = value.find(marker)
                    if cut >= 0:
                        value = value[:cut].rstrip()
            current.set(key, value)
            pending_key = key
            last_key_indent = indent
    return out


def parse_file(path: str) -> IniFile:
    with open(path, encoding="utf-8") as fh:
        return parse(fh.read())


def main(argv: list[str]) -> int:
    """CLI receipt: parse the fixture document, print the canonical probe."""
    doc = (
        "# a comment\n"
        "[core]\n"
        "indent_style = space\n"
        "continuation = first\n"
        "    second line joins\n"
        "emptykey =\n"
        "barekey\n"
        "CaseKey = MiXeD\n"
        "\n"
        "[build]\n"
        "; another comment\n"
        "debug = true # inline comment strips\n"
        "path = /tmp/x ; same\n"
        "\n"
        "[DEFAULT]\n"
        "fallback = yes\n"
    )
    if len(argv) > 1:
        ini = parse_file(argv[1])
    else:
        ini = parse(doc)
    print("sections:", len(ini.names))
    for name in ini.names:
        print("section:", name)
    print("core.indent_style:", ini.get("core", "indent_style"))
    print("core.continuation:", ini.get("core", "continuation").replace("\n", "\\n"))
    print("core.emptykey:", "[" + ini.get("core", "emptykey") + "]")
    print("core.barekey:", "[" + ini.get("core", "barekey") + "]")
    print("core.casekey:", ini.get("core", "casekey"))
    print("build.debug:", ini.get("build", "debug"))
    print("build.path:", ini.get("build", "path"))
    print("build.fallback:", ini.get("build", "fallback"))
    print("miss:", "[" + ini.get("build", "nosuch") + "]")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
