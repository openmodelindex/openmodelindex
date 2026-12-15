#!/usr/bin/env python3
"""Build the static OMI documentation site in docs/site/ from the Markdown files.

    python3 docs/build-site.py

Python 3.8+ standard library only. No network, no third-party assets, no JavaScript.
The output uses only relative links, so docs/site/ can be copied to any web host or
opened directly from disk. The site is not needed to run a node.

The Markdown converter handles only what these documents use: headings, paragraphs,
lists, tables, fenced code, block quotes, inline code, bold and links.
"""
import html
import os
import re
import shutil

DOCS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(DOCS)
OUT = os.path.join(DOCS, "site")
REPO_URL = "https://github.com/openmodelindex/openmodelindex/blob/main/"
TREE_URL = "https://github.com/openmodelindex/openmodelindex/tree/main/"

# (source path relative to the repository root, output page, menu section). The menu has
# local sections (see MENU); every page belongs to one of them. Pages not listed here are not
# published: links to them point to GitHub.
PAGES = [
    ("docs/home.md", "index.html", "home"),
    ("docs/how-it-works.md", "how-it-works.html", "how"),
    ("docs/faq.md", "faq.html", "faq"),
    ("docs/run-a-node.md", "run-a-node.html", "run"),
    ("docs/README.md", "documentation.html", "docs"),
    ("docs/why-open-weights.md", "why-open-weights.html", "docs"),
    ("QUICKSTART.md", "quickstart.html", "docs"),
    ("docs/operator-guide.md", "operator-guide.html", "docs"),
    ("docs/troubleshooting.md", "troubleshooting.html", "docs"),
    ("docs/joining-a-network.md", "joining-a-network.html", "docs"),
    ("docs/starting-an-independent-network.md", "starting-an-independent-network.html", "docs"),
    ("docs/privacy-and-security.md", "privacy-and-security.html", "docs"),
    ("DEPLOYMENT.md", "deployment.html", "docs"),
    ("docs/submitting-records.md", "submitting-records.html", "docs"),
    ("docs/metadata-format.md", "metadata-format.html", "docs"),
    ("docs/listing-policy.md", "listing-policy.html", "docs"),
    ("PROTOCOL.md", "protocol.html", "docs"),
    ("SCHEMA.md", "schema.html", "docs"),
    ("OPERATOR-PROFILE.md", "operator-profile.html", "docs"),
    ("ROADMAP.md", "roadmap.html", "docs"),
    ("node/TESTING.md", "testing.html", "docs"),
    ("docs/cloudflare-pages.md", "cloudflare-pages.html", "docs"),
]

# Pages that were merged into others. Cloudflare serves these redirects from _redirects, so
# old links keep working.
REDIRECTS = [
    ("/what-is-omi.html", "/how-it-works.html"),
    ("/support.html", "/run-a-node.html#other-ways-to-help"),
    ("/hosting-providers.html", "/run-a-node.html#1-with-a-hosting-provider"),
    ("/hostinger.html", "/run-a-node.html#hostinger-deploy-link"),
    ("/project-readme.html", "/"),
    ("/node-readme.html", "/documentation.html"),
    ("/pilot-notes.html", "/documentation.html"),
    ("/review-findings.html", "/documentation.html"),
]

SEARCH_NODE = "https://piraitebay.com/"
SOURCE = "https://github.com/openmodelindex/openmodelindex"
MENU = [("home", "index.html", "Home"), (None, SEARCH_NODE, "Search"),
        ("how", "how-it-works.html", "How it works"), ("faq", "faq.html", "FAQ"),
        ("run", "run-a-node.html", "Run a node"), ("docs", "documentation.html", "Documentation"),
        (None, SOURCE, "Source code")]


# Files published byte for byte, for machines: (source, served path). agent.md is the deployment
# guide people hand to their AI agents, so it must stay plain Markdown at a stable URL.
RAW_FILES = [("docs/agent.md", "agent.md")]
ASSET_FILES = [("docs/style.css", "style.css")]


def present_pages():
    return [p for p in PAGES if os.path.exists(os.path.join(ROOT, p[0]))]


def slug(text):
    s = re.sub(r"<[^>]+>", "", text).strip().lower()
    s = re.sub(r"[^\w\- ]", "", s)
    return s.replace(" ", "-")


