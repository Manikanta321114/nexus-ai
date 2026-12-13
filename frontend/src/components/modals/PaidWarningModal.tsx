import { AlertTriangle, DollarSign, X } from "lucide-react";
import type { CostEstimate } from "../../types/nexus";

interface PaidWarningModalProps {
  open: boolean;
  estimate: CostEstimate | null;
  onCancel: () => void;
  onConfirm: () => void;
}

export function PaidWarningModal({ open, estimate, onCancel, onConfirm }: PaidWarningModalProps) {
  if (!open || !estimate) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
      <div className="glass-panel w-full max-w-md rounded-2xl p-6 space-y-4 border-amber-500/40">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="p-2 rounded-xl bg-amber-500/15 text-amber-400">
              <AlertTriangle className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-base font-semibold">Paid API Generation Warning</h3>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Billing confirmation before calling paid cloud endpoint
              </p>
            </div>
          </div>
          <button
            onClick={onCancel}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-200"
            aria-label="Close warning"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-200 dark:border-slate-800 p-3.5 text-sm space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-slate-500 dark:text-slate-400">Model</span>
            <span className="font-mono text-xs font-medium">{estimate.provider}/{estimate.model}</span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-slate-500 dark:text-slate-400">Billing Tier</span>
            <span className="px-2 py-0.5 rounded-full text-xs bg-amber-500/15 text-amber-400 font-medium">
              {estimate.billing_tier.replace(/_/g, " ").toUpperCase()}
            </span>
          </div>
          {estimate.estimated_cost_usd !== null && (
            <div className="flex items-center justify-between">
              <span className="text-slate-500 dark:text-slate-400">Estimated Cost</span>
              <span className="font-semibold text-emerald-400 flex items-center gap-1">
                <DollarSign className="w-3.5 h-3.5" />
                {estimate.estimated_cost_usd.toFixed(4)} USD
              </span>
            </div>
          )}
          <p className="text-xs text-slate-500 dark:text-slate-400 pt-1 border-t border-slate-200 dark:border-slate-800">
            {estimate.pricing_note}
          </p>
        </div>

        <div className="flex items-center justify-end gap-2">
          <button
            onClick={onCancel}
            className="px-4 py-2 rounded-xl text-sm border border-slate-300 dark:border-slate-700 hover:bg-slate-200/40 dark:hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            onClick={onConfirm}
            className="nexus-gradient-btn px-4 py-2 rounded-xl text-sm font-medium"
          >
            Confirm & Generate
          </button>
        </div>
      </div>
    </div>
  );
}
