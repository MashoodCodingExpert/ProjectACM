import type { Metadata, Viewport } from "next";
import "@fontsource-variable/bricolage-grotesque/wght.css";
import "@fontsource-variable/inter/wght.css";
import "@fontsource/atkinson-hyperlegible-next/latin-400.css";
import "@fontsource/atkinson-hyperlegible-next/latin-700.css";
import "./globals.css";
import { SiteHeader } from "@/components/SiteHeader";

export const metadata: Metadata = {
  title: "UTD Student Budget Planner",
  description:
    "Build an affordable monthly living plan for UT Dallas: rent, food and everyday costs, with every estimate labeled.",
};

// Never disable user zoom (WCAG 1.4.4).
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

const themeScript = `try{var t=localStorage.getItem("sb.theme");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body className="flex min-h-screen flex-col">
        <a href="#main" className="skip-link">
          Skip to main content
        </a>
        <SiteHeader />
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6">
          {children}
        </main>
        <footer className="border-t border-mist py-6 text-sm text-ink-muted">
          <div className="mx-auto flex max-w-6xl flex-col gap-2 px-4 sm:px-6">
            <p className="prose-width">
              Financial and nutrition planning estimates, not professional advice. Verify costs,
              labels, availability and lease rules before you commit.
            </p>
            <nav aria-label="Footer">
              <ul className="flex flex-wrap gap-4">
                <li>
                  <a className="underline underline-offset-4" href="/privacy">
                    Privacy and your data
                  </a>
                </li>
                <li>
                  <a className="underline underline-offset-4" href="/accessibility">
                    Accessibility statement
                  </a>
                </li>
              </ul>
            </nav>
          </div>
        </footer>
      </body>
    </html>
  );
}
