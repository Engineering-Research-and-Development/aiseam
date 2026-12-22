// @ts-check
import { defineConfig } from 'astro/config'
import starlight from '@astrojs/starlight'
import starlightOpenAPI, { createOpenAPISidebarGroup } from 'starlight-openapi'
import { repo } from './src/site.ts'

// Published as a GitHub Pages project site. The website workflow (.github/workflows/pages.yml) sets
// SITE_URL, SITE_BASE and REPO_URL from the repository it runs in; the defaults are for local work.
// With a custom domain, set SITE_URL to it and SITE_BASE to '/'.
const site = process.env.SITE_URL ?? 'http://localhost:4321'
const base = process.env.SITE_BASE ?? '/'
const root = base.replace(/\/$/, '')

const apiGroup = createOpenAPISidebarGroup()

export default defineConfig({
  site,
  base,
  trailingSlash: 'always',
  // The roadmap (docs/roadmap.yml) and the screenshots (docs/screenshots/) live outside site/.
  vite: { server: { fs: { allow: ['..'] } } },
  integrations: [
    starlight({
      title: 'AISEAM',
      description:
        'Agent-ready Industrial Semantic Engine for Aggregated Metrics: binds plant context to industrial time series, computes KPIs defined in the plant’s own terms and serves them over REST, to AI agents over MCP, with alarms on MQTT.',
      logo: { src: './src/assets/brand/mark.svg', alt: 'AISEAM' },
      favicon: '/favicon.svg',
      head: [
        { tag: 'link', attrs: { rel: 'apple-touch-icon', href: `${root}/apple-touch-icon.png` } },
        { tag: 'meta', attrs: { property: 'og:image', content: `${site}${root}/og-image.png` } },
        { tag: 'meta', attrs: { name: 'twitter:card', content: 'summary_large_image' } },
      ],
      social: [{ icon: 'github', label: 'GitHub', href: repo }],
      editLink: { baseUrl: `${repo}/edit/main/site/` },
      customCss: [
        '@fontsource/figtree/400.css',
        '@fontsource/figtree/400-italic.css',
        '@fontsource/figtree/600.css',
        '@fontsource/figtree/700.css',
        '@fontsource/ibm-plex-mono/400.css',
        './src/styles/theme.css',
        './src/styles/status.css',
      ],
      components: {
        Footer: './src/components/DocsFooter.astro',
        SiteTitle: './src/components/SiteTitle.astro',
      },
      plugins: [
        starlightOpenAPI([
          {
            base: 'docs/api',
            schema: './public/openapi/aiseam-api.json',
            sidebar: {
              label: 'REST API reference',
              group: apiGroup,
              collapsed: true,
              operations: { badges: true },
            },
          },
        ]),
      ],
      sidebar: [
        {
          label: 'Start here',
          items: [
            { label: 'Introduction', slug: 'docs' },
            { label: 'Quick start', slug: 'docs/getting-started' },
            { label: 'Roadmap and validation', slug: 'docs/roadmap' },
          ],
        },
        {
          label: 'Concepts',
          items: [
            { label: 'Context and sources', slug: 'docs/concepts/context-and-sources' },
            { label: 'Binding and mapping', slug: 'docs/concepts/binding' },
            { label: 'Aggregations', slug: 'docs/concepts/aggregations' },
            { label: 'Alarms', slug: 'docs/concepts/alarms' },
          ],
        },
        {
          label: 'Interfaces',
          items: [
            { label: 'REST API', slug: 'docs/interfaces/rest' },
            { label: 'MCP for AI agents', slug: 'docs/interfaces/mcp' },
            { label: 'Web console', slug: 'docs/interfaces/console' },
            apiGroup,
          ],
        },
        {
          label: 'Adapters',
          items: [
            { label: 'Built-in adapters', slug: 'docs/adapters' },
            { label: 'CSV files and S3', slug: 'docs/adapters/csv' },
            { label: 'Plug-ins', slug: 'docs/adapters/plugins' },
          ],
        },
        {
          label: 'Architecture',
          items: [
            { label: 'Overview', slug: 'docs/architecture/overview' },
            { label: 'Configuration and deployment', slug: 'docs/architecture/configuration' },
            { label: 'Simulated plant and tests', slug: 'docs/architecture/simulated-plant' },
          ],
        },
      ],
    }),
  ],
})