class Linker:
    """Rewrite Markdown link targets: other pages become .html, docs/examples are copied,
    anything else in the repository points to GitHub."""

    def __init__(self, pages):
        self.map = {os.path.normpath(src): out for src, out, _ in pages}
        self.map.update({os.path.normpath(src): out for src, out in RAW_FILES})
        self.map["docs/what-is-omi.md"] = "how-it-works.html"

    def __call__(self, src_file, target):
        if re.match(r"^[a-z]+:", target) or target.startswith("#"):
            return target
        path, _, frag = target.partition("#")
        full = os.path.normpath(os.path.join(os.path.dirname(src_file), path))
        if full in self.map:
            return self.map[full] + ("#" + frag if frag else "")
        if full == "docs/examples" or full.startswith("docs/examples/"):
            rest = full[len("docs/examples"):].lstrip("/")
            return "examples/" + (rest or "index.html")
        if full.startswith(".."):
            return target
        is_dir = target.endswith("/") or os.path.isdir(os.path.join(ROOT, full))
        return (TREE_URL if is_dir else REPO_URL) + full + ("#" + frag if frag else "")


IMAGES = "docs/images"


def local_image(src, alt, target):
    full = os.path.normpath(os.path.join(os.path.dirname(src), target))
    if re.match(r"^[a-z]+:", target) or not full.startswith(IMAGES + "/") or not os.path.isfile(os.path.join(ROOT, full)):
        return alt
    cls = ' class="diagram"' if full.endswith(".svg") else ""
    return '<img%s src="images/%s" alt="%s" loading="lazy">' % (cls, html.escape(full[len(IMAGES) + 1:]), alt)


def inline(text, src, link):
    parts = re.split(r"(`[^`]*`)", text)
    out = []
    for p in parts:
        if p.startswith("`") and p.endswith("`") and len(p) >= 2:
            out.append("<code>%s</code>" % html.escape(p[1:-1]))
            continue
        p = html.escape(p, quote=False)
        p = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", p)
        p = re.sub(r"(?<![*\w])\*([^*\s][^*]*?[^*\s])\*(?![*\w])", r"<em>\1</em>", p)
        # Images in docs/images are published with the site; any other image (badges) becomes
        # its alt text: the site loads no third-party resources.
        p = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", lambda m: local_image(src, m.group(1), html.unescape(m.group(2))), p)
        p = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)",
                   lambda m: '<a href="%s">%s</a>' % (html.escape(link(src, html.unescape(m.group(2)))), m.group(1)), p)
        out.append(p)
    s = "".join(out)
    # links whose text is code: [`x`](y) was split above; join them back
    s = re.sub(r"\[(<code>.*?</code>)\]\(([^)\s]+)\)",
               lambda m: '<a href="%s">%s</a>' % (html.escape(link(src, html.unescape(m.group(2)))), m.group(1)), s)
    return s


