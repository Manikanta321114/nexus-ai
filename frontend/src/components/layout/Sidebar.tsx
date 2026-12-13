import { useState } from "react";
import {
  Check,
  Compass,
  FlaskConical,
  Image as ImageIcon,
  Images,
  MessageSquarePlus,
  Moon,
  Pencil,
  Search,
  Settings,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import type { Conversation } from "../../types/nexus";

export type NavTab = "chat" | "studio" | "gallery" | "models" | "lab" | "settings";

interface SidebarProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  conversations: Conversation[];
  activeConversationId: string | null;
  onSelectConversation: (id: string) => void;
  onNewChat: () => void;
  onRenameConversation: (id: string, title: string) => Promise<void>;
  onDeleteConversation: (id: string) => Promise<void>;
  theme: "dark" | "light";
  onToggleTheme: () => void;
  validKeysCount: number;
  exhaustedKeysCount: number;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

export function Sidebar({
  activeTab,
  onSelectTab,
  conversations,
  activeConversationId,
  onSelectConversation,
  onNewChat,
  onRenameConversation,
  onDeleteConversation,
  theme,
  onToggleTheme,
  validKeysCount,
  exhaustedKeysCount,
  mobileOpen,
  onCloseMobile,
}: SidebarProps) {
  const [search, setSearch] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const filtered = conversations.filter((c) =>
    c.title.toLowerCase().includes(search.toLowerCase())
  );

  const navItems: Array<{ id: NavTab; label: string; icon: typeof Compass; badge?: string }> = [
    { id: "models", label: "Explore Models", icon: Compass },
    { id: "studio", label: "Image Studio", icon: ImageIcon },
    { id: "gallery", label: "My Gallery", icon: Images },
    { id: "lab", label: "Capability Test Lab", icon: FlaskConical },
    {
      id: "settings",
      label: "Settings & Keys",
      icon: Settings,
      badge: exhaustedKeysCount > 0 ? "Quota!" : validKeysCount > 0 ? `${validKeysCount} OK` : undefined,
    },
  ];

  const handleSaveRename = async (id: string) => {
    if (editTitle.trim()) {
      await onRenameConversation(id, editTitle.trim());
    }
    setEditingId(null);
  };

  const sidebarContent = (
    <aside className="flex flex-col h-full w-72 bg-slate-100/95 dark:bg-[#080D1A]/95 border-r border-slate-200 dark:border-slate-800/80 backdrop-blur-xl select-none">
      {/* Brand Header */}
      <div className="flex items-center justify-between px-4 py-4 border-b border-slate-200 dark:border-slate-800/80">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-blue-500/25 via-indigo-500/20 to-violet-500/25 border border-blue-500/50 flex items-center justify-center shrink-0">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M5 19V5L19 19V5" stroke="#60A5FA" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
              <circle cx="12" cy="12" r="2.2" fill="#38BDF8" />
            </svg>
          </div>
          <div>
            <div className="font-bold tracking-wider text-sm bg-gradient-to-r from-blue-400 via-cyan-300 to-violet-400 bg-clip-text text-transparent">
              NEXUS AI
            </div>
            <div className="text-[10px] text-slate-500 dark:text-slate-400">
              Multi-Model Studio
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={onCloseMobile}
          className="lg:hidden p-1.5 rounded-lg text-slate-400 hover:text-slate-200"
          aria-label="Close sidebar"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {/* New Chat Button */}
      <div className="p-3">
        <button
          type="button"
          onClick={() => {
            onNewChat();
            onSelectTab("chat");
            onCloseMobile();
          }}
          className="w-full nexus-gradient-btn rounded-xl py-2.5 px-3.5 text-sm font-medium flex items-center justify-center gap-2"
        >
          <MessageSquarePlus className="w-4 h-4" />
          New Chat
        </button>
      </div>

      {/* Main Navigation */}
      <nav className="px-3 space-y-1">
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                onSelectTab(item.id);
                onCloseMobile();
              }}
              className={`w-full flex items-center justify-between px-3 py-2 rounded-xl text-sm transition-colors ${
                active
                  ? "bg-blue-600/15 text-blue-600 dark:text-blue-400 font-medium border border-blue-500/30"
                  : "text-slate-600 dark:text-slate-300 hover:bg-slate-200/70 dark:hover:bg-slate-800/60"
              }`}
            >
              <span className="flex items-center gap-2.5">
                <Icon className="w-4 h-4" />
                {item.label}
              </span>
              {item.badge && (
                <span
                  className={`text-[10px] px-1.5 py-0.5 rounded-full font-medium ${
                    exhaustedKeysCount > 0
                      ? "bg-amber-500/20 text-amber-400"
                      : "bg-emerald-500/15 text-emerald-400"
                  }`}
                >
                  {item.badge}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Conversation History */}
      <div className="mt-4 px-3 flex-1 flex flex-col min-h-0">
        <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-slate-400 px-1 mb-2">
          <span>Conversation History</span>
          <span>{conversations.length}</span>
        </div>
        <div className="relative mb-2">
          <Search className="w-3.5 h-3.5 absolute left-2.5 top-2.5 text-slate-400" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter chats..."
            className="w-full pl-8 pr-3 py-1.5 rounded-lg text-xs bg-white/70 dark:bg-[#060913] border border-slate-200 dark:border-slate-800"
          />
        </div>
        <div className="flex-1 overflow-y-auto space-y-1 pr-1">
          {filtered.length === 0 ? (
            <p className="text-xs text-slate-500 px-2 py-4 text-center">No conversations yet.</p>
          ) : (
            filtered.map((conv) => {
              const isSelected = activeTab === "chat" && activeConversationId === conv.id;
              return (
                <div
                  key={conv.id}
                  className={`group flex items-center gap-1 rounded-xl px-2 py-1.5 text-xs transition-colors ${
                    isSelected
                      ? "bg-violet-600/15 text-blue-600 dark:text-cyan-300 border border-violet-500/30"
                      : "text-slate-600 dark:text-slate-300 hover:bg-slate-200/60 dark:hover:bg-slate-800/50"
                  }`}
                >
                  {editingId === conv.id ? (
                    <div className="flex items-center gap-1 flex-1">
                      <input
                        type="text"
                        value={editTitle}
                        onChange={(e) => setEditTitle(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") handleSaveRename(conv.id);
                          if (e.key === "Escape") setEditingId(null);
                        }}
                        className="flex-1 bg-white dark:bg-[#060913] border border-blue-500 rounded px-1.5 py-0.5 text-xs"
                        autoFocus
                      />
                      <button
                        type="button"
                        onClick={() => handleSaveRename(conv.id)}
                        className="p-1 text-emerald-400"
                        aria-label="Confirm rename"
                      >
                        <Check className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ) : confirmDeleteId === conv.id ? (
                    <div className="flex items-center justify-between gap-1.5 flex-1 px-1">
                      <span className="text-[11px] text-rose-400 truncate">Delete chat?</span>
                      <div className="flex items-center gap-1 shrink-0">
                        <button
                          type="button"
                          onClick={async () => {
                            await onDeleteConversation(conv.id);
                            setConfirmDeleteId(null);
                          }}
                          className="px-1.5 py-0.5 rounded bg-rose-600 text-white text-[10px] font-medium"
                        >
                          Yes
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmDeleteId(null)}
                          className="px-1.5 py-0.5 rounded border border-slate-600 text-[10px]"
                        >
                          No
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <button
                        type="button"
                        onClick={() => {
                          onSelectConversation(conv.id);
                          onSelectTab("chat");
                          onCloseMobile();
                        }}
                        className="truncate flex-1 text-left py-0.5 focus:outline-none focus-visible:underline"
                      >
                        {conv.title}
                      </button>
                      <div className="opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100 flex items-center gap-0.5 transition-opacity">
                        <button
                          type="button"
                          onClick={() => {
                            setEditingId(conv.id);
                            setEditTitle(conv.title);
                            setConfirmDeleteId(null);
                          }}
                          className="p-1 rounded hover:bg-slate-300/40 dark:hover:bg-slate-700"
                          title="Rename"
                          aria-label={`Rename ${conv.title}`}
                        >
                          <Pencil className="w-3 h-3" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmDeleteId(conv.id)}
                          className="p-1 rounded hover:bg-rose-500/20 text-rose-400"
                          title="Delete"
                          aria-label={`Delete ${conv.title}`}
                        >
                          <Trash2 className="w-3 h-3" />
                        </button>
                      </div>
                    </>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Footer Theme Switcher */}
      <div className="p-3 border-t border-slate-200 dark:border-slate-800/80 flex items-center justify-between">
        <span className="text-xs text-slate-500 dark:text-slate-400">Theme</span>
        <button
          type="button"
          onClick={onToggleTheme}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs text-slate-700 dark:text-slate-200 border border-slate-300 dark:border-slate-700 hover:bg-slate-200/60 dark:hover:bg-slate-800"
        >
          {theme === "dark" ? <Moon className="w-3.5 h-3.5 text-violet-400" /> : <Sun className="w-3.5 h-3.5 text-amber-500" />}
          {theme === "dark" ? "Midnight" : "Light"}
        </button>
      </div>
    </aside>
  );

  return (
    <>
      <div className="hidden lg:block h-full shrink-0">{sidebarContent}</div>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden flex">
          <div className="fixed inset-0 bg-black/60 backdrop-blur-sm" onClick={onCloseMobile} />
          <div className="relative z-50 h-full">{sidebarContent}</div>
        </div>
      )}
    </>
  );
}
