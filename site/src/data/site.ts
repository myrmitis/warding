const githubRepo = "https://github.com/myrmitis/warding";
const version = "0.5.1";
const tag = `macos-${version}-beta.2`;
const filename = `Warding-${version}-universal.dmg`;
const assets = `${githubRepo}/releases/download/${tag}`;

// A GitHub prerelease isn't served by /releases/latest.
export const beta = {
  tag,
  version,
  filename,
  released: "2026-12-18",
  release: `${githubRepo}/releases/tag/${tag}`,
  download: `${assets}/${filename}`,
  sums: `${assets}/SHA256SUMS`,
  sha256: "4a859d7ff6d308a39bfe230057cb00d1edf6115502d49f8b5f0b07d3378adfed",
  summary: "Ask Codex or Claude Code to review the other agent’s change and send selected fixes back to the original chat. Model menus refresh automatically.",
} as const;

export const site = {
  name: "Warding",
  company: "Myrmitis",
  publisher: { name: "Myrmitis", url: "https://myrmitis.com" },
  domain: "https://warding.dev",
  githubRepo,
  version,
  nightsVerified: false,
  installOneLiner: "",
  tagline: "Switch agents. Keep your place.",
  reviewHeadline: ["One writes.", "One reviews."],
  claim: "Warding brings your coding agents together in one Mac app.",
  cli: "warding",
  links: {
    discord: "",
    discussions: "",
    telegramGroup: "",
    securityMd: `${githubRepo}/blob/main/SECURITY.md`,
  },
  analytics: { provider: "", domain: "", scriptSrc: "" },
  shipped: {
    dawnGrants: false,
    charterCommand: false,
    morningReport: false,
  },
} as const;

export type Site = typeof site;
export const siteHost = new URL(site.domain).host;
