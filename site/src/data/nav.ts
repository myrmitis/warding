import { site } from "./site";

export interface NavLink {
  label: string;
  href: string;
  external?: boolean;
}

export const primaryNav: NavLink[] = [
  { label: "Product tour", href: "/#product" },
  { label: "Agents", href: "/registry/" },
  { label: "Security", href: "/security/" },
  { label: "Quickstart", href: "/quickstart/" },
];

export const footerColumns: { title: string; links: NavLink[] }[] = [
  {
    title: "Product",
    links: [
      { label: "Mac beta", href: "/quickstart/" },
      { label: "Supported agents", href: "/registry/" },
      { label: "Approvals", href: "/approvals/" },
      { label: "Channels", href: "/channels/" },
      { label: "Schedule", href: "/schedule/" },
      { label: "Agent Worlds", href: "/agent-worlds/" },
    ],
  },
  {
    title: "Resources",
    links: [
      { label: "Guides", href: "/guides/" },
      { label: "Docs", href: `${site.githubRepo}/tree/main/docs`, external: true },
      { label: "Install from source", href: "/source/" },
      { label: "Verification log", href: "/verified/" },
      { label: "Changelog", href: "/changelog/" },
      { label: "Compare", href: "/compare/" },
    ],
  },
  {
    title: "Project",
    links: [
      { label: "About", href: "/about/" },
      { label: "Pricing", href: "/pricing/" },
      { label: "Lineage", href: "/lineage/" },
      { label: "License", href: "/license.txt" },
      { label: "Notices", href: "/notice.txt" },
    ],
  },
  {
    title: "Help",
    links: [
      { label: "Beta feedback", href: `${site.githubRepo}/issues/new/choose`, external: true },
      { label: "Security", href: "/security/" },
      { label: "Report a vulnerability", href: "/security/#report" },
      { label: "Privacy", href: "/privacy/" },
      { label: "Terms", href: "/terms/" },
    ],
  },
];
