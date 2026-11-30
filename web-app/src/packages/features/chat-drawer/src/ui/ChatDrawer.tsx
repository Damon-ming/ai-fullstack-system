import React from "react";
import { useDrawerHeaderHook } from "../hook/useDrawerHeaderHook";
import { DrawerHeader } from "./DrawerHeader";
import { DrawerNewChat } from "./DrawerNewChat";
import { DrawerUpload } from "./DrawerUpload";
import { DrawerSearch } from "./DrawerSearch";
import { DrawerCorpus } from "./DrawerCorpus";
import { DrawerHistory } from "./DrawerHistory";
import { DrawerAccount } from "./DrawerAccount";
import { DrawerCollapsed } from "./DrawerCollapsed";
import { ErrorBoundary } from "./ErrorBoundary";

export const ChatDrawer: React.FC = () => {
  const { open } = useDrawerHeaderHook();

  return (
    <ErrorBoundary>
      {open ? (
        <aside className="relative z-10 flex h-full w-[280px] shrink-0 flex-col border-r border-slate-200/80 bg-[#f7f8fc] shadow-[8px_0_28px_-24px_rgba(15,23,42,0.28)] transition-[width] duration-300">
          <DrawerHeader />
          <div className="space-y-1 px-3 py-3">
            <DrawerNewChat />
            <DrawerUpload />
            <DrawerSearch />
            <DrawerCorpus />
          </div>
          <DrawerHistory />
          {/* 账号设置始终在最底部 */}
          <div className="mt-auto border-t border-slate-200/80 bg-white/50">
            <DrawerAccount />
          </div>
        </aside>
      ) : (
        <aside className="relative z-10 flex h-full w-[68px] shrink-0 flex-col border-r border-slate-200/80 bg-[#f7f8fc] shadow-[8px_0_28px_-24px_rgba(15,23,42,0.28)] transition-[width] duration-300">
          <DrawerCollapsed />
        </aside>
      )}
    </ErrorBoundary>
  );
};
