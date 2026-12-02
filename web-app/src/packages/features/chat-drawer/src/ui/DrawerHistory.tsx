// web-app/src/packages/features/chat-drawer/src/ui/DrawerHistory.tsx
import React from "react";
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { useDrawerHistoryHook } from "../hook/useDrawerHistoryHook";
import { useTranslation } from "@ming/i18n";
import { Button, Dialog, Icon, useClickThrottle } from "@ming/ui-common";
import type { HistoryItem } from "@ming/feature-history-api";

interface HistoryConversationItemProps {
  item: Pick<HistoryItem, "conversationId" | "title" | "isPinned">;
  isActive: boolean;
  labels: {
    actions: string;
    pin: string;
    unpin: string;
    delete: string;
  };
  onSelect: (conversationId: string) => void;
  onPin: (conversationId: string) => void;
  onUnpin: (conversationId: string) => void;
  onDelete: (conversationId: string) => void;
}

const HistoryConversationItem: React.FC<HistoryConversationItemProps> = ({
  item,
  isActive,
  labels,
  onSelect,
  onPin,
  onUnpin,
  onDelete,
}) => {
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuPosition, setMenuPosition] = useState<{
    top: number;
    left: number;
  } | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  useLayoutEffect(() => {
    if (!menuOpen) return;
    const root = rootRef.current;
    const menu = menuRef.current;
    if (!root || !menu) return;

    const rootRect = root.getBoundingClientRect();
    const menuRect = menu.getBoundingClientRect();
    const scrollContainer = root.closest<HTMLElement>("[data-history-scroll]");
    const containerRect = scrollContainer?.getBoundingClientRect();
    const visibleTop = Math.max(0, containerRect?.top ?? 0);
    const visibleBottom = Math.min(
      window.innerHeight,
      containerRect?.bottom ?? window.innerHeight,
    );
    const spaceAbove = rootRect.top - visibleTop;
    const spaceBelow = visibleBottom - rootRect.bottom;

    const placeAbove =
      menuRect.height > spaceBelow && spaceAbove >= menuRect.height;
    const maxLeft = window.innerWidth - menuRect.width - 8;
    setMenuPosition({
      top: placeAbove
        ? rootRect.top - menuRect.height - 4
        : rootRect.bottom + 4,
      left: Math.max(8, Math.min(rootRect.right - menuRect.width, maxLeft)),
    });
  }, [menuOpen]);

  useEffect(() => {
    if (!menuOpen) return;

    const closeOnOutsidePointer = (event: PointerEvent) => {
      const target = event.target as Node;
      if (
        !rootRef.current?.contains(target) &&
        !menuRef.current?.contains(target)
      ) {
        setMenuOpen(false);
      }
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    const closeOnScrollOrResize = () => setMenuOpen(false);
    const scrollContainer = rootRef.current?.closest<HTMLElement>(
      "[data-history-scroll]",
    );

    document.addEventListener("pointerdown", closeOnOutsidePointer);
    document.addEventListener("keydown", closeOnEscape);
    scrollContainer?.addEventListener("scroll", closeOnScrollOrResize, {
      passive: true,
    });
    window.addEventListener("resize", closeOnScrollOrResize);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      document.removeEventListener("keydown", closeOnEscape);
      scrollContainer?.removeEventListener("scroll", closeOnScrollOrResize);
      window.removeEventListener("resize", closeOnScrollOrResize);
    };
  }, [menuOpen]);

  const runAction = (action: (conversationId: string) => void) => {
    setMenuOpen(false);
    action(item.conversationId);
  };

  return (
    <div
      ref={rootRef}
      data-history-item-id={item.conversationId}
      className={`group relative flex min-h-10 w-full items-center rounded-xl text-base transition duration-200 ${
        isActive
          ? "bg-white font-semibold text-blue-700 shadow-sm ring-1 ring-blue-100"
          : "text-slate-600 hover:bg-white/80 hover:text-slate-900"
      }`}
    >
      <button
        type="button"
        onClick={() => runAction(onSelect)}
        className="h-full min-w-0 flex-1 truncate px-3 text-left focus-visible:outline-none"
      >
        {item.title}
      </button>
      <button
        type="button"
        title={labels.actions}
        aria-label={labels.actions}
        aria-haspopup="true"
        aria-expanded={menuOpen}
        aria-controls={menuId}
        onClick={() => setMenuOpen((open) => !open)}
        className="mr-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-400 opacity-100 transition duration-150 hover:bg-slate-100 hover:text-slate-700 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover:opacity-100"
      >
        <Icon name="moreVertical" className="h-4 w-4" />
      </button>
      {menuOpen && (
        createPortal(
          <div
            id={menuId}
            ref={menuRef}
            style={
              menuPosition
                ? { top: menuPosition.top, left: menuPosition.left }
                : { top: 0, left: 0, visibility: "hidden" }
            }
            className="fixed z-[100] min-w-44 rounded-xl border border-slate-200/90 bg-white p-1.5 text-slate-700 shadow-xl shadow-slate-900/10 ring-1 ring-black/5"
          >
            <button
              type="button"
              onClick={() => runAction(item.isPinned ? onUnpin : onPin)}
              className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm transition-colors hover:bg-blue-50 hover:text-blue-700 focus-visible:bg-blue-50 focus-visible:outline-none"
            >
              <Icon name="pin" className="h-4 w-4 shrink-0" />
              <span>{item.isPinned ? labels.unpin : labels.pin}</span>
            </button>
            <button
              type="button"
              onClick={() => runAction(onDelete)}
              className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm text-rose-600 transition-colors hover:bg-rose-50 focus-visible:bg-rose-50 focus-visible:outline-none"
            >
              <Icon name="trash" className="h-4 w-4 shrink-0" />
              <span>{labels.delete}</span>
            </button>
          </div>,
          document.body,
        )
      )}
    </div>
  );
};

