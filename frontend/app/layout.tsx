import type { Metadata, Viewport } from "next";
import { webBrand } from "./web-brand";
import "./globals.css";

export const metadata: Metadata = {
  title: webBrand.name,
  description: webBrand.description,
  manifest: "/manifest.webmanifest",
  icons: { icon: webBrand.icons.small, apple: webBrand.icons.apple },
  appleWebApp: { capable: true, title: webBrand.shortName, statusBarStyle: "default" },
};

export const viewport: Viewport = {
  colorScheme: "dark light",
  themeColor: [
    { media: "(prefers-color-scheme: dark)", color: webBrand.dark },
    { media: "(prefers-color-scheme: light)", color: webBrand.light },
  ],
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
