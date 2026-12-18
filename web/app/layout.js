import "./style.css";

export const metadata = { title: "OpenClay" };

const initMode = `try {
  const mode = localStorage.getItem("openclay.mode");
  if (mode === "light" || mode === "dark") document.documentElement.dataset.mode = mode;
} catch {}`;

export default function Layout({ children }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: initMode }} />
      </head>
      <body>
        {children}
        <noscript>Enable JavaScript to open your research tables.</noscript>
      </body>
    </html>
  );
}
