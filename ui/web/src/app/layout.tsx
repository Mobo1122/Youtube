import type { Metadata } from "next";
import { fraunces, geist, jbmono } from "@/lib/fonts";
import "./globals.css";

export const metadata: Metadata = {
  title: "Midnight Control",
  description: "Pipeline console for the Midnight channels.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className={`${fraunces.variable} ${geist.variable} ${jbmono.variable}`}>
      <body className="min-h-screen bg-ink text-paper font-body antialiased">
        <GrainOverlay />
        {children}
      </body>
    </html>
  );
}

function GrainOverlay() {
  const svg = `<svg xmlns='http://www.w3.org/2000/svg' width='200' height='200'>
  <filter id='n'><feTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='2' stitchTiles='stitch'/></filter>
  <rect width='100%' height='100%' filter='url(#n)'/>
</svg>`;
  return (
    <div
      aria-hidden
      className="fixed inset-0 pointer-events-none z-50 opacity-[0.035] mix-blend-overlay"
      style={{
        backgroundImage: `url("data:image/svg+xml;utf8,${encodeURIComponent(svg)}")`,
      }}
    />
  );
}
