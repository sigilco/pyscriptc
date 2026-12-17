"""tui.genui - the genUI renderer (issue #1865 slice 4).

AI-generated interfaces as typed specs constrained to a user-defined
catalog of components, no arbitrary code execution: the json-render shape
for the terminal target. The wire format is deliberately flat - a list of
elements each naming its parent by id - because flat is both the
streaming-natural shape (elements render as they arrive) and the shape
the compile-native typed parse supports today (recursive models are
refused, dict fields are refused; a flat list of element models is
neither).

Wire format: one json document

    {"elements": [
        {"id": "root", "type": "box", "parent": "",
         "props": [{"key": "title", "value": "dashboard"}]},
        {"id": "p1", "type": "progress", "parent": "root",
         "props": [{"key": "percent", "value": "65"}]}
    ]}

Prop values are strings by contract; numeric props convert with
prop_int. The catalog maps type names to render functions over
tui.widgets - users extend it by merging their own entries into the
default catalog dict; dispatch is an ordinary dict of function values,
which the subset compiles today.

Layout is vertical flow: elements stack top to bottom in document order,
each child inset into its parent by the parent's "pad" prop (default 0).
An element's height is its "height" prop, or 1 for childless elements
without one, or the summed height of its children plus twice the pad for
containers without one.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from pyscriptc import parse
from tui.screen import Screen
from tui.widgets import draw_border, draw_text, progress_bar, select_list, text_input


@dataclass
class Prop:
    key: str = ""
    value: str = ""


@dataclass
class Element:
    id: str = ""
    type: str = ""
    parent: str = ""
    props: list[Prop] = field(default_factory=list)


@dataclass
class SpecDoc:
    elements: list[Element] = field(default_factory=list)


def parse_spec(text: str) -> SpecDoc:
    """The typed parse of one spec document: malformed json or a shape
    violation raises ValueError - the spec is never trusted."""
    return parse(SpecDoc, text)


def prop(elem: Element, key: str, default: str) -> str:
    for p in elem.props:
        if p.key == key:
            return p.value
    return default


def prop_int(elem: Element, key: str, default: int) -> int:
    text = prop(elem, key, "")
    if text == "":
        return default
    try:
        return int(text)
    except ValueError:
        return default


class SpecTree:
    """The assembled element forest: parallel arrays plus a parent->children
    adjacency, indexed by position. Elements with an unknown or missing
    parent id treat as roots, so a partially arrived stream still renders
    what it has."""

    ids: list[str]
    types: list[str]
    parents: list[str]
    elems: list[Element]
    children: list[list[int]]
    roots: list[int]

    def __init__(self) -> None:
        self.ids = []
        self.types = []
        self.parents = []
        self.elems = []
        self.children = []
        self.roots = []


def assemble(doc: SpecDoc) -> SpecTree:
    tree = SpecTree()
    index: dict[str, int] = {}
    i = 0
    for elem in doc.elements:
        tree.ids.append(elem.id)
        tree.types.append(elem.type)
        tree.parents.append(elem.parent)
        tree.elems.append(elem)
        tree.children.append([])
        index[elem.id] = i
        i += 1
    i = 0
    for elem in doc.elements:
        if elem.parent != "" and elem.parent in index:
            tree.children[index[elem.parent]].append(i)
        else:
            tree.roots.append(i)
        i += 1
    return tree


def merge_docs(docs: list[SpecDoc]) -> SpecTree:
    """Assemble several arrived documents into one forest: later elements
    with a repeated id replace the earlier entry (stream updates)."""
    tree = SpecTree()
    index: dict[str, int] = {}
    for doc in docs:
        for elem in doc.elements:
            if elem.id in index:
                pos = index[elem.id]
                tree.types[pos] = elem.type
                tree.parents[pos] = elem.parent
                tree.elems[pos] = elem
            else:
                tree.ids.append(elem.id)
                tree.types.append(elem.type)
                tree.parents.append(elem.parent)
                tree.elems.append(elem)
                tree.children.append([])
                index[elem.id] = len(tree.ids) - 1
    i = 0
    while i < len(tree.ids):
        tree.children[i] = []
        i += 1
    tree.roots = []
    i = 0
    while i < len(tree.ids):
        parent = tree.parents[i]
        if parent != "" and parent in index:
            tree.children[index[parent]].append(i)
        else:
            tree.roots.append(i)
        i += 1
    return tree


def height_of(tree: SpecTree, idx: int) -> int:
    elem = tree.elems[idx]
    explicit = prop_int(elem, "height", 0)
    if explicit > 0:
        return explicit
    if not tree.children[idx]:
        return 1
    pad = prop_int(elem, "pad", 0)
    total = pad
    for child in tree.children[idx]:
        total += height_of(tree, child)
    return total + pad


def render_element(
    tree: SpecTree,
    catalog: dict[str, Callable[[Screen, int, int, int, int, list[Prop]], None]],
    scr: Screen,
    idx: int,
    x: int,
    y: int,
    w: int,
) -> int:
    """Render one element and its children into the screen region starting
    at (x, y) with width w; answers the rows consumed. Unknown types render
    their children without chrome - a forward-compatible default."""
    elem = tree.elems[idx]
    h = height_of(tree, idx)
    # the membership-then-subscript spell: `.get` plus a None narrowing does
    # not lower for function values today, this shape does
    if elem.type in catalog:
        fn = catalog[elem.type]
        fn(scr, x, y, w, h, elem.props)
    pad = prop_int(elem, "pad", 0)
    cy = y + pad
    for child in tree.children[idx]:
        cy += render_element(tree, catalog, scr, child, x + pad, cy, w - 2 * pad)
    return h


def render(
    tree: SpecTree,
    catalog: dict[str, Callable[[Screen, int, int, int, int, list[Prop]], None]],
    scr: Screen,
    x: int,
    y: int,
    w: int,
) -> int:
    """Render the whole forest; answers the rows consumed."""
    total = 0
    for root in tree.roots:
        total += render_element(tree, catalog, scr, root, x, y + total, w)
    return total


# --- the default catalog -------------------------------------------------


def _render_box(scr: Screen, x: int, y: int, w: int, h: int, props: list[Prop]) -> None:
    title = ""
    for p in props:
        if p.key == "title":
            title = p.value
    draw_border(scr, x, y, w, h, title, -1, -1, 0)


def _render_text(scr: Screen, x: int, y: int, w: int, h: int, props: list[Prop]) -> None:
    text = ""
    for p in props:
        if p.key == "text":
            text = p.value
    draw_text(scr, x, y, w, text, -1, -1, 0)


def _render_progress(scr: Screen, x: int, y: int, w: int, h: int, props: list[Prop]) -> None:
    percent = 0
    for p in props:
        if p.key == "percent":
            try:
                percent = int(p.value)
            except ValueError:
                percent = 0
    progress_bar(scr, x, y, w, percent, -1, -1, 0)


def _render_menu(scr: Screen, x: int, y: int, w: int, h: int, props: list[Prop]) -> None:
    items_text = ""
    selected = 0
    for p in props:
        if p.key == "items":
            items_text = p.value
        if p.key == "selected":
            try:
                selected = int(p.value)
            except ValueError:
                selected = 0
    items: list[str] = []
    if items_text != "":
        items = items_text.split(",")
    select_list(scr, x, y, w, items, selected, -1, -1, 0)


def _render_input(scr: Screen, x: int, y: int, w: int, h: int, props: list[Prop]) -> None:
    text = ""
    cursor = 0
    focused = False
    for p in props:
        if p.key == "text":
            text = p.value
        if p.key == "cursor":
            try:
                cursor = int(p.value)
            except ValueError:
                cursor = 0
        if p.key == "focused":
            focused = p.value == "true"
    text_input(scr, x, y, w, text, cursor, focused, -1, -1, 0)


def default_catalog() -> dict[str, Callable[[Screen, int, int, int, int, list[Prop]], None]]:
    """The catalog shipping with the library: box chrome, text lines,
    progress bars, menus, input fields. Users extend it by merging their
    own render functions into the returned dict."""
    catalog: dict[str, Callable[[Screen, int, int, int, int, list[Prop]], None]] = {}
    catalog["box"] = _render_box
    catalog["text"] = _render_text
    catalog["progress"] = _render_progress
    catalog["menu"] = _render_menu
    catalog["input"] = _render_input
    return catalog


# --- stream assembly -----------------------------------------------------


class SpecStream:
    """Incremental assembly of streamed spec json: feed chunks as they
    arrive, take complete documents out one at a time. The extraction is
    brace matching that skips string literals and escapes, so a document
    split across any chunk boundaries still assembles exactly once."""

    buf: str

    def __init__(self) -> None:
        self.buf = ""

    def feed(self, chunk: str) -> None:
        self.buf += chunk

    def next_doc(self) -> str:
        """The text of the first complete json object in the buffer, or ""
        when the buffer holds only a partial document."""
        depth = 0
        in_str = False
        escape = False
        started = False
        i = 0
        while i < len(self.buf):
            ch = self.buf[i]
            if escape:
                escape = False
            elif in_str:
                if ch == "\\":
                    escape = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
                started = True
            elif ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if depth == 0 and started:
                    doc = self.buf[: i + 1]
                    self.buf = self.buf[i + 1 :]
                    return doc
            i += 1
        return ""
