import type { APIRoute } from "astro";
import { readFileSync } from "node:fs";
import { beta } from "../data/site";

// Preserve public attribution routes without duplicating the repository's legal files.
export function getStaticPaths() {
  return ["notice", "license", "changelog"].map(file => ({ params: { file } }));
}

export const GET: APIRoute = ({ params }) => {
  const text = params.file === "changelog"
    ? `Warding for macOS ${beta.version} — supervised beta\n${beta.summary}\n${beta.release}\n`
    : readFileSync(params.file === "notice" ? "../NOTICE" : "../LICENSE", "utf8");
  return new Response(text, { headers: { "Content-Type": "text/plain; charset=utf-8" } });
};
