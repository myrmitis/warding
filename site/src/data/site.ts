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
  sha256: "e5153c90f473492a92412804f14492b8834bd354b535209166ff58f9b1119916",
  summary: "Pair one task with a review by the other agent. Find reviews and approvals in Needs you, and send selected fixes back to the original chat. Mac resource readings now use native counters.",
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
  reviewHeadline: ["One writes code.", "One reviews it."],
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
