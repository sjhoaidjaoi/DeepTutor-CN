import type { SVGProps } from "react";

/**
 * DeepTutor-CN's temporary campus-beta mark.
 *
 * A monogram tile rather than a raster logo: it inherits the surrounding text
 * colour, so it stays legible on the sidebar, on the greeting row and on the
 * auth pages without shipping light/dark variants. This is a placeholder brand
 * for the campus beta, not a final identity — swap the SVG when the formal mark
 * is signed off.
 */
export function BrandMark({
  className = "h-6 w-6",
  ...props
}: SVGProps<SVGSVGElement>) {
  return (
    <svg
      viewBox="0 0 48 48"
      role="img"
      aria-label="DeepTutor-CN"
      className={className}
      {...props}
    >
      <rect x="2" y="2" width="44" height="44" rx="13" fill="currentColor" opacity="0.09" />
      <path
        d="M15.5 13.5h9.4C32 13.5 36 17.7 36 24s-4 10.5-11.1 10.5h-9.4v-21Z"
        fill="none"
        stroke="currentColor"
        strokeWidth="3.6"
        strokeLinejoin="round"
      />
      <circle cx="38.5" cy="10.5" r="3.2" fill="currentColor" />
    </svg>
  );
}

export default BrandMark;
