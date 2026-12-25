---
name: product-identity
description: "Warding product identity. Use when naming the product, CLI, tagline, README/site/CLI chrome, security claims, or deciding whether an identifier may change. Carries the NO-SAY list and prevents the retired brand token in new prose."
---

# Product identity — Warding

Pronounce the product WAR-ding.

Read first: [`../../../WARDING.md`](../../../WARDING.md) (the overlay and
the NO-SAY list), [`../../../WORKING_BRIEF.md`](../../../WORKING_BRIEF.md),
[`../../../PRODUCT.md`](../../../PRODUCT.md),
[`../../../docs/adr/0008-product-rename-warding.md`](../../../docs/adr/0008-product-rename-warding.md).

## Rules

- One sentence, everywhere long copy starts: Warding runs the coding agent
  you already pay for, all night, on your own box, and can ask you in chat
  before it acts when you enable approvals — under a policy it cannot read
  or rewrite. Never promise that the default install asks before acting;
  describe the selected approval behavior accurately.
- Never Kiro in the name, tagline, logo or domain.
- Not the product: Codex Router, Hearth, Relay, Rudder, and the Warden
  cluster of other companies' products.
- Never headline with an owned phrase (control plane, orchestrate, mission
  control, autopilot, while you sleep, from anywhere, AI teammate, …) and
  never state an untrue claim (side by side, routes your models, works out
  of the box, `pip install`, hosted, teams, overnight verified, any count of
  stars or users). The full list is in `WARDING.md`.
- Every security claim names its mechanism in the same sentence and carries
  "unaudited by a third party" where the charter is described. The model
  catalog lists names and is never a headline.
- Label unshipped things in development: `warding charter`, `warding audit
  verify`, the Morning Report, dawn-expiring grants, wallpaper export, the
  bypass script and bounty.
- Keep product-owned environment variables under `WARDING_*`, use one resolved
  data home, and keep the Electron package name `warding-desktop`.
- `SITE_URL` is `https://warding.dev`.
- Do not edit `CHANGELOG.md` on a feature PR.
