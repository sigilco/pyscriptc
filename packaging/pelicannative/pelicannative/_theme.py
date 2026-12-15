"""pelicannative._theme: the precompiled theme.

The render bodies are jinjaot's ahead-of-time output for the package's two
templates (article, index), frozen into ordinary compile-native Python at
package build time - jinja2 never ships, the templates themselves live in
templates/ next to this file for regeneration. The context dataclasses are
the typed seam the AOT divergence contract demands: a missing attribute is
a compile error, not a silent Undefined.
"""

from dataclasses import dataclass


@dataclass
class Article:
    title: str
    date: str
    slug: str
    content: str
    summary: str = ""


@dataclass
class Site:
    title: str


@dataclass
class ArticleCtx:
    article: Article


@dataclass
class IndexCtx:
    site: Site
    articles: list[Article]


def escape(text: str) -> str:
    """markupsafe's entity substitution, the five XML entities - the same
    scan jinjaot's runtime performs, vendored so the compiled program links
    no template machinery at all."""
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


# templates/article.html, compiled by jinjaot (compile_template):
def render_article(ctx: ArticleCtx) -> str:
    out = ""
    out += "<html><head><title>"
    out += str(escape(str(ctx.article.title)))
    out += "</title></head>\n<body><h1>"
    out += str(escape(str(ctx.article.title)))
    out += '</h1>\n<p class="date">'
    out += str(escape(str(ctx.article.date)))
    out += "</p>\n"
    out += str(ctx.article.content)
    out += "\n</body></html>"
    return out


# templates/index.html, compiled by jinjaot (compile_template):
def render_index(ctx: IndexCtx) -> str:
    out = ""
    out += "<html><head><title>"
    out += str(escape(str(ctx.site.title)))
    out += "</title></head>\n<body><h1>"
    out += str(escape(str(ctx.site.title)))
    out += "</h1>\n<ul>\n"
    for article in ctx.articles:
        out += '<li><a href="'
        out += str(article.slug)
        out += '.html">'
        out += str(escape(str(article.title)))
        out += "</a></li>\n"
    out += "</ul>\n</body></html>"
    return out
