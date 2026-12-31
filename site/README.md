# Warding · warding.dev

The Astro site is independent of the Myrmitis site. Keep the publisher credit
in the footer. The goal is a free, supervised Mac beta download. The web
dashboard shipped with Warding lives in `../website/`, not here.

## Build and test

From this directory, with Node 24 and a Git checkout:

```sh
npm ci
npm run dev
npm run build
npm exec -- vitest run
npx playwright install --only-shell chromium
npm run test:e2e
```

The build type-checks, prerenders HTML and social previews, and derives
sitemap dates from Git history. Run the tests on the resulting `dist/`.
Playwright checks the lookout image, the direct Mac download and the review
link at phone, tablet and desktop widths. It serves the build on loopback, edits both example chats with and
without JavaScript, then checks the phone clipboard and setup link.
Never copy the repository itself into a web root.

## Keep the beta accurate

- `src/data/site.ts` pins the [public Mac prerelease](https://github.com/myrmitis/warding/releases/tag/macos-0.5.1-beta.2),
  filename, SHA-256, release links and claim. Don't use `/releases/latest`:
  that URL skips prereleases. Validate a fresh anonymous download against
  SHA256SUMS, its Mac signature and notarization before changing the pin.
- `src/pages/index.astro` leads with Second opinion between Codex and Claude Code.
  `SecondOpinion.astro` illustrates a finding and the return to the author.
  The example is local, reversible and disconnected from live agents. The lookout
  illustration is original generated artwork, not product evidence.
  `ChatSample.astro` is a local example, not a live provider. Each chat keeps
  its own unsent text while switching, matching the Mac beta's per-session
  drafts (`website/src/pages/ChatPage.tsx`). The example has no send action
  or storage. On narrow screens a separate copy button shares only the public
  setup URL, never a draft.
  `src/components/Tour.astro` uses real dashboard captures with example
  data, dates and captions. Update the images when the workflow changes.
- `src/styles/global.css` sets the warm paper and dusk colours. Fraunces,
  IBM Plex Sans and IBM Plex Mono are self-hosted. The mark is the Ward Seal.
- `/quickstart/` is the first Mac chat. `/source/` covers the CLI and browser
  dashboard. Keep the two local data homes distinct. Don't promise unattended
  operation or universal coverage of approvals. See [qualification work](https://github.com/myrmitis/warding/issues/27).
- Keep the direct link usable without JavaScript. No waitlist, checkout,
  account, analytics script or redirect service. GitHub's release asset count
  measures downloads, not completed installs or unique users.
- `src/content/` holds the guides, comparisons and channel pages. Register
  new static pages in `src/lib/og-pages.ts`. `tests/` checks HTML, metadata,
  links, product claims, notices, beta links and compatibility routes.

## Deploy the custom domain

The Git-linked project's preview is not proof of a warding.dev deploy.
Inspect `https://warding.dev` with Vercel and record the current deployment
for rollback. The custom-domain project has `site` as its root directory.

1. Build and test a clean, committed revision as above. In an empty staging
   directory, link the existing custom-domain project. Copy only `dist/`'s
   contents to `site/public/`. Copy `vercel.json` to `site/vercel.json`,
   keeping routing and headers but setting `framework` to `null`, both
   `installCommand` and `buildCommand` to empty strings and `outputDirectory`
   to `public`. This avoids re-running a Git-dependent build without history.
2. From staging run `vercel deploy --prod --skip-domain --meta sourceCommit=<sha>`.
   Check the staged HTML, assets, routing and download before promotion.
3. Promote that tested deployment. Verify the apex, www redirect, sitemap,
   previous public URLs, social card, signed disk image and quickstart. If
   verification fails, promote the recorded prior deployment.

## Agent setup and protocol guide

During the [portfolio SEO review](https://linear.app/myrmitis/issue/MYR-210), check both paths to the protocol explanation.
From Quickstart, follow Agent Client Protocol in the agent selection step.
From the registry, follow the same link above the compatibility table and use Back to return to the dated feature checks.
These links describe the connection method and make no new claims about supported agents.
