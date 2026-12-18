"use client";

import { useState, useRef } from "react";
import { notFound } from "next/navigation";
import { Brand, Icon, ThemeSwitch } from "../shell";
import "./preview.css";

// Only synthetic counts from the bundled sample. No calls to the research API.
const sample = [
  ["Cisco", 200],
  ["Intel", 220],
  ["Disney", 480],
  ["Visa", 500],
  ["Mastercard", 520],
];

export default function MotionPreview() {
  if (process.env.NODE_ENV === "production") notFound();
  return <Samples />;
}

function Samples() {
  const [tight, setTight] = useState(false);
  const [slow, setSlow] = useState(false);
  const [selected, setSelected] = useState(sample[0]);
  const [closing, setClosing] = useState(false);
  const drawer = useRef(null);
  function close() {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches)
      drawer.current.close();
    else setClosing(true);
  }
  return (
    <main className={"motion" + (slow ? " slow" : "")}>
      <header>
        <Brand />
        <a href="/">Back to workspace</a>
        <ThemeSwitch />
      </header>
      <div className="motionTitle">
        <h2>Motion preview</h2>
        <label>
          <input
            type="checkbox"
            checked={slow}
            onChange={(e) => setSlow(e.target.checked)}
          />
          Half speed
        </label>
      </div>
      <p>
        Change the threshold, open a source, or switch themes. These examples
        use synthetic employee counts and leave the workspace data untouched.
      </p>
      <section className="demo">
        <div className="demoBar">
          <div>
            <h3>Employee threshold</h3>
            <span>Five sample companies</span>
          </div>
          <div
            className="threshold"
            role="group"
            aria-label="Minimum employee count"
          >
            <span
              className={tight ? "slider second" : "slider"}
              aria-hidden="true"
            />
            {[200, 500].map((n) => (
              <button
                type="button"
                key={n}
                aria-pressed={tight === (n === 500)}
                onClick={() => setTight(n === 500)}
              >
                {n}+
              </button>
            ))}
          </div>
        </div>
        <div className="demoRows" aria-live="polite">
          {sample.map(([name, n]) => {
            const dropped = tight && n < 500;
            return (
              <div key={name} className="demoRow">
                <strong>{name}</strong>
                <button
                  type="button"
                  aria-label={"Inspect " + name}
                  onClick={() => {
                    setSelected([name, n]);
                    setClosing(false);
                    drawer.current.showModal();
                  }}
                >
                  <Icon name="search" />
                  {n}
                </button>
                <span
                  className={dropped ? "lost" : "kept"}
                  key={n < 500 ? String(tight) : "still"}
                >
                  {dropped ? "Dropped" : "Qualified"}
                </span>
              </div>
            );
          })}
        </div>
        <div className="demoBar">
          <b>{tight ? "2 of 5 qualified" : "5 of 5 qualified"}</b>
          <button
            type="button"
            onClick={() => {
              setSelected(sample[2]);
              setClosing(false);
              drawer.current.showModal();
            }}
          >
            View evidence
          </button>
        </div>
      </section>
      <dl className="motionNotes">
        <div>
          <dt>Theme switch</dt>
          <dd>120 ms</dd>
          <p>The new icon settles into place. The grid stays still.</p>
        </div>
        <div>
          <dt>Qualification</dt>
          <dd>220 ms</dd>
          <p>Only rows crossing the threshold get a highlight.</p>
        </div>
        <div>
          <dt>Evidence</dt>
          <dd>240 ms</dd>
          <p>The panel slides in from the right and closes faster.</p>
        </div>
      </dl>
      <dialog
        ref={drawer}
        aria-label="Sample evidence"
        className={closing ? "leaving" : ""}
        onCancel={(e) => {
          e.preventDefault();
          close();
        }}
        onAnimationEnd={(e) => {
          if (e.animationName === "dismissEvidence") drawer.current.close();
        }}
        onClose={() => setClosing(false)}
      >
        <button type="button" className="close" onClick={close}>
          <Icon name="close" />
          Close
        </button>
        <h2>{selected[0]}</h2>
        <article>
          <h3>Employees</h3>
          <blockquote>
            <span>Sample CSV</span>
            <p>Count = {selected[1]}</p>
          </blockquote>
          <p>
            {selected[1]} employees{" "}
            {selected[1] >= (tight ? 500 : 200) ? "meets" : "falls below"} the{" "}
            {tight ? 500 : 200} employee threshold.
          </p>
        </article>
      </dialog>
    </main>
  );
}
