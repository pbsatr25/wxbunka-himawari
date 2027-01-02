import type { Metadata } from "next";
import { ReplayPage } from "@/components/replay/replay-page";

export const metadata: Metadata = { title: "Extreme rain replay" };

export default function Page() {
  return <ReplayPage />;
}
