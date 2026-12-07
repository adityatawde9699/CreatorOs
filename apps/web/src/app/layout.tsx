import type { Metadata } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "CreatorOS", template: "%s · CreatorOS" },
  description: "Research, evidence-grounded content and analytics for creators.",
};

// Applies the saved theme before first paint so there is no flash of the wrong theme.
const themeScript = `(function(){try{var p=localStorage.getItem("creatoros-theme")||"system";var d=p==="dark"||(p==="system"&&matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.dataset.theme=d?"dark":"light";}catch(e){}})();`;

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
