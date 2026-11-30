// search/src/ui/SearchModal.tsx
// Search requests are scoped to the authenticated user's server-side history.
import { useSearchModalHook } from "../hook/useSearchModalHook";
import { useTranslation } from "@ming/i18n";

type SearchModalProps = Readonly<{
  onSelect: (id: string) => void;
}>;

export function SearchModal({ onSelect }: SearchModalProps) {
  const { t } = useTranslation("search");
  const { open, keyword, setKeyword, closeSearch, results } =
    useSearchModalHook();

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-30 grid place-items-center bg-slate-950/35 p-4 backdrop-blur-sm animate-ui-fade-in"
      onClick={closeSearch}
    >
      <section
        className="w-full max-w-[560px] overflow-hidden rounded-[28px] border border-white/80 bg-white shadow-[0_30px_100px_-32px_rgba(15,23,42,0.42)] animate-ui-rise-in"
        role="dialog"
        aria-modal="true"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="border-b border-slate-100 px-6 pb-5 pt-6 sm:px-7">
          <div className="mb-4 flex items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-2xl bg-blue-50 text-blue-600 ring-1 ring-blue-100">
              <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-5 w-5"><circle cx="10.8" cy="10.8" r="6.8" /><path d="m16 16 4.2 4.2" /></svg>
            </span>
            <div>
              <h2 className="m-0 text-lg font-semibold tracking-tight text-slate-800">
                {t("search.placeholder")}
              </h2>
              <p className="mt-0.5 text-xs text-slate-400">⌘ K</p>
            </div>
          </div>
          <div className="relative">
            <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-slate-400"><circle cx="10.8" cy="10.8" r="6.8" /><path d="m16 16 4.2 4.2" /></svg>
            <input
              autoFocus
              value={keyword}
              onChange={(event) => setKeyword(event.target.value)}
              placeholder={t("search.placeholder")}
              className="block w-full rounded-2xl border border-slate-200 bg-slate-50/80 py-3.5 pl-12 pr-4 text-sm text-slate-700 outline-0 transition placeholder:text-slate-400 focus:border-blue-400 focus:bg-white focus:ring-4 focus:ring-blue-100"
            />
          </div>
        </div>
        <div className="max-h-[360px] min-h-20 overflow-auto p-3 sm:p-4">
          {keyword.trim() && results.length === 0 && (
            <p className="py-10 text-center text-sm text-slate-400">
              {t("search.noResults")}
            </p>
          )}
          {results.map((item) => (
            <button
              key={item.conversationId}
              type="button"
              onClick={() => onSelect(item.conversationId)}
              className="group flex w-full items-center gap-3 rounded-2xl px-4 py-3.5 text-left text-slate-700 transition duration-200 hover:bg-blue-50/80"
            >
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-400 transition group-hover:bg-white group-hover:text-blue-600">
                <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-[18px] w-[18px]"><path d="M7 4.5h7l4 4v11H7a2 2 0 0 1-2-2v-11a2 2 0 0 1 2-2Z" /><path d="M14 4.5v4h4M9 13h6M9 16.5h6" /></svg>
              </span>
              <strong className="min-w-0 flex-1 truncate text-sm font-medium">{item.title}</strong>
              <small className="shrink-0 text-xs text-slate-400">{item.updatedAt}</small>
            </button>
          ))}
        </div>
      </section>
    </div>
  );
}
