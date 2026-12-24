/** The Ambrose mark. Its bar takes the colour set by `--logo-bar`. */
export default function Logo() {
  return (
    <svg className="logo" viewBox="0 0 100 100" aria-hidden="true">
      <path fill="currentColor" d="M39 8h22l33 84H73L50 31 27 92H6z" />
      <path className="logo-bar" d="M20 57h62l3 17H16z" />
    </svg>
  );
}
