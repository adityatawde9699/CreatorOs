"use client";

import { useEffect, useState } from "react";

type Pref = "system" | "light" | "dark";
const KEY = "creatoros-theme";

function apply(pref: Pref) {
  const dark =
    pref === "dark" ||
    (pref === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

export function ThemeToggle() {
  const [pref, setPref] = useState<Pref>("system");

  useEffect(() => {
    const saved = (localStorage.getItem(KEY) as Pref | null) ?? "system";
    setPref(saved); // eslint-disable-line react-hooks/set-state-in-effect -- read once from storage
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      if ((localStorage.getItem(KEY) ?? "system") === "system") apply("system");
    };
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  return (
    <label className="row" style={{ gap: 6 }}>
      <span className="subtle">Theme</span>
      <select
        value={pref}
        onChange={(e) => {
          const next = e.target.value as Pref;
          setPref(next);
          localStorage.setItem(KEY, next);
          apply(next);
        }}
        style={{ padding: "3px 6px", fontSize: "0.82rem" }}
      >
        <option value="system">System</option>
        <option value="light">Light</option>
        <option value="dark">Dark</option>
      </select>
    </label>
  );
}
