import type { Metadata, Viewport } from "next";
import { presentation, webBrand } from "./web-brand";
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
  themeColor: webBrand.dark,
  viewportFit: "cover",
  interactiveWidget: "resizes-content",
};

const restoreTheme = `try {
  const theme = localStorage.getItem("friday-appearance");
  if (theme === "dark" || theme === "light" || theme === "system") document.documentElement.dataset.theme = theme;
} catch {}`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head><script dangerouslySetInnerHTML={{ __html: restoreTheme }} /></head>
      <body data-motion={presentation.animation ? "on" : "off"}>{children}</body>
    </html>
  );
}
