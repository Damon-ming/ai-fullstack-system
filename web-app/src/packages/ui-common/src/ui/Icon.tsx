import type { ReactNode, SVGProps } from "react";

export type IconName =
  | "brand"
  | "collapse"
  | "expand"
  | "collapseAll"
  | "expandAll"
  | "moreVertical"
  | "newChat"
  | "search"
  | "upload"
  | "download"
  | "refresh"
  | "corpus"
  | "pin"
  | "trash"
  | "settings"
  | "close"
  | "check"
  | "copy"
  | "file"
  | "folder"
  | "warning"
  | "eye"
  | "eyeOff"
  | "stop"
  | "chevronRight"
  | "menu"
  | "brain"
  | "arrowUp"
  | "arrowDown";

const paths: Record<IconName, ReactNode> = {
  brand: (
    <>
      <path d="M12 2.8 14.7 9l6.5 1-4.7 4.5 1.1 6.4L12 17.8l-5.6 3.1 1.1-6.4L2.8 10l6.5-1L12 2.8Z" />
      <path d="m18.7 3 .5 1.5 1.5.5-1.5.5-.5 1.5-.5-1.5-1.5-.5 1.5-.5.5-1.5Z" />
    </>
  ),
  collapse: (
    <>
      <path d="M4 5.5h16M4 12h16M4 18.5h16" />
      <path d="m9 8 4 4-4 4" />
    </>
  ),
  expand: <path d="M4 6h16M4 12h16M4 18h16" />,
  collapseAll: (
    <>
      <path d="M4 12h16M8 4l4 4 4-4M8 20l4-4 4 4" />
    </>
  ),
  expandAll: (
    <>
      <path d="M4 12h16M8 8l4-4 4 4M8 16l4 4 4-4" />
    </>
  ),
  moreVertical: (
    <>
      <circle cx="12" cy="5" r="1" />
      <circle cx="12" cy="12" r="1" />
      <circle cx="12" cy="19" r="1" />
    </>
  ),
  newChat: (
    <>
      <path d="M12 5v14M5 12h14" />
      <path d="M20 14v5a1 1 0 0 1-1 1h-5" />
    </>
  ),
  search: (
    <>
      <circle cx="10.8" cy="10.8" r="6.8" />
      <path d="m16 16 4.2 4.2" />
    </>
  ),
  upload: (
    <>
      <path d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5" />
      <path d="M5 14.5v4A1.5 1.5 0 0 0 6.5 20h11a1.5 1.5 0 0 0 1.5-1.5v-4" />
    </>
  ),
  download: (
    <>
      <path d="M12 4v12m0 0 4.5-4.5M12 16l-4.5-4.5" />
      <path d="M5 16v3a1.5 1.5 0 0 0 1.5 1.5h11A1.5 1.5 0 0 0 19 19v-3" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 7v5h-5" />
      <path d="M4 17a9 9 0 0 0 15-5" />
      <path d="M4 7v5h5" />
      <path d="M20 17a9 9 0 0 1-15-5" />
    </>
  ),
  corpus: (
    <>
      <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5v-15Z" />
      <path d="M4 17.5A2.5 2.5 0 0 1 6.5 15H20M8 7h8M8 10h6" />
    </>
  ),
  pin: (
    <>
      <path d="m15 4 5 5-3 1-3.5 3.5-.5 4.5-2 2-1-6-5-5 2-2 4.5-.5L15 4Z" />
      <path d="m9 15-5 5" />
    </>
  ),
  trash: <path d="M4 7h16M10 11v6m4-6v6M6 7l1 13h10l1-13M9 7V4h6v3" />,
  settings: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path
        d="M19.4 15a8 8 0 0 0 0-6l1.4-1.1-1.6-2.8-1.7.7a8 8 0 0 0-5.1-2.9L12 1h-3l-.4 1.9a8 8 0 0 0-3.3 2L3.6 4 2 6.8l1.5 1.1a8 8 0 0 0 0 6L2 15l1.6 2.8 1.7-.7a8 8 0 0 0 3.3 2L9 21h3l.4-1.9a8 8 0 0 0 3.3-2l1.7.7L19 15l.4-.1Z"
        transform="translate(1 1) scale(.92)"
      />
    </>
  ),
  close: <path d="m6 6 12 12M18 6 6 18" />,
  check: <path d="m5 12 4 4L19 6" />,
  copy: (
    <>
      <rect x="8" y="8" width="12" height="12" rx="2" />
      <path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" />
    </>
  ),
  file: (
    <>
      <path d="M7 4.5h7l4 4v11H7a2 2 0 0 1-2-2v-11a2 2 0 0 1 2-2Z" />
      <path d="M14 4.5v4h4M9 13h6M9 16.5h6" />
    </>
  ),
  folder: (
    <path d="M3.5 7A2.5 2.5 0 0 1 6 4.5h4l2 2h6A2.5 2.5 0 0 1 20.5 9v8A2.5 2.5 0 0 1 18 19.5H6A2.5 2.5 0 0 1 3.5 17V7Z" />
  ),
  warning: (
    <>
      <path d="M10.3 4.8 2.9 17.5A1.7 1.7 0 0 0 4.4 20h15.2a1.7 1.7 0 0 0 1.5-2.5L13.7 4.8a2 2 0 0 0-3.4 0Z" />
      <path d="M12 9v4m0 3h.01" />
    </>
  ),
  eye: (
    <>
      <path d="M2.5 12s3.5-7 9.5-7 9.5 7 9.5 7-3.5 7-9.5 7-9.5-7-9.5-7Z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  eyeOff: (
    <>
      <path d="m3 3 18 18" />
      <path d="M10.6 10.6a2 2 0 0 0 2.8 2.8" />
      <path d="M9.9 5.2A10.8 10.8 0 0 1 12 5c5 0 8.5 4.2 9.5 7-.4 1.1-1.2 2.3-2.3 3.4M6.2 6.2C4.2 7.5 3 9.5 2.5 12c.9 2.8 4.5 7 9.5 7 1.2 0 2.3-.2 3.3-.7" />
    </>
  ),
  stop: <rect x="7" y="7" width="10" height="10" rx="2" />,
  chevronRight: <path d="m9 5 7 7-7 7" />,
  menu: <path d="M4 6h16M4 12h16M4 18h16" />,
  brain: <><path d="M12 5.2a3.2 3.2 0 0 0-5.9-1.1A3.3 3.3 0 0 0 3.5 8a3.4 3.4 0 0 0 .8 5.7A3.5 3.5 0 0 0 8 19.5a3.3 3.3 0 0 0 4-2.1V5.2Z" /><path d="M12 5.2a3.2 3.2 0 0 1 5.9-1.1A3.3 3.3 0 0 1 20.5 8a3.4 3.4 0 0 1-.8 5.7 3.5 3.5 0 0 1-3.7 5.8 3.3 3.3 0 0 1-4-2.1V5.2ZM8 8.5c1.5 0 2.5 1 2.5 2.5M16 8.5c-1.5 0-2.5 1-2.5 2.5M8.5 15c1 0 1.8-.6 2.1-1.5m5 1.5c-1 0-1.8-.6-2.1-1.5" /></>,
  arrowUp: <path d="M12 19V5m0 0-6 6m6-6 6 6" />,
  arrowDown: <path d="M12 4v16m0 0 6-6m-6 6-6-6" />,
};

export function Icon({
  name,
  className = "h-5 w-5",
  ...props
}: SVGProps<SVGSVGElement> & { name: IconName }) {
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
