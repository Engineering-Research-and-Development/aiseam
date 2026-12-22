# AISEAM website

Public website and documentation of AISEAM, built with [Astro](https://astro.build) and
[Starlight](https://starlight.astro.build) and published on GitHub Pages by
`.github/workflows/pages.yml`. How to run and deploy it is in the root `README.md` ("Project website");
this file describes where the content lives.

| Path | Content |
|---|---|
| `src/pages/index.astro` | Landing page. |
| `src/content/docs/docs/` | Documentation pages (Markdown / MDX), one folder per sidebar section. |
| `astro.config.mjs` | Site URL and base path, sidebar, theme, OpenAPI plugin. |
| `src/site.ts` | Repository URL (set by the workflow through `REPO_URL`). |
| `src/data/roadmap.ts` | Reads `../docs/roadmap.yml`, the single source of the roadmap. |
| `src/components/` | Diagrams (architecture, hero graphic), roadmap views, icons, footer. |
| `src/styles/theme.css` | Brand colours, fonts and shared styles of the documentation. |
| `public/openapi/aiseam-api.json` | OpenAPI document of the static REST API, exported from the service. |

The screenshots are read from `../docs/screenshots/` and the roadmap from `../docs/roadmap.yml`, so the README
and the website share them.

## Rules for content

- **Public information only.** No customer, partner or research-project names, no meetings or decisions,
  no real plant data, credentials or internal URLs. Examples use the bundled simulated plant.
- **Describe what the code does.** Mark what is not finished or not validated as such, on the page that
  describes it and in `docs/roadmap.yml`.
- **Links between pages are relative** (`../concepts/binding/`), so the site works under any base path. In
  `.astro` files, build links from `import.meta.env.BASE_URL`.
- Add a new page to the `sidebar` in `astro.config.mjs`.
- After a change to the static REST API, regenerate the OpenAPI document (`npm run openapi:export`, which
  needs the Python dependencies of AISEAM) and commit it.
