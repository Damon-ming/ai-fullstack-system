// search/src/ui/SearchModal.tsx
// Search requests are scoped to the authenticated user's server-side history.
import { useSearchModalHook } from "../hook/useSearchModalHook";
import { useTranslation } from "@ming/i18n";
import { Dialog, Icon, useClickThrottle } from "@ming/ui-common";

type SearchModalProps = Readonly<{
  onSelect: (id: string) => void;
}>;

export function SearchModal({ onSelect }: SearchModalProps) {
  const { t } = useTranslation("search");
  const throttledSelect = useClickThrottle(onSelect);
  const { open, keyword, setKeyword, closeSearch, results } =
    useSearchModalHook();

  if (!open) return null;

  return (
    <Dialog
      onClose={closeSearch}
      labelledBy="history-search-title"
      panelClassName="max-w-[560px] overflow-hidden"
    >
      <div className="border-b border-slate-100 px-6 pb-5 pt-6 sm:px-7">
        <div className="mb-4 flex items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-2xl bg-blue-50 text-blue-600 ring-1 ring-blue-100">
            <Icon name="search" className="h-5 w-5" />
          </span>
          <div>
            <h2
              id="history-search-title"
              className="m-0 text-lg font-semibold tracking-tight text-slate-800"
            >
              {t("search.placeholder")}
            </h2>
            <p className="mt-0.5 text-xs text-slate-400">⌘ K</p>
          </div>
        </div>
        <div className="relative">
          <Icon
            name="search"
            className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-slate-400"
          />
          <input
            autoFocus
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            placeholder={t("search.placeholder")}
            className="ui-text-field pl-12"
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
            onClick={() => throttledSelect(item.conversationId)}
            className="group flex w-full items-center gap-3 rounded-2xl px-4 py-3.5 text-left text-slate-700 transition duration-200 hover:bg-blue-50/80"
          >
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-400 transition group-hover:bg-white group-hover:text-blue-600">
              <Icon name="file" className="h-[18px] w-[18px]" />
            </span>
            <strong className="min-w-0 flex-1 truncate text-sm font-medium">
              {item.title}
            </strong>
            <small className="shrink-0 text-xs text-slate-400">
              {item.updatedAt}
            </small>
          </button>
        ))}
      </div>
    </Dialog>
  );
}
