import type { ReactNode } from "react";
import "./globals.css";
import { TopBar } from "./top-bar";

export const metadata = { title: "GP voice receptionist" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en-GB">
      <body>
        <TopBar />
        {children}
      </body>
    </html>
  );
}
