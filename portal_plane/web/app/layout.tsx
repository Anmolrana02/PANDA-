import type { Metadata } from "next";
import { Suspense } from "react";
import { Inter, Space_Grotesk } from "next/font/google";

import { SideNav } from "@/components/shell/SideNav";
import "./globals.css";

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
});

const spaceGrotesk = Space_Grotesk({
  variable: "--font-space-grotesk",
  subsets: ["latin"],
  weight: ["600", "700"],
});

export const metadata: Metadata = {
  title: "PANDA review",
  description: "Provider directory audits",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`${inter.variable} ${spaceGrotesk.variable} h-full antialiased`}
    >
      <body className="min-h-full md:flex">
        {/* usePathname reads the URL, so with Cache Components it sits in Suspense. */}
        <Suspense fallback={<aside className="bg-ink md:w-60 md:shrink-0" />}>
          <SideNav />
        </Suspense>
        <div className="min-w-0 flex-1 px-4 py-6 md:px-7">{children}</div>
      </body>
    </html>
  );
}
