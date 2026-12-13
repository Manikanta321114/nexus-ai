import { useState } from "react";
import { Check, Compass, ExternalLink, X } from "lucide-react";
import type { ModelDescriptor, ProviderDescriptor } from "../types/nexus";

interface ExploreModelsPageProps {
  providers: ProviderDescriptor[];
  models: ModelDescriptor[];
}

export function ExploreModelsPage({ providers, models }: ExploreModelsPageProps) {
  const [providerFilter, setProviderFilter] = useState("all");
  const [capFilter, setCapFilter] = useState<"all" | "free" | "chat" | "image_gen" | "image_edit">("all");

  const filtered = models.filter((m) => {
    if (providerFilter !== "all" && m.provider !== providerFilter) return false;
    if (capFilter === "free" && m.billing_tier !== "free_tier_available") return false;
    if (capFilter === "chat" && !m.supports_text_chat) return false;
    if (capFilter === "image_gen" && !m.supports_image_generation) return false;
    if (capFilter === "image_edit" && !m.supports_image_edit) return false;
    return true;
  });

  const capIcon = (val: boolean) =>
    val ? <Check className="w-3.5 h-3.5 text-emerald-400 mx-auto" /> : <X className="w-3.5 h-3.5 text-slate-600 mx-auto" />;

  return (
    <div className="h-full overflow-y-auto p-4 sm:p-6">
      <div className="max-w-6xl mx-auto space-y-6">
        <div>
          <h1 className="text-xl sm:text-2xl font-bold flex items-center gap-2">
            <Compass className="w-5 h-5 text-blue-400" />
            Explore Verified Models & Capabilities
          </h1>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Dynamically served from backend plugin descriptors. Paid tiers are strictly separated from free-tier models.
          </p>
        </div>

        {/* Provider Summary Cards */}
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3">
          {providers.map((p) => (
            <div key={p.id} className="glass-panel rounded-2xl p-4 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-sm">{p.display_name}</span>
                <span
                  className={`text-[10px] px-2 py-0.5 rounded-full font-medium ${
                    p.valid_keys > 0
                      ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                      : "bg-slate-200 dark:bg-slate-700/60 text-slate-700 dark:text-slate-300"
                  }`}
                >
                  {p.valid_keys > 0 ? `${p.valid_keys} Valid` : p.status.replace(/_/g, " ")}
                </span>
              </div>
              <div className="text-[11px] text-slate-600 dark:text-slate-400 space-y-1">
                <p>
                  <strong className="text-slate-800 dark:text-slate-300">Free tier:</strong> {p.free_tier_summary}
                </p>
                <p>
                  <strong className="text-slate-800 dark:text-slate-300">Paid:</strong> {p.paid_only_summary}
                </p>
              </div>
              <a
                href={p.docs_url}
                target="_blank"
                rel="noreferrer noopener"
                className="inline-flex items-center gap-1 text-[11px] text-blue-400 hover:underline pt-1"
              >
                Official Docs <ExternalLink className="w-3 h-3" />
              </a>
            </div>
          ))}
        </div>

        {/* Filters */}
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={providerFilter}
            onChange={(e) => setProviderFilter(e.target.value)}
            className="rounded-xl bg-slate-100 dark:bg-[#0B1222] border border-slate-300 dark:border-slate-700 px-3 py-1.5 text-xs"
          >
            <option value="all">All Providers</option>
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name}
              </option>
            ))}
          </select>

          {(
            [
              ["all", "All Models"],
              ["free", "Free Tier Only"],
              ["chat", "Text Chat"],
              ["image_gen", "Image Gen"],
              ["image_edit", "Image Editing"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setCapFilter(id)}
              className={`px-3 py-1.5 rounded-xl text-xs font-medium ${
                capFilter === id
                  ? "bg-blue-600 text-white"
                  : "glass-panel text-slate-500 dark:text-slate-300"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {/* Matrix Table */}
        <div className="glass-panel rounded-2xl overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-400">
              <tr>
                <th className="p-3">Model</th>
                <th className="p-3">Provider</th>
                <th className="p-3">Billing Tier</th>
                <th className="p-3 text-center">Chat</th>
                <th className="p-3 text-center">Vision</th>
                <th className="p-3 text-center">Img Gen</th>
                <th className="p-3 text-center">Img Edit</th>
                <th className="p-3 text-center">Max Refs</th>
                <th className="p-3">Live Access</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200/60 dark:divide-slate-800/70">
              {filtered.map((m) => (
                <tr key={`${m.provider}-${m.id}`} className="hover:bg-slate-200/30 dark:hover:bg-slate-800/30">
                  <td className="p-3">
                    <div className="font-semibold">{m.display_name}</div>
                    <div className="font-mono text-[10px] text-slate-400">{m.id}</div>
                  </td>
                  <td className="p-3 capitalize">{m.provider}</td>
                  <td className="p-3">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-medium ${
                        m.billing_tier === "free_tier_available"
                          ? "bg-emerald-500/15 text-emerald-400"
                          : m.billing_tier === "credits_required"
                            ? "bg-violet-500/15 text-violet-300"
                            : "bg-amber-500/15 text-amber-400"
                      }`}
                    >
                      {m.billing_tier.replace(/_/g, " ")}
                    </span>
                  </td>
                  <td className="p-3">{capIcon(m.supports_text_chat)}</td>
                  <td className="p-3">{capIcon(m.supports_vision_input)}</td>
                  <td className="p-3">{capIcon(m.supports_image_generation)}</td>
                  <td className="p-3">{capIcon(m.supports_image_edit)}</td>
                  <td className="p-3 text-center font-mono">{m.max_reference_images || "—"}</td>
                  <td className="p-3 text-[11px]">
                    <div>
                      {m.live_available === true ? (
                        <span className="text-emerald-400">Accessible</span>
                      ) : m.live_available === false ? (
                        <span className="text-rose-400">Not in key list</span>
                      ) : (
                        <span className="text-slate-400">Awaiting key</span>
                      )}
                    </div>
                    {m.last_verified && (
                      <div className="text-[10px] text-slate-500" title={m.metadata_source || ""}>
                        Verified {m.last_verified}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-[11px] text-slate-500 dark:text-slate-400">
          Capabilities reflect verified provider API specs (`generateContent`, OpenAI Models/Images, HF Hub warm inference status) — never inferred across unrelated models.
        </p>
      </div>
    </div>
  );
}
