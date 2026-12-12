# Publishing the docs site with Cloudflare Pages

`openmodelindex.org` is the documentation site in `docs/site/`: plain HTML and one CSS
file, no scripts, no build step on the host. It is generated from the Markdown files by
`python3 docs/build-site.py` and committed, so any static host (or a browser opening the
files from disk) shows the same site. Cloudflare Pages is one such host; GitHub Pages,
Codeberg Pages or any web server would work the same.

A CI check (`.github/workflows/docs-site.yml`) fails if `docs/site/` is out of date with
the Markdown, so what is committed is what is published.

## One-time setup (Cloudflare dashboard)

1. **Workers & Pages** → **Create** → **Pages** → **Connect to Git**.
2. Authorize GitHub for the `openmodelindex` organization (only the `openmodelindex`
   repository is needed) and pick `openmodelindex/openmodelindex`.
3. Build settings:

   | Field | Value |
   |---|---|
   | Project name | `openmodelindex` |
   | Production branch | `main` |
   | Framework preset | None |
   | Build command | *(leave empty)* |
   | Build output directory | `docs/site` |
   | Root directory | *(leave empty)* |

4. **Save and Deploy**. The site appears at `https://openmodelindex.pages.dev`.
5. **Custom domains** → **Set up a custom domain** → `openmodelindex.org`, then again for
   `www.openmodelindex.org` if wanted. If the domain's DNS is on Cloudflare, it adds the
   records itself; otherwise it shows the `CNAME` to create at the DNS provider.
6. Optional: **Settings** → **Builds** → turn off preview deployments for pull requests,
   if you do not want unreviewed branches to get public preview URLs.

From then on, every push to `main` that changes `docs/site/` is live within a minute.
Headers come from `docs/site/_headers` (strict content security policy, no referrer).

## Updating the site

```sh
python3 docs/build-site.py
git add docs/site && git commit -m "Rebuild docs site" && git push
```
