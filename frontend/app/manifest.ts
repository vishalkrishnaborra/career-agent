import type { MetadataRoute } from "next";
import { webBrand } from "./web-brand";

export const dynamic = "force-static";

export default function manifest(): MetadataRoute.Manifest {
  return {
    id: "/",
    name: webBrand.name,
    short_name: webBrand.shortName,
    description: webBrand.description,
    start_url: "/",
    scope: "/",
    display: "standalone",
    background_color: webBrand.dark,
    theme_color: webBrand.dark,
    icons: [
      { src: webBrand.icons.small, sizes: "192x192", type: "image/png", purpose: "any" },
      { src: webBrand.icons.large, sizes: "512x512", type: "image/png", purpose: "any" },
      { src: webBrand.icons.large, sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}
