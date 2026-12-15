import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";
import { beta, site } from "../src/data/site";
import { DIST, pages, visibleText } from "./helpers";

const read = (file: string) => readFileSync(resolve(DIST, file), "utf8");

it("links straight to a versioned Mac prerelease without JS or a form", () => {
  const target = `${site.githubRepo}/releases/download/${beta.tag}/${beta.filename}`;
  for (const name of ["index.html", "pricing/index.html", "quickstart/index.html", "source/index.html"]) {
    const html = read(name);
    expect(html).toContain(`href="${target}"`);
    expect(visibleText(html)).toContain("Download for Mac");
    expect(html).not.toContain("/releases/latest");
    expect(html).not.toMatch(/<form\b/i);
  }
  const home = read("index.html");
  expect(visibleText(home)).toContain(site.claim);
  expect(home).toContain(`"downloadUrl":"${target}"`);
  expect(home).toContain(`"releaseNotes":"${beta.release}"`);
  expect(home).toContain('id="how-it-works"');
  expect(home).toContain('id="product"');
  expect(home).toContain("by Myrmitis");
});

it("keeps the Mac setup, checksum, release feed and notes in sync", () => {
  const start = read("quickstart/index.html");
  for (const literal of [beta.sums, beta.sha256, beta.release, "~/.warding-desktop", "supervised", "Interactive"]) {
    expect(start).toContain(literal);
  }
  for (const file of ["changelog/index.html", "rss.xml", "llms.txt", "changelog.txt"]) {
    expect(read(file)).toContain(beta.release);
  }
});

it("preserves attribution and previously published routes", () => {
  for (const name of ["NOTICE", "LICENSE"]) {
    expect(read(name.toLowerCase() + ".txt")).toBe(readFileSync(resolve("..", name), "utf8"));
  }
  for (const route of ["quickstart", "lineage", "source", "compare/upstream", "supporters"]) {
    expect(read(route + "/index.html")).toContain(`href="${site.domain}/${route}/"`);
  }
});

it("never sends beta visitors to a paid tier or a dead waitlist", () => {
  for (const page of pages) {
    expect(visibleText(page.html), page.name).not.toMatch(/waitlist|founding supporter|no tagged release|no signed installers|source-only local beta|\$199|late desk setup/i);
    expect(page.html, page.name).not.toMatch(/buy\.stripe\.com|checkout\.stripe\.com|polar\.sh\/checkout/i);
  }
});

it("takes each featured agent to its launch details and feature evidence", () => {
  const home = read("index.html");
  const registry = read("registry/index.html");
  const log = read("verified/index.html");
  for (const id of ["codex", "claude", "cursor", "goose", "opencode"]) {
    expect(home).toContain(`href="/registry/#${id}"`);
    expect(registry).toContain(`id="${id}"`);
    expect(registry).toContain(`href="/verified/#${id}-chat"`);
    expect(log).toContain(`id="${id}-chat"`);
  }
});

it("keeps two independent, unsent drafts in the homepage example", () => {
  const home = read("index.html");
  const demo = home.match(/<fieldset\b[^>]*class="sample"[^>]*>([\s\S]*?)<\/fieldset>/)?.[1] ?? "";
  expect(demo).toContain("Example chats");
  expect(demo).toContain("Nothing is sent");
  expect(demo.match(/type="radio"/g)).toHaveLength(2);
  for (const [id, agent] of [["codex", "Codex"], ["claude", "Claude Code"]]) {
    expect(demo).toContain(`aria-controls="chat-${id}"`);
    const panel = demo.split(`id="chat-${id}"`)[1].split("</section>")[0];
    expect(panel).toContain(`aria-label="${agent} example draft"`);
    expect(panel).toContain('autocomplete="off"');
    expect(panel).not.toMatch(/\bname=|<form\b|type="submit"/);
  }
});

it("passes only the public Mac setup URL to the mobile copy control", () => {
  expect(read("index.html")).toContain(`data-url="${site.domain}/quickstart/"`);
  const start = visibleText(read("quickstart/index.html"));
  expect(start).toContain("signed by Myrmitis LLC and notarized by Apple");
  expect(start).toContain("Your draft and original agent should still be there");
});
