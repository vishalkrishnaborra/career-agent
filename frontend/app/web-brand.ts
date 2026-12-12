export const webBrand = {
  name: process.env.NEXT_PUBLIC_FRIDAY_APP_NAME?.trim() || "FRIDAY",
  shortName: process.env.NEXT_PUBLIC_FRIDAY_APP_SHORT_NAME?.trim() || "FRIDAY",
  description: process.env.NEXT_PUBLIC_FRIDAY_APP_DESCRIPTION?.trim() || "A private workspace for career intelligence.",
  dark: "#141414",
  light: "#f8f4ee",
  icons: { small: "/icons/app-192.png", large: "/icons/app-512.png", apple: "/icons/app-180.png" },
} as const;

export const presentation = {
  defaultTheme: "dark",
  mascot: process.env.NEXT_PUBLIC_FRIDAY_MASCOT !== "0",
  animation: process.env.NEXT_PUBLIC_FRIDAY_ANIMATION !== "0",
  agentAnimation: process.env.NEXT_PUBLIC_FRIDAY_AGENT_ANIMATION !== "0",
  startup: process.env.NEXT_PUBLIC_FRIDAY_STARTUP !== "0",
} as const;
