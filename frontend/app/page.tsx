import Link from "next/link";
import { CampusStatus } from "@/components/CampusStatus";

export default function Landing() {
  return (
    <div className="flex flex-col gap-8 py-6">
      <section className="flex max-w-2xl flex-col gap-4" aria-labelledby="hero">
        <h1 id="hero" className="text-3xl font-bold">
          A living plan you can afford, built around your budget.
        </h1>
        <p className="prose-width text-lg">
          Tell us what you have to spend each month and we&apos;ll split it across rent, food and
          everyday costs, with your savings set aside first. Every estimate is labeled, so you
          always know what&apos;s exact and what to check.
        </p>
        <CampusStatus />
        <div>
          <Link href="/onboarding" className="btn btn-primary text-lg">
            Build my plan
          </Link>
        </div>
      </section>

      <section aria-labelledby="how" className="panel max-w-2xl p-5">
        <h2 id="how" className="mb-3 text-xl font-bold">
          How it works
        </h2>
        <ol className="flex list-decimal flex-col gap-2 pl-6">
          <li>Answer four short steps: budget, housing, food and living costs.</li>
          <li>Say &quot;I don&apos;t know&quot; whenever you&apos;re unsure. We never treat unknown as $0.</li>
          <li>See your budget split live, with any shortfall shown in plain numbers.</li>
        </ol>
      </section>
    </div>
  );
}
