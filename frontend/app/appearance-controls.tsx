"use client";

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { presentation, webBrand } from "./web-brand";

type Theme = "system" | "dark" | "light";
type InstallEvent = Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: "accepted" | "dismissed" }> };

export default function AppearanceControls({ target }: { target?: HTMLElement | null }) {
  const [theme, setTheme] = useState<Theme>(presentation.defaultTheme);
  const [install, setInstall] = useState<InstallEvent | null>(null);
  const [standalone, setStandalone] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    try {
      const saved = localStorage.getItem("friday-appearance");
      if (saved === "dark" || saved === "light" || saved === "system") setTheme(saved);
    } catch { /* Browser preferences are optional. */ }
    const display = window.matchMedia("(display-mode: standalone)");
    const installed = () => {
      setStandalone(display.matches || (navigator as Navigator & { standalone?: boolean }).standalone === true);
    };
    const offer = (event: Event) => {
      event.preventDefault();
      setInstall(event as InstallEvent);
    };
    const confirmed = () => { setInstall(null); setNotice("App installed."); };
    installed();
    display.addEventListener("change", installed);
    window.addEventListener("beforeinstallprompt", offer);
    window.addEventListener("appinstalled", confirmed);
    if (process.env.NODE_ENV === "production" && window.isSecureContext && "serviceWorker" in navigator) {
      void navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).catch(() => {
        setNotice("Offline launch is unavailable in this browser.");
      });
    }
    return () => {
      display.removeEventListener("change", installed);
      window.removeEventListener("beforeinstallprompt", offer);
      window.removeEventListener("appinstalled", confirmed);
    };
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    const scheme = window.matchMedia("(prefers-color-scheme: light)");
    const updateColor = () => {
      const color = theme === "system" ? (scheme.matches ? "light" : "dark") : theme;
      document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')?.setAttribute("content", webBrand[color]);
    };
    updateColor();
    if (theme !== "system") return;
    scheme.addEventListener("change", updateColor);
    return () => scheme.removeEventListener("change", updateColor);
  }, [theme]);

  async function prompt() {
    if (!install) return;
    setInstall(null);
    try {
      await install.prompt();
      const { outcome } = await install.userChoice;
      if (outcome === "accepted") setNotice("Installation accepted.");
    } catch { setNotice("Use your browser menu to install this workspace."); }
  }

  const controls = <div className="appearance-controls">
    <div className="appearance-theme">
      <label htmlFor="appearance-theme">Theme</label>
      <select id="appearance-theme" className="profile-input" value={theme} onChange={(event) => {
        const value = event.currentTarget.value as Theme;
        setTheme(value);
        try { localStorage.setItem("friday-appearance", value); } catch { /* Applies until refresh. */ }
      }}>
        <option value="system">System</option><option value="dark">Dark</option><option value="light">Light</option>
      </select>
    </div>
    {!standalone && (install
      ? <button className="retry-button appearance-install" type="button" onClick={() => void prompt()}>Install app</button>
      : <details className="install-help"><summary>Install app</summary>
        <p>Use Install in Chrome or Edge. On iPhone or iPad, use Safari’s Share menu and choose Add to Home Screen.</p>
      </details>)}
    {notice && <span className="sr-only" role="status">{notice}</span>}
  </div>;
  return target === undefined ? controls : target && createPortal(controls, target);
}
