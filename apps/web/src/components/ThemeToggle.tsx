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
  const [pref, setPref] = useState<Pref>("dark");

  useEffect(() => {
    const saved = (localStorage.getItem(KEY) as Pref | null) ?? "dark";
    setPref(saved); // eslint-disable-line react-hooks/set-state-in-effect -- read once from storage
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      if ((localStorage.getItem(KEY) ?? "dark") === "system") apply("system");
    };
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  return (
    <label className="theme-toggle">
      <span className="visually-hidden">Theme</span>
      <select
        value={pref}
        onChange={(e) => {
          const next = e.target.value as Pref;
          setPref(next);
          localStorage.setItem(KEY, next);
          apply(next);
        }}
      >
        <option value="dark">Darkroom</option>
        <option value="light">Daylight</option>
        <option value="system">Match system</option>
      </select>
    </label>
  );
}
