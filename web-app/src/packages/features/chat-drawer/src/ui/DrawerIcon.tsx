import type { ReactNode, SVGProps } from "react";

type DrawerIconName =
  | "brand"
  | "collapse"
  | "expand"
  | "newChat"
  | "search"
  | "upload"
  | "corpus"
  | "pin"
  | "trash"
  | "settings";

const paths: Record<DrawerIconName, ReactNode> = {
  brand: <><path d="M12 2.8 14.7 9l6.5 1-4.7 4.5 1.1 6.4L12 17.8l-5.6 3.1 1.1-6.4L2.8 10l6.5-1L12 2.8Z" /><path d="m18.7 3 .5 1.5 1.5.5-1.5.5-.5 1.5-.5-1.5-1.5-.5 1.5-.5.5-1.5Z" /></>,
  collapse: <><path d="M4 5.5h16M4 12h16M4 18.5h16" /><path d="m9 8 4 4-4 4" /></>,
  expand: <><path d="M4 6h16M4 12h16M4 18h16" /></>,
  newChat: <><path d="M12 5v14M5 12h14" /><path d="M20 14v5a1 1 0 0 1-1 1h-5" /></>,
  search: <><circle cx="10.8" cy="10.8" r="6.8" /><path d="m16 16 4.2 4.2" /></>,
  upload: <><path d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5" /><path d="M5 14.5v4A1.5 1.5 0 0 0 6.5 20h11a1.5 1.5 0 0 0 1.5-1.5v-4" /></>,
  corpus: <><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5v-15Z" /><path d="M4 17.5A2.5 2.5 0 0 1 6.5 15H20M8 7h8M8 10h6" /></>,
  pin: <><path d="m15 4 5 5-3 1-3.5 3.5-.5 4.5-2 2-1-6-5-5 2-2 4.5-.5L15 4Z" /><path d="m9 15-5 5" /></>,
  trash: <><path d="M4 7h16M10 11v6m4-6v6M6 7l1 13h10l1-13M9 7V4h6v3" /></>,
  settings: <><circle cx="12" cy="12" r="3" /><path d="m19.4 15 .1.1 1.4 1.1-1.4 2.4-1.7-.7a8 8 0 0 1-1.7 1l-.3 1.8h-2.8l-.3-1.8a8 8 0 0 1-1.7-1l-1.7.7-1.4-2.4 1.4-1.1a7 7 0 0 1 0-2l-1.4-1.1 1.4-2.4 1.7.7a8 8 0 0 1 1.7-1l.3-1.8h2.8l.3 1.8a8 8 0 0 1 1.7 1l1.7-.7 1.4 2.4-1.4 1.1a7 7 0 0 1 0 2Z" transform="translate(-1.5 -1.5) scale(1.125)" /></>,
};

export function DrawerIcon({
  name,
  className = "h-[18px] w-[18px]",
  ...props
}: SVGProps<SVGSVGElement> & { name: DrawerIconName }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      {...props}
    >
      {paths[name]}
    </svg>
  );
}
