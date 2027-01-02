import type { Metadata } from "next";
import { ValidationPage } from "@/components/validation/validation-page";

export const metadata: Metadata = { title: "Satellite validation" };

export default function Page() {
  return <ValidationPage />;
}
