export const siteConfig = {
  name: "PÉDAGO PILOT",
  description:
    "Espace pédagogique EMSP pour consulter les emplois du temps, suivre les séances et la progression des modules.",
  version: "1.0.2",
  url: process.env.NEXT_PUBLIC_SITE_URL ?? "http://localhost:3000",
  author: {
    name: "École Multinationale Supérieure des Postes (EMSP)",
  },
} as const;
