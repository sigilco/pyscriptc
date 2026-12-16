# pelicannative: the static-site pipeline verdict

The outreach doc's lane-3 question for pelican/mkdocs: with jinja2-AOT
(#1905) and the markdown renderer (#1906) in hand, does the static-site
pipeline compose compile-native? **Yes - the full build (metadata parse +
markdown + AOT theme + output tree) compiles clean and the generated site
is byte-identical in both worlds, file by file.**

## The receipt

`tests/test_two_worlds.py` builds a fixture site twice - interpreted under
CPython, then by the compiled static binary - and compares the output
trees. Every page byte-identical. The compile is unassisted: no fences
hit beyond the annotation discipline the other receipts already documented
(typed containers on dataclass fields, no `field(default_factory)`, no
keyword args on os.makedirs).

## What the pipeline is

- **Front matter** is pelican's markdown-metadata shape: `Key: value`
  lines at the document head, blank line ends the block. This is NOT the
  libyaml typed-decode answer, and the receipt demonstrates why the
  static-site lane never needed the yaml wall broken: pelican metadata is
  flat string-keyed by design, ~40 lines of parser, no dynamic tree
  anywhere.
- **Content** renders through markdownnative (vendored as a sibling; the
  packages are independently usable but the composition is the point of
  the receipt - when the packages publish, the vendor copy becomes a
  dependency).
- **Structure** renders through the jinjaot-AOT theme: templates/ holds
  the source templates, _theme.py their frozen compile-native lowering
  plus the typed context dataclasses. jinja2 never ships.

## v1 scope (honest)

The receipt is the pipeline composition proof, not pelican: no pagination,
no feeds, no static assets, no i18n, no plugin hooks (pelican's plugin
registry is the dynamic-dispatch wall - a compile-native static generator
exposes theme and content extension at compile time instead). What the
receipt proves is that nothing in the static-site SHAPE requires runtime
dynamism: content in, site out, one static binary, no interpreter.

## Compile-shape findings

- `os.listdir`/`os.makedirs`/`os.path.isdir` all lower - but makedirs is
  positional-only (no exist_ok keyword); guard with isdir.
- Unparameterized `dict`/`list` dataclass fields fence with PS1107/PS2002:
  the compiled subset needs `dict[str, str]` / `list[Article]` concrete
  parameters everywhere a container crosses a function boundary.
- `dataclasses.field(default_factory=...)` does not lower; make the field
  required instead.
