"use client";

import { Fragment, useEffect, useId, useRef, useState, type MouseEvent, type ReactNode, type Ref } from "react";

export type WorkspaceLink = { id: string; label: string };
export type WorkspaceGroup = { label: string; workspaces: { label: string; pages: WorkspaceLink[] }[] };

export function useWorkspaceFragment() {
  const [fragment, setFragment] = useState("");
  useEffect(() => {
    const sync = () => setFragment(window.location.hash.slice(1));
    sync();
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);
  return fragment;
}

function Navigation({ groups, quickLink, current, onNavigate }: {
  groups: WorkspaceGroup[]; quickLink?: WorkspaceLink; current: string; onNavigate?: (event: MouseEvent<HTMLAnchorElement>) => void;
}) {
  const nav = useRef<HTMLElement>(null);
  const accordion = useId();
  useEffect(() => {
    for (let node = nav.current?.querySelector('[aria-current="page"]')?.parentElement; node && node !== nav.current; node = node.parentElement) {
      if (node instanceof HTMLDetailsElement) node.open = true;
    }
  }, [current]);

  function link(page: WorkspaceLink) {
    return <a key={page.id} href={"#" + page.id} aria-current={current === page.id ? "page" : undefined} onClick={onNavigate}>{page.label}</a>;
  }
  return <nav ref={nav} className="dashboard-nav" aria-label="Workspaces">
    {groups.map(({ label, workspaces }, index) => <Fragment key={label}>
      <details className="nav-group" open>
        <summary>{label}</summary>
        {workspaces.map(({ label: name, pages }) => pages.length === 1 ? link(pages[0]) :
          <details key={name} className="nav-workspace" name={accordion}>
            <summary>{name}</summary>
            <div>{pages.map(link)}</div>
          </details>)}
      </details>
      {index === 0 && quickLink && <div className="nav-approvals">{link(quickLink)}</div>}
    </Fragment>)}
  </nav>;
}

export default function WorkspaceShell({ groups, quickLink, current, context, title, hideTitle, contentRef, children }: {
  groups: WorkspaceGroup[]; quickLink?: WorkspaceLink; current: string; context?: string; title: string;
  hideTitle?: boolean; contentRef?: Ref<HTMLDivElement>; children: ReactNode;
}) {
  const drawer = useRef<HTMLDialogElement>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const drawerId = useId();

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 52rem)");
    const resize = () => { if (desktop.matches) drawer.current?.close(); };
    desktop.addEventListener("change", resize);
    return () => desktop.removeEventListener("change", resize);
  }, []);

  return <div className="dashboard-grid">
    <div className="desktop-navigation"><Navigation groups={groups} quickLink={quickLink} current={current} /></div>
    <div className="mobile-navigation">
      <button type="button" className="retry-button nav-toggle" aria-haspopup="dialog" aria-controls={drawerId} aria-expanded={drawerOpen}
        onClick={() => {
          drawer.current?.showModal();
          setDrawerOpen(true);
        }}>Menu</button>
      <dialog className="workspace-drawer" id={drawerId} ref={drawer} aria-label="Workspace navigation" onClose={() => setDrawerOpen(false)}
        onClick={(event) => { if (event.target === event.currentTarget) drawer.current?.close(); }}>
        <div className="drawer-content">
          <button type="button" className="retry-button nav-toggle" onClick={() => drawer.current?.close()} autoFocus>Close menu</button>
          <Navigation groups={groups} quickLink={quickLink} current={current} onNavigate={(event) => {
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            drawer.current?.close();
            if (event.currentTarget.hash === window.location.hash) document.getElementById("destination-heading")?.focus();
          }} />
        </div>
      </dialog>
    </div>
    <div className="dashboard-content" ref={contentRef}>
      {context && <p className="destination-workspace">{context}</p>}
      <h2 tabIndex={-1} id="destination-heading" className={hideTitle ? "sr-only" : "workspace-title"}>{title}</h2>
      {children}
    </div>
  </div>;
}

export function WorkspaceNotice({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "warning" | "error" }) {
  return <p className="workspace-notice" data-tone={tone} role={tone === "error" ? "alert" : "status"}>{children}</p>;
}
