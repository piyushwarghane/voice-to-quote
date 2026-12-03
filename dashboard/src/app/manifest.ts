import type { MetadataRoute } from "next";

// Lets contractors add the dashboard to their phone's home screen. Icons: backend/scripts/make_icons.py.
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Mannchaha",
    short_name: "Mannchaha",
    description: "Your quotes, customers, payments and rate card.",
    start_url: "/",
    display: "standalone",
    background_color: "#121212",
    theme_color: "#121212",
    icons: [
      { src: "/icon-192.png", sizes: "192x192", type: "image/png" },
      { src: "/icon-512.png", sizes: "512x512", type: "image/png" },
      { src: "/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}
