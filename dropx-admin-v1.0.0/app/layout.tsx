import { Providers } from "@/components/providers";
import { siteConfig } from "@/config/site";
import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  metadataBase: new URL(siteConfig.url),
  title: {
    default: siteConfig.name,
    template: `%s | ${siteConfig.name}`,
  },
  description: siteConfig.description,
  applicationName: siteConfig.name,
  authors: [{ name: siteConfig.author.name }],
  creator: siteConfig.author.name,
  publisher: siteConfig.author.name,
  keywords: ["EMSP", "PÉDAGO PILOT", "emploi du temps", "suivi pédagogique"],
  openGraph: {
    type: "website",
    siteName: siteConfig.name,
    title: siteConfig.name,
    description: siteConfig.description,
    url: siteConfig.url,
    images: [{ url: "/brand/pedago-pilot-logo.png", alt: "Logo PÉDAGO PILOT" }],
  },
  twitter: {
    card: "summary_large_image",
    title: siteConfig.name,
    description: siteConfig.description,
    images: ["/brand/pedago-pilot-logo.png"],
  },
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f7f8f6" },
    { media: "(prefers-color-scheme: dark)", color: "#10231a" },
  ],
};

const organization = {
  "@type": "Organization",
  "@id": `${siteConfig.url}/#emsp`,
  name: siteConfig.author.name,
  logo: `${siteConfig.url}/brand/pedago-pilot-logo.png`,
};

const jsonLd = {
  "@context": "https://schema.org",
  "@graph": [
    organization,
    {
      "@type": "SoftwareApplication",
      name: siteConfig.name,
      alternateName: siteConfig.name,
      description: siteConfig.description,
      url: siteConfig.url,
      applicationCategory: "EducationalApplication",
      operatingSystem: "Web",
      softwareVersion: siteConfig.version,
      author: { "@id": organization["@id"] },
      creator: { "@id": organization["@id"] },
      publisher: { "@id": organization["@id"] },
      copyrightHolder: { "@id": organization["@id"] },
      copyrightYear: 2026,
    },
  ],
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="fr"
      suppressHydrationWarning
      className={`${geistSans.variable} ${geistMono.variable}`}
    >
      <body className="min-h-screen antialiased" suppressHydrationWarning>
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{
            __html: JSON.stringify(jsonLd).replace(/</g, "\\u003c"),
          }}
        />
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
