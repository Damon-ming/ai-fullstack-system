export interface ChatDrawerResources {
  header: {
    brand: string;
    collapse: string;
    expand: string;
  };
  newChat: string;
  search: string;
  upload: {
    idle: string;
    uploading: string;
    success_allIndexed: string;
    success_with_failed: string;
    success_with_duplicates: string;
    error: string;
    fileTooLarge: string;
  };
  corpus: {
    button: string;
  };
  history: {
    title: string;
    pinned: string;
    actions: string;
    pin: string;
    unpin: string;
    delete: string;
    deleteConfirmTitle: string;
    deleteConfirmMessage: string;
    deleteFailed: string;
    cancel: string;
    confirmDelete: string;
    loading: string;
  };
  account: {
    settings: string;
    logout: string;
  };
  collapsed: {
    newChat: string;
    upload: string;
  };
}
