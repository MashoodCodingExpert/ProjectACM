import type { Metadata } from "next";
import { DeleteData } from "@/components/DeleteData";

export const metadata: Metadata = { title: "Privacy · UTD Budget Planner" };

export default function PrivacyPage() {
  return (
    <article className="prose-width flex flex-col gap-4">
      <h1 className="text-2xl font-bold">Privacy and your data</h1>
      <p>
        You use this planner without an email address or name. Your answers are linked to a private key
        stored in this browser.
      </p>
      <h2 className="text-xl font-bold">What we store</h2>
      <ul className="list-disc pl-6">
        <li>Your budget answers, housing preferences, food preferences and cost estimates.</li>
        <li>Dietary rules and allergies, used only to filter meals. They are never sent to an AI service.</li>
        <li>Request logs with a request ID, the page and timing, but not your answers.</li>
      </ul>
      <h2 className="text-xl font-bold">What we never do</h2>
      <ul className="list-disc pl-6">
        <li>Connect to your bank, or ask for passwords to other sites.</li>
        <li>Share or publish your finances, diet or contact details.</li>
      </ul>
      <h2 className="text-xl font-bold">Delete your data</h2>
      <p>
        This removes your account, answers and saved plans from our database right away. Server backups,
        if any are kept, expire on their normal schedule.
      </p>
      <DeleteData />
    </article>
  );
}
