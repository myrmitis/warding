import { beta, site } from "../data/site";

const publisher = {
  "@type": "Organization",
  name: site.publisher.name,
  url: site.publisher.url,
};

/**
 * JSON-LD builders (site-spec §1). No aggregateRating, ever.
 * `softwareVersion` is set only from a real release tag; while none exists the
 * key is omitted rather than filled with the untagged pyproject version.
 */
export function softwareApplication() {
  return {
    "@context": "https://schema.org",
    "@type": "SoftwareApplication",
    name: site.name,
    applicationCategory: "DeveloperApplication",
    operatingSystem: "macOS",
    description: site.claim,
    isAccessibleForFree: true,
    softwareVersion: beta.tag.slice("macos-".length),
    releaseNotes: beta.release,
    license: "https://www.apache.org/licenses/LICENSE-2.0",
    url: site.domain + "/",
    downloadUrl: beta.download,
    publisher,
    offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
  };
}

export function organization() {
  return {
    "@context": "https://schema.org",
    "@type": "Organization",
    name: site.company,
    url: site.domain + "/",
    logo: `${site.domain}/favicon.svg`,
    sameAs: [site.githubRepo],
  };
}

export function webSite() {
  return {
    "@context": "https://schema.org",
    "@type": "WebSite",
    name: site.name,
    url: site.domain + "/",
    publisher,
  };
}

export type InnerPageType = "WebPage" | "AboutPage" | "CollectionPage";

const innerPageTypes: Record<string, InnerPageType> = {
  "/about/": "AboutPage",
  "/channels/": "CollectionPage",
  "/compare/": "CollectionPage",
  "/guides/": "CollectionPage",
};

export function innerPageType(pathname: string): InnerPageType {
  return innerPageTypes[pathname.endsWith("/") ? pathname : pathname + "/"] ?? "WebPage";
}

const documentTypes = new Set([
  "WebPage", "AboutPage", "CollectionPage", "ContactPage", "ItemPage", "ProfilePage", "SearchResultsPage", "FAQPage",
  "QAPage", "CheckoutPage", "Article", "NewsArticle", "BlogPosting", "TechArticle", "Report", "ScholarlyArticle",
]);

export function hasDocumentType(nodes: Record<string, unknown>[]) {
  return nodes.some((n) => typeof n["@type"] === "string" && documentTypes.has(n["@type"]));
}

export function webPage({ type, name, url, description, breadcrumbId }: {
  type: InnerPageType;
  name: string;
  url: string;
  description: string;
  breadcrumbId?: string;
}) {
  return {
    "@context": "https://schema.org",
    "@type": type,
    name,
    url,
    description,
    inLanguage: "en",
    isPartOf: { "@type": "WebSite", name: site.name, url: site.domain + "/" },
    ...(breadcrumbId ? { breadcrumb: { "@id": breadcrumbId } } : {}),
  };
}

export function breadcrumbList(crumbs: { label: string; href: string }[], id?: string) {
  return {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    ...(id ? { "@id": id } : {}),
    itemListElement: crumbs.map((c, i) => ({
      "@type": "ListItem",
      position: i + 1,
      name: c.label,
      item: new URL(c.href, site.domain).toString(),
    })),
  };
}

export type FaqPart =
  | { kind: "text"; text: string }
  | { kind: "code"; text: string }
  | { kind: "link"; href: string; text: string };

export function faqPage(items: readonly { q: string; parts: readonly FaqPart[] }[]) {
  return {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: items.map((item) => ({
      "@type": "Question",
      name: item.q,
      acceptedAnswer: { "@type": "Answer", text: item.parts.map((part) => part.text).join("") },
    })),
  };
}
