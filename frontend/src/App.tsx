import { Suspense, lazy, useCallback, useEffect, useState } from "react";
import { Loader2, Menu } from "lucide-react";
import { api } from "./api/client";
import { AuthGate } from "./components/auth/AuthGate";
import { Sidebar, type NavTab } from "./components/layout/Sidebar";
import { AddKeyModal } from "./components/modals/AddKeyModal";
import { ChatPage } from "./pages/ChatPage";
import type {
  AuthStatus,
  ChatMessage,
  Conversation,
  GalleryItem,
  ModelDescriptor,
  ProviderDescriptor,
  UserSettings,
} from "./types/nexus";

// Lazy-load heavy feature pages to keep initial RAM low on 8 GB Windows laptops
const ImageStudioPage = lazy(() =>
  import("./pages/ImageStudioPage").then((m) => ({ default: m.ImageStudioPage }))
);
const GalleryPage = lazy(() =>
  import("./pages/GalleryPage").then((m) => ({ default: m.GalleryPage }))
);
const ExploreModelsPage = lazy(() =>
  import("./pages/ExploreModelsPage").then((m) => ({ default: m.ExploreModelsPage }))
);
const CapabilityTestPage = lazy(() =>
  import("./pages/CapabilityTestPage").then((m) => ({ default: m.CapabilityTestPage }))
);
const SettingsPage = lazy(() =>
  import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage }))
);

