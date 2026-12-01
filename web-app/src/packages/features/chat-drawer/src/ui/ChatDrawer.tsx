import React from "react";
import { useDrawerHeaderHook } from "../hook/useDrawerHeaderHook";
import { DrawerHeader } from "./DrawerHeader";
import { DrawerNewChat } from "./DrawerNewChat";
import { DrawerUpload } from "./DrawerUpload";
import { DrawerSearch } from "./DrawerSearch";
import { DrawerCorpus } from "./DrawerCorpus";
import { DrawerHistory } from "./DrawerHistory";
import { DrawerAccount } from "./DrawerAccount";
import { ErrorBoundary } from "./ErrorBoundary";

export const ChatDrawer: React.FC = () => {
  const { open } = useDrawerHeaderHook();

  return (
    <ErrorBoundary>
      <aside
        className={`relative z-10 flex h-full shrink-0 flex-col overflow-hidden border-r border-slate-200/80 bg-[#f7f8fc] shadow-[8px_0_28px_-24px_rgba(15,23,42,0.28)] transition-[width] duration-300 ease-out ${open ? "w-[280px]" : "w-[68px]"}`}
      >
        <DrawerHeader collapsed={!open} />
        <div className="shrink-0 space-y-1 px-3 py-3">
          <DrawerNewChat collapsed={!open} />
          <DrawerUpload collapsed={!open} />
          <DrawerSearch collapsed={!open} />
          <DrawerCorpus collapsed={!open} />
        </div>
        <div
          aria-hidden={!open}
          className={`flex min-h-0 flex-1 flex-col overflow-hidden transition-opacity duration-200 ${open ? "opacity-100" : "pointer-events-none opacity-0"}`}
        >
          <DrawerHistory />
        </div>
        <div className="mt-auto shrink-0 border-t border-slate-200/80 bg-white/50">
          <DrawerAccount collapsed={!open} />
        </div>
      </aside>
    </ErrorBoundary>
  );
};
