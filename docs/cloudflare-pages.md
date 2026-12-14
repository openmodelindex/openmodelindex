# Publishing the documentation website

`openmodelindex.org` serves the static files in `docs/site/`: HTML, CSS and local images,
with no client-side scripts or third-party assets. The existing deployment is the
GitHub-connected Cloudflare Worker named `openmodelindex`, configured by `wrangler.jsonc`.
It uses Workers Builds, not a separate Pages project. Keep using this existing service;
do not create a second project or switch to direct uploads.

The historical filename of this guide is `cloudflare-pages.md`; its URL stays unchanged.
The generated files also work on other static hosts. Running an OMI node does not require
this website or Cloudflare.

## Source and build

Edit the Markdown sources, `docs/style.css`, the SVGs in `docs/images/` or
`docs/build-site.py`. Do not edit generated HTML or the generated stylesheet.

```sh
python3 docs/build-site.py
python3 docs/test-site.py
```

The build copies the stylesheet, local images and plain Markdown agent guide, and writes
all HTML, redirects and security headers. `docs/site/` is committed so it can be copied
to any static host. The docs CI workflow tests internal links and checks that a rebuild
does not change the committed output.

## Local preview

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory docs/site
```

Open `http://127.0.0.1:8000/`. Inspect the homepage, How it works and FAQ on desktop and
mobile, including both diagrams and dark mode. Local Python preview does not apply
Cloudflare's `_headers` or `_redirects`.

## Publish and verify

Only publish when the project owner authorizes the website update. Commit the sources,
tests and generated output together, then push to the existing repository's `main` branch.
The connected Cloudflare build deploys the existing Worker; no node release or VPS change
is involved.

Check the commit's **Workers Builds: openmodelindex** result on GitHub, as well as docs CI.
Then verify the actual content at `https://openmodelindex.org/`, the new page URLs,
the legacy redirect, SVGs and security headers. A successful push alone does not verify
that the deployment completed.
