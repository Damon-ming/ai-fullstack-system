// web-app/src/packages/features/corpus/src/ui/CorpusModal.tsx
import React, { useState } from "react";
import { useCorpusModalHook } from "../hook";
import { useTranslation } from "@ming/i18n";
import type { CorpusViewNode } from "../hook";

/** 递归渲染目录树节点 */
function TreeItem({
  node,
  depth,
  currentUserId,
  onDelete,
}: Readonly<{
  node: CorpusViewNode;
  depth: number;
  currentUserId: number | null;
  onDelete: (node: CorpusViewNode) => void;
}>) {
  const { t } = useTranslation("corpus");
  const [expanded, setExpanded] = useState(true);

  if (node.type === "directory") {
    const hasChildren = node.children.length > 0;
    return (
      <div>
        <button
          type="button"
          className="flex w-full items-center gap-2.5 rounded-xl py-2 text-left text-sm text-slate-600 transition duration-150 hover:bg-blue-50/70 hover:text-slate-900 disabled:cursor-default disabled:hover:bg-transparent"
          style={{ paddingLeft: `${depth * 16 + 8}px` }}
          onClick={() => hasChildren && setExpanded((v) => !v)}
          disabled={!hasChildren}
        >
          <span className="flex h-5 w-5 shrink-0 items-center justify-center text-slate-400 transition-transform duration-200">
            {hasChildren ? (
              <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className={`h-3.5 w-3.5 transition-transform duration-200 ${expanded ? "rotate-90" : ""}`}><path d="m9 5 7 7-7 7" /></svg>
            ) : null}
          </span>
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-[18px] w-[18px] shrink-0 text-amber-500"><path d="M3.5 7A2.5 2.5 0 0 1 6 4.5h4l2 2h6A2.5 2.5 0 0 1 20.5 9v8A2.5 2.5 0 0 1 18 19.5H6A2.5 2.5 0 0 1 3.5 17V7Z" /></svg>
          <span className="truncate font-medium">{node.name}</span>
        </button>
        {expanded && hasChildren && (
          <div>
            {node.children.map((child) => (
              <TreeItem
                key={`${child.type}-${child.path}`}
                node={child}
                depth={depth + 1}
                currentUserId={currentUserId}
                onDelete={onDelete}
              />
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      className="group flex items-center gap-2.5 rounded-xl py-2 text-sm text-slate-500 transition hover:bg-slate-50"
      style={{ paddingLeft: `${depth * 16 + 8}px` }}
    >
      <span className="w-5 shrink-0" />
      <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-[18px] w-[18px] shrink-0 text-blue-400"><path d="M7 3.5h7l4 4v13H7a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2Z" /><path d="M14 3.5v4h4M8.5 13h7M8.5 16.5h5" /></svg>
      <span className="flex-1 truncate text-slate-700">{node.name}</span>
      <span className="shrink-0 text-[11px] tabular-nums text-slate-400">{node.uploadDate}</span>
      <span className="shrink-0 rounded-lg bg-slate-100 px-2 py-1 text-[10px] font-medium text-slate-500">{node.displaySize}</span>
      {node.owner_id === currentUserId && node.file_id && (
        <button
          type="button"
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-300 opacity-0 transition hover:bg-rose-50 hover:text-rose-600 group-hover:opacity-100 focus:opacity-100"
          title={t("corpus.delete")}
          aria-label={`${t("corpus.delete")} ${node.name}`}
          onClick={() => onDelete(node)}
        >
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-4 w-4"><path d="m6 6 12 12M18 6 6 18" /></svg>
        </button>
      )}
    </div>
  );
}

export function CorpusModal() {
  const { t } = useTranslation("corpus");
  const {
    open,
    closeCorpus,
    treeData,
    totalFileCount,
    isLoading,
    isError,
    currentUserId,
    setPendingDelete,
    pendingDelete,
    confirmDelete,
    deleting,
    deleteError,
  } = useCorpusModalHook();

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 p-4 backdrop-blur-sm animate-ui-fade-in"
      onClick={closeCorpus}
    >
      <section
        role="dialog"
        className="flex max-h-[82vh] w-full max-w-2xl flex-col overflow-hidden rounded-[28px] border border-white/80 bg-white shadow-[0_30px_100px_-32px_rgba(15,23,42,0.42)] animate-ui-rise-in"
        onClick={(e) => e.stopPropagation()}
      >
        {/* 头部 */}
        <div className="flex items-center justify-between border-b border-slate-100 px-6 py-5 sm:px-7">
          <h2 className="text-lg font-semibold tracking-tight text-slate-800">
            {t("corpus.title")}
          </h2>
          <button
            type="button"
            className="flex h-9 w-9 items-center justify-center rounded-xl text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
            onClick={closeCorpus}
            aria-label={t("corpus.close")}
          >
            ✕
          </button>
        </div>

        {/* 内容 */}
        <div className="flex-1 overflow-y-auto px-4 py-4 sm:px-6">
          {isLoading && (
            <div className="flex items-center justify-center py-14 text-sm text-slate-400">
              {t("corpus.loading")}
            </div>
          )}
          {isError && (
            <div className="flex items-center justify-center py-14 text-sm text-rose-600">
              {t("corpus.error")}
            </div>
          )}
          {!isLoading && !isError && totalFileCount === 0 && (
            <div className="flex items-center justify-center py-14 text-sm text-slate-400">
              {t("corpus.empty")}
            </div>
          )}
          {!isLoading && !isError && totalFileCount > 0 && (
            <>
              <TreeItem
                node={treeData!}
                depth={0}
                currentUserId={currentUserId}
                onDelete={setPendingDelete}
              />
            </>
          )}
        </div>

        {/* 底部 */}
        {totalFileCount > 0 && (
          <div className="border-t border-slate-100 bg-slate-50/60 px-7 py-3.5 text-xs font-medium text-slate-400">
            {t("corpus.fileCount", { count: totalFileCount })}
          </div>
        )}
      </section>
      {pendingDelete && (
        <div
          className="fixed inset-0 z-[60] grid place-items-center bg-slate-950/45 p-4 backdrop-blur-sm animate-ui-fade-in"
          onClick={(event) => event.stopPropagation()}
        >
          <section
            role="alertdialog"
            aria-modal="true"
            className="w-full max-w-sm rounded-3xl border border-white/80 bg-white p-7 shadow-[0_25px_80px_-24px_rgba(15,23,42,0.45)] animate-ui-rise-in"
            onClick={(event) => event.stopPropagation()}
          >
            <h3 className="text-base font-semibold text-gray-800">
              {t("corpus.confirmDeleteTitle")}
            </h3>
            <p className="mt-2 break-all text-sm text-gray-500">
              {t("corpus.confirmDelete", { name: pendingDelete.name })}
            </p>
            {deleteError && (
              <p role="alert" className="mt-3 text-sm text-red-600">
                {t("corpus.deleteError")}
              </p>
            )}
            <div className="mt-6 flex justify-end gap-3">
              <button
                type="button"
                disabled={deleting}
                onClick={() => setPendingDelete(null)}
              className="rounded-xl bg-slate-100 px-4 py-2.5 text-sm font-medium text-slate-600 transition hover:bg-slate-200 disabled:opacity-50"
              >
                {t("corpus.cancel")}
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={() => void confirmDelete()}
              className="rounded-xl bg-rose-600 px-4 py-2.5 text-sm font-semibold text-white shadow-md shadow-rose-600/20 transition hover:bg-rose-700 disabled:opacity-50"
              >
                {deleting ? t("corpus.deleting") : t("corpus.deleteConfirm")}
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
