import type { Metadata, Viewport } from "next";
import { Urbanist } from "next/font/google";
import { NuqsAdapter } from "nuqs/adapters/next/app";
import { Suspense, type ReactNode } from "react";
import { Toaster } from "sonner";
import { MethodologyProvider } from "@/components/methodology";
import { TabBar, Topbar } from "@/components/topbar";
import { DataProvider } from "@/lib/data";
import "./globals.css";

const urbanist = Urbanist({ subsets: ["latin"], weight: ["500", "700"], variable: "--font-urbanist" });

export const metadata: Metadata = {
  title: { default: "TaniJawa Watch", template: "%s, TaniJawa Watch" },
  description: "Rice planting calendar and extreme convective rain monitor for Java, from CHIRPS and Himawari-9.",
  icons: "/brand-mark.svg",
};
export const viewport: Viewport = { themeColor: "#131313" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={urbanist.variable}>
      <body className="flex min-h-dvh flex-col bg-frame lg:h-dvh lg:min-h-[800px]">
        <a href="#main" className="sr-only z-50 rounded-sm bg-accent px-4 py-2 font-bold focus:not-sr-only focus:fixed focus:top-3 focus:left-3">Skip to content</a>
        <NuqsAdapter>
          <Suspense>
            <DataProvider>
              <MethodologyProvider>
                <Topbar />
                <main id="main" className="flex min-h-0 flex-1 flex-col md:px-3 md:pb-3">{children}</main>
                <TabBar />
              </MethodologyProvider>
            </DataProvider>
          </Suspense>
        </NuqsAdapter>
        <Toaster
          position="bottom-center"
          duration={4000}
          mobileOffset={{ bottom: 84 }}
          toastOptions={{ unstyled: true, classNames: { toast: "flex min-h-11 w-full items-center gap-2 rounded-md bg-frame px-4 py-3 text-label text-on-dark shadow-floating ring-1 ring-frame-hover", content: "flex-1", title: "w-full", icon: "text-accent", closeButton: "order-last rounded-sm p-1 hover:bg-frame-raised" } }}
        />
      </body>
    </html>
  );
}
