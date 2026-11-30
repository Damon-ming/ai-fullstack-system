// account/src/ui/AccountDialog.tsx
import React from "react";
import { useAccountDialogHook } from "../hook/useAccountDialogHook";
import { useTranslation } from "@ming/i18n";

/**
 * 账户资料编辑弹窗 —— 纯展示组件。
 * 状态与保存编排由 useAccountDialogHook 提供，ui/ 层只做 JSX 渲染。
 */
export function AccountDialog() {
  const { t } = useTranslation("account");
  const {
    open,
    draftNickname,
    setDraftNickname,
    closeDialog,
    save,
    saveError,
    saving,
    logout,
    logoutError,
  } = useAccountDialogHook();

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-30 grid place-items-center bg-slate-950/35 p-4 backdrop-blur-sm animate-ui-fade-in"
      onClick={closeDialog}
    >
      <section
        className="w-full max-w-[440px] rounded-[28px] border border-white/80 bg-white p-7 shadow-[0_30px_100px_-32px_rgba(15,23,42,0.42)] animate-ui-rise-in sm:p-8"
        role="dialog"
        aria-modal="true"
        onClick={(event) => event.stopPropagation()}
      >
        <h2 className="m-0 text-xl font-semibold tracking-tight text-slate-800">
          {t("dialog.title")}
        </h2>
        <p className="mb-6 mt-2 text-sm leading-relaxed text-slate-400">{t("dialog.hint")}</p>
        <label className="block text-xs font-semibold tracking-wide text-slate-600">
          {t("dialog.displayName")}
          <input
            value={draftNickname}
            maxLength={64}
            autoFocus
            onChange={(event) => setDraftNickname(event.target.value)}
            className="mt-2 block w-full rounded-2xl border border-slate-200 bg-slate-50/80 px-4 py-3.5 text-sm text-slate-700 outline-0 transition focus:border-blue-400 focus:bg-white focus:ring-4 focus:ring-blue-100"
          />
        </label>
        {saveError && <p className="mt-4 text-sm text-red-600">{saveError}</p>}
        {logoutError && (
          <p className="mt-4 text-sm text-red-600">{logoutError}</p>
        )}
        <div className="mt-5 flex justify-between gap-3">
          <button
            type="button"
            onClick={() => void logout()}
            className="rounded-xl px-4 py-2.5 text-sm font-medium text-rose-600 transition hover:bg-rose-50"
          >
            {t("dialog.logout")}
          </button>
          <div className="flex gap-3">
            <button
              type="button"
              onClick={closeDialog}
              className="rounded-xl bg-slate-100 px-5 py-2.5 text-sm font-medium text-slate-600 transition hover:bg-slate-200"
            >
              {t("dialog.cancel")}
            </button>
            <button
              type="button"
              onClick={() => void save()}
              disabled={saving || !draftNickname.trim()}
              className="rounded-xl bg-gradient-to-r from-blue-600 to-indigo-600 px-5 py-2.5 text-sm font-semibold text-white shadow-md shadow-blue-600/20 transition hover:-translate-y-0.5 hover:shadow-lg disabled:cursor-not-allowed disabled:opacity-50"
            >
              {t("dialog.save")}
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
