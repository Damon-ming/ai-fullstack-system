export interface SearchResultItem {
  conversationId: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  isPinned: boolean;
}

export interface SearchHistoryData {
  items: SearchResultItem[];
}
