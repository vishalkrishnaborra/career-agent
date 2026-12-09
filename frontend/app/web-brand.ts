export const webBrand = {
  name: process.env.NEXT_PUBLIC_FRIDAY_APP_NAME?.trim() || "FRIDAY",
  shortName: process.env.NEXT_PUBLIC_FRIDAY_APP_SHORT_NAME?.trim() || "FRIDAY",
  description: process.env.NEXT_PUBLIC_FRIDAY_APP_DESCRIPTION?.trim() || "A private workspace for career intelligence.",
  dark: "#12181d",
  light: "#f5f6f3",
  icons: { small: "/icons/app-192.png", large: "/icons/app-512.png", apple: "/icons/app-180.png" },
} as const;
