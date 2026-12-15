"""pelicannative: the static-site pipeline receipt, compile-native both worlds.

The pelican lane's core composition proof: front-matter metadata parsing +
markdown rendering + AOT theme rendering + the output tree write, the whole
build running byte-identical under CPython and as a static binary. The
composition is the point - every piece is a compile-native package with the
same both-worlds guarantee (markdownnative for content, the jinjaot-AOT
theme for structure), so the pipeline inherits byte-identity by construction.

The front-matter subset is pelican's markdown-metadata shape: `Key: value`
lines at the document head, a blank line ends the block, everything after
is markdown content. This is NOT the libyaml typed-decode answer - pelican's
metadata is flat string-keyed by design, which is why the static-site lane
never actually needed the yaml wall broken.
"""

import os
from dataclasses import dataclass

from markdownnative import render

from pelicannative._theme import Article, ArticleCtx, IndexCtx, Site, render_article, render_index


@dataclass
class Document:
    meta: dict[str, str]
    body: str


def parse_document(text: str) -> Document:
    """The metadata block: `Key: value` lines at the head, blank line ends
    it. Keys lowercase, values stripped - pelican's exact normalization."""
    meta: dict[str, str] = {}
    lines = text.split("\n")
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if line.strip() == "":
            i += 1
            break
        colon = line.find(":")
        if colon <= 0:
            break
        key = line[:colon].strip().lower()
        value = line[colon + 1 :].strip()
        if key == "" or " " in key:
            break
        meta[key] = value
        i += 1
    body = "\n".join(lines[i:])
    return Document(meta=meta, body=body)


def slug_of(filename: str, meta: dict[str, str]) -> str:
    slug = meta.get("slug")
    if slug is not None and slug != "":
        return slug
    stem = filename
    if stem.endswith(".md"):
        stem = stem[: len(stem) - 3]
    return stem


def build(content_dir: str, out_dir: str, site_title: str) -> int:
    """The whole pipeline: scan the content directory, render every .md
    through metadata-parse + markdown + theme, write the output tree.
    Answers the count of pages written. Byte-identical both worlds."""
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    articles: list[Article] = []
    names = sorted(os.listdir(content_dir))
    for name in names:
        if not name.endswith(".md"):
            continue
        with open(os.path.join(content_dir, name)) as fh:
            text = fh.read()
        doc = parse_document(text)
        html_content = render(doc.body)
        title = doc.meta.get("title")
        if title is None or title == "":
            title = slug_of(name, doc.meta)
        date = doc.meta.get("date")
        if date is None:
            date = ""
        article = Article(
            title=title,
            date=date,
            slug=slug_of(name, doc.meta),
            content=html_content,
        )
        articles.append(article)
    written = 0
    for article in articles:
        page = render_article(ArticleCtx(article=article))
        with open(os.path.join(out_dir, article.slug + ".html"), "w") as fh:
            fh.write(page)
        written += 1
    site = Site(title=site_title)
    index = render_index(IndexCtx(site=site, articles=articles))
    with open(os.path.join(out_dir, "index.html"), "w") as fh:
        fh.write(index)
    written += 1
    return written
