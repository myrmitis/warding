const githubRepo = "https://github.com/myrmitis/warding";
const version = "0.5.0";
const tag = `macos-${version}-beta.1`;
const filename = `Warding-${version}-universal.dmg`;
const assets = `${githubRepo}/releases/download/${tag}`;

// A GitHub prerelease isn't served by /releases/latest.
export const beta = {
  tag,
  version,
  filename,
  released: "2026-12-13",
  release: `${githubRepo}/releases/tag/${tag}`,
  download: `${assets}/${filename}`,
  sums: `${assets}/SHA256SUMS`,
  sha256: "d7018d4bf7dc64f0a737f49b27c795ed2e27ec71ab18a4d0c3b2f168e11f57b1",
  summary: "Choose a default agent for new chats. Open chats keep their original agent, model menu and capacity meter.",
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
