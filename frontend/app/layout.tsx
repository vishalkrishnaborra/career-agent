import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Career intelligence workspace",
  description: "A private workspace for career intelligence.",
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
