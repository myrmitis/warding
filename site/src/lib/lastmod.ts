import { execFileSync } from "node:child_process";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, posix } from "node:path";

const UPSTREAM = "https://github.com/myrmitis/warding.git";
const GIT_DATE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:\d{2})$/;
const PAGE_FILE = /\.(astro|md|mdx|ts)$/;
const COLLECTION_ENTRY = /^\/(channels|compare|guides)\/([^/]+)\/?$/;

export interface LastmodIndex {
  forUrl(url: string): string;
}

function git(cwd: string, args: string[]): string {
  return execFileSync("git", args, { cwd, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
}

function isShallow(top: string): boolean {
  return git(top, ["rev-parse", "--is-shallow-repository"]).trim() === "true";
}

function fetched(top: string, args: string[]): boolean {
  try {
    git(top, args);
    return true;
  } catch {
    return false;
  }
}

function ensureHistory(top: string): void {
  if (!isShallow(top)) return;
  if (git(top, ["remote"]).trim() && fetched(top, ["fetch", "--unshallow"]) && !isShallow(top)) return;
  if (fetched(top, ["fetch", "--unshallow", UPSTREAM]) && !isShallow(top)) return;
  throw new Error(`lastmod: ${top} is still shallow after git fetch --unshallow`);
}

function routePattern(file: string): RegExp {
  const route = file.slice("src/pages".length).replace(PAGE_FILE, "").replace(/\/index$/, "");
  const source = route
    .split(/(\[[^\]]+\])/)
    .map((part) => (part.startsWith("[...") ? ".+" : part.startsWith("[") ? "[^/]+" : part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")))
    .join("");
  return new RegExp(`^${source}/?$`);
}

function frontmatterUpdated(path: string): number | undefined {
  const block = readFileSync(path, "utf8").match(/^---\r?\n([\s\S]*?)\r?\n---/)?.[1] ?? "";
  const value = block.match(/^updated:[ \t]*["']?([^"'\s#]*)/m)?.[1];
  if (value === undefined) return undefined;
  const instant = Date.parse(value);
  if (Number.isNaN(instant)) throw new Error(`lastmod: unreadable updated "${value}" in ${path}`);
  return instant;
}

export function loadLastmodIndex(siteDir: string): LastmodIndex {
  const [top, prefix] = git(siteDir, ["rev-parse", "--show-toplevel", "--show-prefix"]).split("\n");
  ensureHistory(top);

  const committed = new Map<string, string>();
  let date = "";
  for (const line of git(top, ["log", "--pretty=format:%cI", "--name-only", "--", prefix + "src"]).split("\n")) {
    if (GIT_DATE.test(line)) date = line;
    else if (line && !committed.has(line)) committed.set(line, date);
  }

  const templates = readdirSync(join(siteDir, "src/pages"), { recursive: true, encoding: "utf8" })
    .map((f) => posix.join("src/pages", f))
    .filter((f) => f.includes("[") && PAGE_FILE.test(f))
    .sort()
    .map((file) => ({ file, pattern: routePattern(file) }));

  function sourceFor(pathname: string): string | undefined {
    const [, collection, id] = pathname.match(COLLECTION_ENTRY) ?? [];
    const base = posix.join("src/pages", pathname.replace(/^\/|\/$/g, ""));
    const candidates = [
      ...(id ? [`src/content/${collection}/${id}.mdx`, `src/content/${collection}/${id}.md`] : []),
      `${base}.astro`, `${base}/index.astro`, `${base}.md`, `${base}.mdx`, `${base}.ts`,
    ];
    return candidates.find((f) => existsSync(join(siteDir, f))) ?? templates.find((t) => t.pattern.test(pathname))?.file;
  }

  return {
    forUrl(url: string): string {
      const file = sourceFor(new URL(url).pathname);
      if (!file) throw new Error(`lastmod: no source file for ${url}`);
      const gitDate = committed.get(prefix + file);
      const updated = frontmatterUpdated(join(siteDir, file));
      if (gitDate && updated !== undefined && updated > Date.parse(gitDate)) return new Date(updated).toISOString();
      if (gitDate) return gitDate;
      if (updated !== undefined) return new Date(updated).toISOString();
      throw new Error(`lastmod: no commit touches ${prefix}${file} (${url})`);
    },
  };
}
