// web-app/src/packages/features/search/src/ui/SearchModal.tsx
// Search requests are scoped to the authenticated user's server-side history.
import { useSearchModalHook } from "../hook/useSearchModalHook";
import { useTranslation } from "@ming/i18n";
import { Dialog, Icon, useClickThrottle } from "@ming/ui-common";

type SearchModalProps = Readonly<{
  onSelect: (id: string) => void;
}>;

function formatUpdatedAt(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;

  const pad = (part: number) => String(part).padStart(2, "0");
  const datePart = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  const timePart = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  return `${datePart} ${timePart}`;
}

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
              {t("search.title")}
            </h2>
          </div>
        </div>
        <div>
          <input
            autoFocus
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            className="ui-text-field"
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
            className="group flex w-full items-center rounded-2xl px-4 py-3.5 text-left text-slate-700 transition duration-200 hover:bg-blue-50/80"
          >
            <strong className="min-w-0 flex-1 truncate text-sm font-medium">
              {item.title}
            </strong>
            <small className="shrink-0 text-xs text-slate-400">
              {formatUpdatedAt(item.updatedAt)}
            </small>
          </button>
        ))}
      </div>
    </Dialog>
  );
}