def convert(md, src, link):
    lines = md.split("\n")
    out, i, title = [], 0, None
    para = []

    def flush():
        if para:
            text = inline(" ".join(l.strip() for l in para), src, link)
            out.append(('<p class="art">%s</p>' if text.startswith("<img ") else "<p>%s</p>") % text)
            para.clear()

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):
            flush()
            indent = len(line) - len(line.lstrip())
            buf = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                buf.append(lines[i][indent:] if lines[i][:indent].strip() == "" else lines[i])
                i += 1
            # ```text blocks are prose to copy (such as the agent prompt): wrap them instead of scrolling.
            cls = ' class="wrap"' if s[3:].strip() == "text" else ""
            out.append("<pre%s><code>%s</code></pre>" % (cls, html.escape("\n".join(buf))))
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            flush()
            level, text = len(m.group(1)), m.group(2).strip()
            rendered = inline(text, src, link)
            if level == 1 and title is None:
                title = re.sub(r"<[^>]+>", "", rendered)
            out.append('<h%d id="%s">%s</h%d>' % (level, slug(rendered), rendered, level))
            i += 1
            continue
        if s == "---":
            flush()
            out.append("<hr>")
            i += 1
            continue
        if s.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            cells = [[c.strip() for c in re.split(r"(?<!\\)\|", r.strip("|"))] for r in rows]
            body = [r for r in cells if not all(re.match(r"^:?-+:?$", c) for c in r if c)]
            out.append("<table>")
            for n, r in enumerate(body):
                tag = "th" if n == 0 and len(cells) > 1 and all(re.match(r"^:?-+:?$", c) for c in cells[1] if c) else "td"
                out.append("<tr>%s</tr>" % "".join("<%s>%s</%s>" % (tag, inline(c, src, link), tag) for c in r))
            out.append("</table>")
            continue
        if s.startswith(">"):
            flush()
            buf = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip()[1:].lstrip())
                i += 1
            inner, _ = convert("\n".join(buf), src, link)
            out.append("<blockquote>%s</blockquote>" % inner)
            continue
        lm = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", line)
        if lm:
            flush()
            ordered = lm.group(2)[0].isdigit()
            items = []
            while i < len(lines):
                cur = lines[i]
                mm = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", cur)
                if mm and len(mm.group(1)) <= len(lm.group(1)):
                    items.append([mm.group(3)])
                    i += 1
                elif items and cur.strip() and cur.startswith("  ") and not cur.strip().startswith("```"):
                    items[-1].append(cur.strip())
                    i += 1
                else:
                    break
            tag = "ol" if ordered else "ul"
            out.append("<%s>%s</%s>" % (tag, "".join("<li>%s</li>" % inline(" ".join(it), src, link) for it in items), tag))
            continue
        if not s:
            flush()
            i += 1
            continue
        para.append(line)
        i += 1
    flush()
    return "\n".join(out), title


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="{prefix}style.css">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header>
<p class="site"><a href="{prefix}index.html">Open Model Index</a></p>
<nav aria-label="Site">{nav}</nav>
</header>
<main id="main">
{body}
</main>
<footer>
<p><a href="https://piraitebay.com/support">Support</a> pirAItebay. OMI has no central donation address. For pirAItebay donations, use only the addresses on its support page.</p>
<p>Open Model Index code is MIT licensed. This site uses no scripts, cookies or third-party resources.
Page source: <a href="{source_url}">{source}</a>.</p>
</footer>
</body>
</html>
"""


HEADERS = """/*
  Content-Security-Policy: default-src 'none'; style-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
  X-Content-Type-Options: nosniff
  Referrer-Policy: no-referrer
  X-Frame-Options: DENY
  Permissions-Policy: interest-cohort=(), browsing-topics=()
  Strict-Transport-Security: max-age=31536000

/agent.md
  Content-Type: text/markdown; charset=utf-8
  Access-Control-Allow-Origin: *
  Cache-Control: public, max-age=300
"""


def nav_html(section, prefix=""):
    items = []
    for key, href, label in MENU:
        target = href if key is None else prefix + href
        current = ' aria-current="page"' if key is not None and key == section else ""
        items.append('<a href="%s" data-label="%s"%s>%s</a>' %
                     (html.escape(target), html.escape(label), current, html.escape(label)))
    return " ".join(items)


def build_examples(pages):
    src = os.path.join(DOCS, "examples")
    dst = os.path.join(OUT, "examples")
    os.makedirs(dst, exist_ok=True)
    names = sorted(n for n in os.listdir(src) if n.endswith(".json"))
    for n in names:
        shutil.copyfile(os.path.join(src, n), os.path.join(dst, n))
    rows = "\n".join('<li><a href="%s">%s</a></li>' % (html.escape(n), html.escape(n)) for n in names)
    body = ("<h1>Example templates</h1>\n<p>Unsigned OMI 0.2 templates. Every file passes "
            "<code>omi validate --template</code>. Label and correction examples use the placeholder "
            "target id <code>aaaa...aaaa</code>; replace it with a real listing id. See "
            '<a href="../metadata-format.html">Record format</a>.</p>\n<ul>\n%s\n</ul>' % rows)
    with open(os.path.join(dst, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(TEMPLATE.format(title="Example templates - Open Model Index", prefix="../", nav=nav_html("docs", "../"),
                                 body=body, source="docs/examples/", source_url=TREE_URL + "docs/examples"))


def main():
    pages = present_pages()
    link = Linker(pages)
    os.makedirs(OUT, exist_ok=True)
    for name in os.listdir(OUT):
        if name.endswith(".html"):
            os.remove(os.path.join(OUT, name))
    for src, out, section in pages:
        with open(os.path.join(ROOT, src), encoding="utf-8") as fh:
            body, title = convert(fh.read(), src, link)
        title = title or out
        if title != "Open Model Index":
            title += " - Open Model Index"
        page = TEMPLATE.format(title=html.escape(title), prefix="", nav=nav_html(section),
                               body=body, source=src, source_url=REPO_URL + src)
        with open(os.path.join(OUT, out), "w", encoding="utf-8") as fh:
            fh.write(page)
    build_examples(pages)
    # Served as-is by Cloudflare Pages (and ignored by other hosts): strict headers for a
    # site with no scripts, cookies or third-party resources.
    with open(os.path.join(OUT, "_headers"), "w", encoding="utf-8") as fh:
        fh.write(HEADERS)
    with open(os.path.join(OUT, "_redirects"), "w", encoding="utf-8") as fh:
        fh.write("".join("%s %s 301\n" % pair for pair in REDIRECTS))
    img_out = os.path.join(OUT, "images")
    if os.path.isdir(img_out):
        shutil.rmtree(img_out)
    if os.path.isdir(os.path.join(ROOT, IMAGES)):
        shutil.copytree(os.path.join(ROOT, IMAGES), img_out)
    for src, out in RAW_FILES + ASSET_FILES:
        shutil.copyfile(os.path.join(ROOT, src), os.path.join(OUT, out))
    print("wrote %d pages and examples to %s" % (len(pages), os.path.relpath(OUT, ROOT)))


if __name__ == "__main__":
    main()
