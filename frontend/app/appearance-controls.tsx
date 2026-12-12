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
    const updateDisplayMode = () => {
      setStandalone(display.matches || (navigator as Navigator & { standalone?: boolean }).standalone === true);
    };
    const offer = (event: Event) => {
      event.preventDefault();
      setInstall(event as InstallEvent);
    };
    const confirmed = () => { setInstall(null); setNotice("App installed."); };
    updateDisplayMode();
    display.addEventListener("change", updateDisplayMode);
    window.addEventListener("beforeinstallprompt", offer);
    window.addEventListener("appinstalled", confirmed);
    if (process.env.NODE_ENV === "production" && window.isSecureContext && "serviceWorker" in navigator) {
      void navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).catch(() => {
        setNotice("Offline launch is unavailable in this browser.");
      });
    }
    return () => {
      display.removeEventListener("change", updateDisplayMode);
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
    {standalone ? <p className="supporting-text">Running as an installed app</p> : <>
      {install && <button className="retry-button appearance-install" type="button" onClick={() => void prompt()}>Install app</button>}
      <details className="install-help"><summary>{install ? "Installation options" : "Install app"}</summary>
        <div className="install-steps"><ul>
          <li><strong>Windows</strong> · Use the install icon in Chrome or Edge, or install from the browser menu.</li>
          <li><strong>Android</strong> · In Chrome, open the menu and choose Add to Home screen, then Install if available.</li>
          <li><strong>iPhone and iPad</strong> · In Safari, use Share, choose Add to Home Screen and turn on Open as Web App if offered.</li>
        </ul>
        <p>Use your secure workspace address on the device you want to install it on.</p></div>
      </details>
    </>}
    {notice && <span className="appearance-notice supporting-text" role="status">{notice}</span>}
  </div>;
  return target === undefined ? controls : target && createPortal(controls, target);
}