export const DrawerHistory: React.FC = () => {
  const { t } = useTranslation("chat-drawer");
  const {
    list,
    groups,
    activeConversationId,
    loading,
    selectChat,
    deleteConfirmationId,
    deleteError,
    requestDeleteHistory,
    cancelDeleteHistory,
    confirmDeleteHistory,
    pin,
    unpin,
    hasMore,
    loadMore,
    isLoadingMore,
  } = useDrawerHistoryHook();
  const throttledSelectChat = useClickThrottle(selectChat);
  const throttledPin = useClickThrottle(pin);
  const throttledUnpin = useClickThrottle(unpin);
  const historyNavRef = useRef<HTMLElement>(null);
  const previousItemRectsRef = useRef(new Map<string, DOMRect>());

  const captureHistoryItemRects = () => {
    const nav = historyNavRef.current;
    if (!nav) return;
    previousItemRectsRef.current = new Map(
      Array.from(
        nav.querySelectorAll<HTMLElement>("[data-history-item-id]"),
      ).map((element) => [
        element.dataset.historyItemId ?? "",
        element.getBoundingClientRect(),
      ]),
    );
  };

  const animateHistoryItemReorder = useCallback(() => {
    const nav = historyNavRef.current;
    if (!nav) return;

    const currentRects = new Map<string, DOMRect>();
    const reduceMotion = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;

    for (const element of nav.querySelectorAll<HTMLElement>(
      "[data-history-item-id]",
    )) {
      const id = element.dataset.historyItemId ?? "";
      const currentRect = element.getBoundingClientRect();
      const previousRect = previousItemRectsRef.current.get(id);
      currentRects.set(id, currentRect);

      if (
        !reduceMotion &&
        previousRect &&
        typeof element.animate === "function"
      ) {
        const deltaX = previousRect.left - currentRect.left;
        const deltaY = previousRect.top - currentRect.top;
        if (Math.abs(deltaX) > 1 || Math.abs(deltaY) > 1) {
          const distance = Math.hypot(deltaX, deltaY);
          element.animate(
            [
              { transform: `translate(${deltaX}px, ${deltaY}px)` },
              { transform: "translate(0, 0)" },
            ],
            {
              duration: Math.min(240, Math.max(160, distance * 0.12)),
              easing: "cubic-bezier(0.2, 0.8, 0.2, 1)",
            },
          );
        }
      }
    }

    previousItemRectsRef.current = currentRects;
  }, []);

  useLayoutEffect(() => {
    animateHistoryItemReorder();
  }, [animateHistoryItemReorder, groups]);

  const handlePin = (conversationId: string) => {
    captureHistoryItemRects();
    throttledPin(conversationId);
  };

  const handleUnpin = (conversationId: string) => {
    captureHistoryItemRects();
    throttledUnpin(conversationId);
  };

  // 滚动接近底部时加载下一页：历史会话可能远超首屏加载的 20 条
  const handleScroll = (event: React.UIEvent<HTMLDivElement>) => {
    const { scrollTop, scrollHeight, clientHeight } = event.currentTarget;
    captureHistoryItemRects();
    if (hasMore && scrollHeight - scrollTop - clientHeight < 40) {
      loadMore();
    }
  };

  if (loading) {
    return (
      <div className="ui-scrollbar min-h-0 flex-1 overflow-y-auto px-4 py-4">
        <div className="animate-pulse space-y-3">
          <div className="h-3 w-24 rounded-full bg-slate-200/80" />
          <div className="h-10 rounded-xl bg-slate-100" />
          <div className="h-10 rounded-xl bg-slate-100" />
          <div className="h-10 rounded-xl bg-slate-100" />
        </div>
        <span className="sr-only">{t("history.loading")}</span>
      </div>
    );
  }

  if (list.length === 0) {
    return (
      <div className="ui-scrollbar min-h-0 flex-1 overflow-y-auto px-4 py-4">
        {deleteError && (
          <p role="alert" className="mb-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
            {deleteError}
          </p>
        )}
      </div>
    );
  }

  return (
    <div
      data-history-scroll
      className="ui-scrollbar min-h-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain"
      onScroll={handleScroll}
    >
      <div className="px-4 py-2 text-xs font-semibold uppercase tracking-wide text-gray-400">
        {t("history.title")}{" "}
        <span className="ml-1 text-sm font-semibold text-gray-400">{list.length}</span>
      </div>
      {deleteError && (
        <p role="alert" className="mx-3 mb-2 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
          {deleteError}
        </p>
      )}
      <nav ref={historyNavRef} className="space-y-4 px-3 pb-4">
        {groups.map((group) => (
          <React.Fragment key={group.label}>
            <div className="px-2 pb-1.5 pt-2 text-xs font-semibold uppercase tracking-[0.12em] text-slate-400">
              {group.isPinnedGroup ? t("history.pinned") : group.label}
            </div>
            {group.items.map((item) => (
              <HistoryConversationItem
                key={item.conversationId}
                item={item}
                isActive={activeConversationId === item.conversationId}
                labels={{
                  actions: t("history.actions"),
                  pin: t("history.pin"),
                  unpin: t("history.unpin"),
                  delete: t("history.delete"),
                }}
                onSelect={throttledSelectChat}
                onPin={handlePin}
                onUnpin={handleUnpin}
                onDelete={requestDeleteHistory}
              />
            ))}
          </React.Fragment>
        ))}
      </nav>
      {isLoadingMore && (
        <div className="py-2 text-center text-xs text-gray-400">
          {t("history.loading")}
        </div>
      )}
      {deleteConfirmationId && (
        <Dialog
          role="alertdialog"
          onClose={cancelDeleteHistory}
          labelledBy="history-delete-title"
          describedBy="history-delete-message"
          zIndex={50}
          panelClassName="mx-4 max-w-[420px] p-7"
        >
            <h2
              id="history-delete-title"
              className="text-lg font-semibold text-gray-800"
            >
              {t("history.deleteConfirmTitle")}
            </h2>
            <p
              id="history-delete-message"
              className="mt-2 text-sm text-gray-500"
            >
              {t("history.deleteConfirmMessage")}
            </p>
            <div className="mt-6 flex justify-end gap-3">
              <Button
                variant="secondary"
                size="sm"
                autoFocus
                onClick={cancelDeleteHistory}
              >
                {t("history.cancel")}
              </Button>
              <Button
                variant="danger"
                size="sm"
                cooldownMs={400}
                onClick={confirmDeleteHistory}
              >
                {t("history.confirmDelete")}
              </Button>
            </div>
        </Dialog>
      )}
    </div>
  );
};
