"use client";

import { useEffect, useState } from "react";
import styles from "./report.module.css";

export default function AccountReport() {
  const [report, setReport] = useState(null);
  useEffect(() => {
    let controller;
    function load() {
      controller?.abort();
      controller = new AbortController();
      const signal = controller.signal;
      setReport(null);
      fetch("/api/v1/reports/read", {
        method: "POST",
        signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: location.hash.slice(1) }),
        credentials: "omit",
        referrerPolicy: "no-referrer",
        cache: "no-store",
      }).then(async response => {
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!signal.aborted) setReport(data);
      }).catch(() => { if (!signal.aborted) setReport(false); });
    }
    load();
    window.addEventListener("hashchange", load);
    window.addEventListener("pageshow", load);
    return () => {
      controller.abort();
      window.removeEventListener("hashchange", load);
      window.removeEventListener("pageshow", load);
    };
  }, []);
  return (
    <main className={styles.report}>
      <header>OpenClay <span>Read only</span></header>
      <h1>Selected accounts</h1>
      <section aria-live="polite">
        {report === null ? <p>Loading report…</p> : !report ?
          <p>This report is unavailable. Ask the sender for a new link.</p> :
          <>
            <p>{report.accounts.length} selected · Link expires {new Date(report.expires_at).toLocaleString()}</p>
            {report.accounts.map(({domain, reason, sources}, i) =>
              <article key={i}>
                <h2>{domain}</h2>
                <p>{reason}</p>
                <footer>Sources {sources.map(source => source.startsWith("https://") ?
                  <a key={source} href={source} rel="noopener noreferrer" target="_blank">{source.slice(8)}</a> :
                  <span key={source}>{source}</span>)}</footer>
              </article>
            )}
          </>}
      </section>
    </main>
  );
}
