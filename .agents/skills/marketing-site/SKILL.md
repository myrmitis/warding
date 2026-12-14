---
name: marketing-site
description: "Warding marketing site under site/ (Astro). Use when changing hero, tagline, copy, motif, or deploy. Paper and the Ward Seal by day, the night office by night; no emoji; every claim true or labelled in development. Vercel on warding.dev; no GitHub Pages."
---

# Marketing site

Code: `site/` (Astro; not `website/`, which is the dashboard SPA). Identity:
[`../../../PRODUCT.md`](../../../PRODUCT.md). Voice, visual system and the
NO-SAY list: [`../../../WARDING.md`](../../../WARDING.md). Preview:
[ADR 0005](../../../docs/adr/0005-preview-not-production.md).

## Rules

- Name: Warding. Tagline: Switch agents. Keep your place. Lead with the
  supervised Mac beta and a direct download. Use the release facts in
  `site/src/data/site.ts`. CLI `warding`; slug `myrmitis/warding`.
- Never a Kiro or other company's mark in an image asset.
- Two registers: dusk lookout and warm paper. See `site/src/styles/global.css`
  for tokens. Keep the Ward Seal, self-hosted Fraunces display, IBM Plex Sans
  body and IBM Plex Mono code.
- Lucide icons only; no emoji anywhere, including quoted bot copy.
- Every claim true today or labelled in development. Every screenshot and
  GIF frame carries its harness and date; the Agent Worlds hero is the real
  renderer fed a scripted timeline and says so in the frame. No star or user
  counts, logo walls or testimonials.
- The compatibility matrix and the channel matrix are copied from the
  README, never widened: Claude Code verified for chat only, overnight
  unverified on every harness, five chat apps with buttons, WhatsApp typed,
  four chat-only.
- Prerendered static HTML on every page; a visible pause control on every
  looping surface; reduced motion draws once.
- Deploy: Vercel project from `site/`, production host
  https://warding.dev (`www.warding.dev` redirects there). No GitHub
  Pages workflow (Astro's absolute asset paths break under a sub-path). The
  `site.yml` workflow is a test-and-build gate only.
