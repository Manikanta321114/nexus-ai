import { useCallback, useEffect, useState } from "react";
import { Download, Images, Loader2, Trash2, Wand2, X } from "lucide-react";
import { api } from "../api/client";
import type { GalleryItem } from "../types/nexus";

interface GalleryPageProps {
  refreshSignal: number;
  onUseInStudio: (item: GalleryItem) => void;
}

export function GalleryPage({ refreshSignal, onUseInStudio }: GalleryPageProps) {
  const [filter, setFilter] = useState<"all" | "generated" | "uploaded">("all");
  const [items, setItems] = useState<GalleryItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [lightbox, setLightbox] = useState<GalleryItem | null>(null);

  const loadPage = useCallback(
    async (offset = 0, append = false) => {
      setLoading(true);
      setErrorText(null);
      try {
        const res = await api.getGallery(filter, 24, offset);
        setItems((prev) => (append ? [...prev, ...res.items] : res.items));
        setTotal(res.total);
      } catch (err) {
        setErrorText(err instanceof Error ? err.message : "Failed to load gallery items.");
      } finally {
        setLoading(false);
      }
    },
    [filter]
  );

  useEffect(() => {
    loadPage(0, false);
  }, [loadPage, refreshSignal]);

  const handleDelete = async (item: GalleryItem) => {
    try {
      await api.deleteImage(item.kind, item.id);
      setItems((prev) => prev.filter((x) => x.id !== item.id));
      setTotal((t) => Math.max(0, t - 1));
      setConfirmDeleteId(null);
      if (lightbox?.id === item.id) setLightbox(null);
    } catch (err) {
      setErrorText(err instanceof Error ? err.message : "Failed to delete image.");
    }
  };

  return (
    <div className="h-full overflow-y-auto p-4 sm:p-6">
      <div className="max-w-6xl mx-auto space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl sm:text-2xl font-bold flex items-center gap-2">
              <Images className="w-5 h-5 text-cyan-400" />
              My Gallery
            </h1>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Lazy-loaded 384px WebP thumbnails ({total} stored item{total === 1 ? "" : "s"}).
            </p>
          </div>
          <div className="flex items-center gap-1.5 bg-slate-200/70 dark:bg-[#0B1222] p-1 rounded-xl">
            {(["all", "generated", "uploaded"] as const).map((k) => (
              <button
                key={k}
                type="button"
                onClick={() => setFilter(k)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium capitalize transition-colors ${
                  filter === k
                    ? "bg-blue-600 text-white"
                    : "text-slate-600 dark:text-slate-300 hover:bg-slate-300/40 dark:hover:bg-slate-800"
                }`}
              >
                {k}
              </button>
            ))}
          </div>
        </div>

        {errorText && (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-300">
            {errorText}
          </div>
        )}

        {loading && items.length === 0 ? (
          <div className="py-20 flex justify-center">
            <Loader2 className="w-6 h-6 animate-spin text-blue-400" />
          </div>
        ) : items.length === 0 ? (
          <div className="glass-panel rounded-2xl py-16 text-center text-sm text-slate-400">
            No images found in this filter yet.
          </div>
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-4">
            {items.map((item) => (
              <div
                key={`${item.kind}-${item.id}`}
                className="glass-panel rounded-2xl overflow-hidden flex flex-col group"
              >
                <button
                  type="button"
                  onClick={() => setLightbox(item)}
                  className="relative aspect-square overflow-hidden bg-slate-900"
                >
                  <img
                    src={item.thumb_url}
                    alt={item.prompt || item.original_filename || "Gallery asset"}
                    loading="lazy"
                    className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-300"
                  />
                  <span className="absolute top-2 left-2 px-2 py-0.5 rounded-full text-[10px] font-medium bg-black/70 text-slate-200">
                    {item.kind === "uploaded" ? "Upload" : item.mode === "edit" ? "Edited" : "Generated"}
                  </span>
                </button>
                <div className="p-2.5 flex items-center justify-between gap-2 text-xs">
                  <span className="truncate text-slate-500 dark:text-slate-400">
                    {item.model || item.original_filename || `${item.width}×${item.height}`}
                  </span>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {item.download_url && (
                      <a
                        href={item.download_url}
                        className="p-1 rounded hover:bg-slate-200/50 dark:hover:bg-slate-800 text-blue-400"
                        title="Download"
                      >
                        <Download className="w-3.5 h-3.5" />
                      </a>
                    )}
                    {confirmDeleteId === item.id ? (
                      <span className="inline-flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => handleDelete(item)}
                          className="px-1.5 py-0.5 rounded bg-rose-600 text-white text-[10px]"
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
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteId(item.id)}
                        className="p-1 rounded hover:bg-rose-500/20 text-rose-400"
                        title="Delete"
                        aria-label="Delete image"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}

        {items.length < total && (
          <div className="flex justify-center pt-2">
            <button
              type="button"
              disabled={loading}
              onClick={() => loadPage(items.length, true)}
              className="px-5 py-2 rounded-xl text-xs font-medium border border-slate-300 dark:border-slate-700 hover:bg-slate-200/50 dark:hover:bg-slate-800"
            >
              {loading ? "Loading..." : "Load More"}
            </button>
          </div>
        )}
      </div>

      {/* Lightbox */}
      {lightbox && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-sm p-4">
          <div className="glass-panel max-w-3xl w-full rounded-2xl overflow-hidden">
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-200 dark:border-slate-800">
              <span className="text-sm font-semibold">
                {lightbox.kind === "uploaded" ? lightbox.original_filename : `${lightbox.provider}/${lightbox.model}`}
              </span>
              <button
                type="button"
                onClick={() => setLightbox(null)}
                className="p-1 rounded-lg hover:bg-slate-800"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="bg-black flex justify-center max-h-[65vh]">
              <img src={lightbox.url} alt="Preview" className="max-h-[65vh] object-contain" />
            </div>
            <div className="p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
              <div className="space-y-1 max-w-xl">
                {lightbox.prompt && <p>{lightbox.prompt}</p>}
                <p className="text-slate-400">
                  {lightbox.width}×{lightbox.height} · {lightbox.mime_type}
                  {lightbox.exif_stripped ? " · EXIF Stripped" : ""}
                </p>
              </div>
              <div className="flex items-center gap-2">
                {lightbox.kind === "uploaded" && (
                  <button
                    type="button"
                    onClick={() => {
                      onUseInStudio(lightbox);
                      setLightbox(null);
                    }}
                    className="nexus-gradient-btn px-3 py-1.5 rounded-xl font-medium inline-flex items-center gap-1.5"
                  >
                    <Wand2 className="w-3.5 h-3.5" />
                    Edit in Studio
                  </button>
                )}
                {lightbox.download_url && (
                  <a
                    href={lightbox.download_url}
                    className="px-3 py-1.5 rounded-xl bg-blue-600/20 text-blue-300 border border-blue-500/30 inline-flex items-center gap-1.5"
                  >
                    <Download className="w-3.5 h-3.5" />
                    Download
                  </a>
                )}
                {confirmDeleteId === lightbox.id ? (
                  <span className="inline-flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => handleDelete(lightbox)}
                      className="px-3 py-1.5 rounded-xl bg-rose-600 text-white font-medium"
                    >
                      Confirm Delete
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteId(null)}
                      className="px-3 py-1.5 rounded-xl border border-slate-600"
                    >
                      Cancel
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmDeleteId(lightbox.id)}
                    className="px-3 py-1.5 rounded-xl bg-rose-500/15 text-rose-400 border border-rose-500/30 inline-flex items-center gap-1.5"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    Delete
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
