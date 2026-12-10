import type { Metadata } from "next";

export const metadata: Metadata = { title: "Accessibility · UTD Budget Planner" };

export default function AccessibilityPage() {
  return (
    <article className="prose-width flex flex-col gap-4">
      <h1 className="text-2xl font-bold">Accessibility statement</h1>
      <p>
        We aim to meet the Web Content Accessibility Guidelines (WCAG) 2.2 at level AA. Every screen is
        tested automatically with axe-core in light and dark themes, and the whole journey works with a
        keyboard alone.
      </p>
      <h2 className="text-xl font-bold">Known gaps</h2>
      <ul className="list-disc pl-6">
        <li>A full manual screen reader pass (NVDA and VoiceOver) has not been completed yet.</li>
        <li>Estimate ranges with two slider thumbs are not available yet; enter a single estimate instead.</li>
      </ul>
      <h2 className="text-xl font-bold">Report a problem</h2>
      <p>
        If something doesn&apos;t work for you, open an issue in the project repository describing the page and
        what happened. We&apos;ll reply and fix it.
      </p>
    </article>
  );
}
