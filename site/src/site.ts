/**
 * Values shared by the landing page, the components and astro.config.mjs.
 * The website workflow sets REPO_URL to the repository it runs in; the default is the public repository.
 */
export const repo = (process.env.REPO_URL ?? 'https://github.com/Engineering-Research-and-Development/aiseam').replace(/\/$/, '')