export function App() {
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<NavTab>("chat");
  const [mobileOpen, setMobileOpen] = useState(false);

  const [providers, setProviders] = useState<ProviderDescriptor[]>([]);
  const [models, setModels] = useState<ModelDescriptor[]>([]);
  const [settings, setSettings] = useState<UserSettings | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [validKeysCount, setValidKeysCount] = useState(0);
  const [exhaustedKeysCount, setExhaustedKeysCount] = useState(0);
  const [galleryRefresh, setGalleryRefresh] = useState(0);
  const [studioUpload, setStudioUpload] = useState<GalleryItem | null>(null);

  // Add-Key exhaustion recovery modal state
  const [addKeyModal, setAddKeyModal] = useState<{
    open: boolean;
    provider: string;
    notice: string | null;
    retryFn: (() => void) | null;
  }>({ open: false, provider: "gemini", notice: null, retryFn: null });

  const loadWorkspaceData = useCallback(async () => {
    const [pRes, mRes, sRes, cRes, uRes] = await Promise.all([
      api.getProviders(),
      api.getModels(),
      api.getSettings(),
      api.listConversations(),
      api.getUsage(),
    ]);
    setProviders(pRes.providers);
    setModels(mRes.models);
    setSettings(sRes.settings);
    setConversations(cRes.conversations);
    setValidKeysCount(uRes.key_pool_summary.valid_keys);
    setExhaustedKeysCount(uRes.key_pool_summary.quota_exhausted_keys);
  }, []);

  const checkAuthAndBoot = useCallback(async () => {
    setBootError(null);
    try {
      const st = await api.authStatus();
      setAuth(st);
      if (!st.auth_required || st.authenticated) {
        await loadWorkspaceData();
      }
    } catch (err) {
      setBootError(
        err instanceof Error
          ? err.message
          : "Could not reach NEXUS AI backend server."
      );
    }
  }, [loadWorkspaceData]);

  useEffect(() => {
    checkAuthAndBoot();
  }, [checkAuthAndBoot]);

  // Apply light/dark theme to <html>
  useEffect(() => {
    const theme = settings?.theme || "dark";
    const root = document.documentElement;
    root.classList.remove("dark", "light");
    root.classList.add(theme);
  }, [settings?.theme]);

  const handleSelectConversation = async (convId: string) => {
    const res = await api.getConversation(convId);
    setActiveConversationId(convId);
    setMessages(res.messages);
    const listRes = await api.listConversations();
    setConversations(listRes.conversations);
  };

  const handleNewChat = () => {
    setActiveConversationId(null);
    setMessages([]);
  };

  const handleToggleTheme = async () => {
    if (!settings) return;
    const next = settings.theme === "dark" ? "light" : "dark";
    const res = await api.updateSettings({ theme: next });
    setSettings(res.settings);
  };

  if (bootError && !auth) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#060913] text-slate-200 p-4">
        <div className="glass-panel max-w-md w-full rounded-2xl p-6 space-y-4 text-center">
          <h1 className="text-lg font-bold text-rose-400">Backend Connection Unavailable</h1>
          <p className="text-xs text-slate-400">{bootError}</p>
          <p className="text-[11px] text-slate-500 font-mono">
            Start FastAPI backend on http://127.0.0.1:8000 and retry.
          </p>
          <button
            type="button"
            onClick={checkAuthAndBoot}
            className="nexus-gradient-btn px-4 py-2 rounded-xl text-xs font-semibold"
          >
            Retry Connection
          </button>
        </div>
      </div>
    );
  }

  if (!auth) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#060913] text-slate-300 text-sm gap-2">
        <Loader2 className="w-5 h-5 animate-spin text-blue-400" />
        Connecting to NEXUS AI backend...
      </div>
    );
  }

  if (auth.auth_required && !auth.authenticated) {
    return <AuthGate status={auth} onAuthenticated={checkAuthAndBoot} />;
  }

  const activeSettings: UserSettings = settings || {
    theme: "dark",
    default_chat_provider: "gemini",
    default_chat_model: "gemini-4-hydrogen",
    default_image_provider: "gemini",
    default_image_model: "gemini-nano-banana-3",
    stream_responses: true,
    smart_routing: true,
    warn_before_paid_generation: true,
    updated_at: new Date().toISOString(),
  };

  return (
    <div className="h-screen w-screen overflow-hidden flex bg-slate-50 text-slate-900 dark:bg-[#060913] dark:text-slate-100">
      <Sidebar
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        conversations={conversations}
        activeConversationId={activeConversationId}
        onSelectConversation={handleSelectConversation}
        onNewChat={handleNewChat}
        onRenameConversation={async (id, title) => {
          await api.renameConversation(id, title);
          const listRes = await api.listConversations();
          setConversations(listRes.conversations);
        }}
        onDeleteConversation={async (id) => {
          await api.deleteConversation(id);
          if (activeConversationId === id) handleNewChat();
          const listRes = await api.listConversations();
          setConversations(listRes.conversations);
        }}
        theme={activeSettings.theme}
        onToggleTheme={handleToggleTheme}
        validKeysCount={validKeysCount}
        exhaustedKeysCount={exhaustedKeysCount}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
      />

      <main className="flex-1 flex flex-col min-w-0 h-full">
        {/* Mobile Header Trigger */}
        <div className="lg:hidden flex items-center justify-between px-4 py-2.5 border-b border-slate-200 dark:border-slate-800 bg-white/70 dark:bg-[#080D1A]/80">
          <button
            type="button"
            onClick={() => setMobileOpen(true)}
            className="p-1.5 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-800"
            aria-label="Open menu"
          >
            <Menu className="w-5 h-5" />
          </button>
          <span className="font-bold text-sm tracking-wider text-blue-400">NEXUS AI</span>
          <div className="w-7" />
        </div>

        <div className="flex-1 min-h-0">
          {activeTab === "chat" && (
            <ChatPage
              providers={providers}
              models={models}
              activeConversationId={activeConversationId}
              messages={messages}
              defaultProvider={activeSettings.default_chat_provider}
              defaultModel={activeSettings.default_chat_model}
              streamEnabled={activeSettings.stream_responses}
              onConversationChange={handleSelectConversation}
              onOpenAddKeyModal={(provider, notice, retryFn) =>
                setAddKeyModal({ open: true, provider, notice, retryFn })
              }
              onGoToStudio={() => setActiveTab("studio")}
            />
          )}

          {activeTab !== "chat" && (
            <Suspense
              fallback={
                <div className="h-full flex items-center justify-center">
                  <Loader2 className="w-6 h-6 animate-spin text-blue-400" />
                </div>
              }
            >
              {activeTab === "studio" && (
                <ImageStudioPage
                  providers={providers}
                  models={models}
                  defaultProvider={activeSettings.default_image_provider}
                  defaultModel={activeSettings.default_image_model}
                  warnBeforePaid={activeSettings.warn_before_paid_generation}
                  preselectedUpload={studioUpload}
                  onClearPreselectedUpload={() => setStudioUpload(null)}
                  onOpenAddKeyModal={(provider, notice, retryFn) =>
                    setAddKeyModal({ open: true, provider, notice, retryFn })
                  }
                  onImageCreated={() => setGalleryRefresh((n) => n + 1)}
                />
              )}

              {activeTab === "gallery" && (
                <GalleryPage
                  refreshSignal={galleryRefresh}
                  onUseInStudio={(item) => {
                    setStudioUpload(item);
                    setActiveTab("studio");
                  }}
                />
              )}

              {activeTab === "models" && (
                <ExploreModelsPage providers={providers} models={models} />
              )}

              {activeTab === "lab" && (
                <CapabilityTestPage
                  providers={providers}
                  models={models}
                  onImageCreated={() => setGalleryRefresh((n) => n + 1)}
                />
              )}

              {activeTab === "settings" && (
                <SettingsPage
                  providers={providers}
                  models={models}
                  settings={activeSettings}
                  onSettingsUpdated={setSettings}
                  onKeysChanged={loadWorkspaceData}
                />
              )}
            </Suspense>
          )}
        </div>
      </main>

      <AddKeyModal
        open={addKeyModal.open}
        providers={providers}
        defaultProvider={addKeyModal.provider}
        exhaustedNotice={addKeyModal.notice}
        onClose={() => setAddKeyModal((prev) => ({ ...prev, open: false }))}
        onAddedAndReady={async (canRetry) => {
          await loadWorkspaceData();
          const fn = addKeyModal.retryFn;
          setAddKeyModal((prev) => ({ ...prev, open: false }));
          if (canRetry && fn) fn();
        }}
      />
    </div>
  );
}

export default App;
